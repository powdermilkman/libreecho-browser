"""A small Chrome DevTools Protocol client: just what the reading API needs.

One websocket to the browser; each background tab is a flattened session on
it, so commands for a tab carry its ``sessionId``.
"""

from __future__ import annotations

import asyncio
import itertools
import json
from typing import Any

import aiohttp


class CDPError(Exception):
    pass


class Browser:
    def __init__(self, http_base: str = "http://127.0.0.1:9222") -> None:
        self.http_base = http_base
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._listeners: dict[str | None, list[asyncio.Queue]] = {}
        self._reader: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self.version: dict[str, Any] = {}

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def connect(self, timeout: float = 30) -> None:
        async with self._lock:
            if self.connected:
                return
            if self._session is None:
                self._session = aiohttp.ClientSession()
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                try:
                    async with self._session.get(f"{self.http_base}/json/version") as resp:
                        self.version = await resp.json(content_type=None)
                    break
                except (aiohttp.ClientError, json.JSONDecodeError):
                    if asyncio.get_running_loop().time() > deadline:
                        raise CDPError("The browser is not running") from None
                    await asyncio.sleep(0.5)
            self._ws = await self._session.ws_connect(
                self.version["webSocketDebuggerUrl"], max_msg_size=64 * 1024 * 1024
            )
            self._reader = asyncio.create_task(self._read())

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self._ws is not None:
            await self._ws.close()
        if self._session is not None:
            await self._session.close()

    async def _read(self) -> None:
        assert self._ws is not None
        try:
            async for msg in self._ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                if "id" in data:
                    future = self._pending.pop(data["id"], None)
                    if future and not future.done():
                        if "error" in data:
                            future.set_exception(CDPError(data["error"].get("message", "error")))
                        else:
                            future.set_result(data.get("result", {}))
                elif "method" in data:
                    for queue in self._listeners.get(data.get("sessionId"), []):
                        queue.put_nowait(data)
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(CDPError("The browser connection closed"))
            self._pending.clear()

    async def send(
        self, method: str, params: dict | None = None, session_id: str | None = None,
        timeout: float = 30,
    ) -> dict:
        if not self.connected:
            await self.connect()
        assert self._ws is not None
        msg_id = next(self._ids)
        message: dict[str, Any] = {"id": msg_id, "method": method, "params": params or {}}
        if session_id:
            message["sessionId"] = session_id
        future = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = future
        await self._ws.send_str(json.dumps(message))
        try:
            return await asyncio.wait_for(future, timeout)
        finally:
            self._pending.pop(msg_id, None)

    def listen(self, session_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self._listeners.setdefault(session_id, []).append(queue)
        return queue

    def unlisten(self, session_id: str) -> None:
        self._listeners.pop(session_id, None)

    async def pages(self) -> list[dict]:
        targets = (await self.send("Target.getTargets"))["targetInfos"]
        return [t for t in targets if t["type"] == "page"]


class Tab:
    """A background tab, closed when the ``async with`` ends."""

    def __init__(self, browser: Browser) -> None:
        self.browser = browser
        self.target_id = ""
        self.session_id = ""
        self.events: asyncio.Queue | None = None

    async def __aenter__(self) -> Tab:
        made = await self.browser.send(
            "Target.createTarget", {"url": "about:blank", "background": True}
        )
        self.target_id = made["targetId"]
        attached = await self.browser.send(
            "Target.attachToTarget", {"targetId": self.target_id, "flatten": True}
        )
        self.session_id = attached["sessionId"]
        self.events = self.browser.listen(self.session_id)
        await self.send("Page.enable")
        return self

    async def __aexit__(self, *exc) -> None:
        self.browser.unlisten(self.session_id)
        try:
            await self.browser.send("Target.closeTarget", {"targetId": self.target_id})
        except CDPError:
            pass

    async def send(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        return await self.browser.send(method, params, self.session_id, timeout)

    async def goto(self, url: str, timeout: float = 25, settle: float = 1.0) -> None:
        """Navigate and wait for the load event (or the timeout), then let scripts settle."""
        assert self.events is not None
        while not self.events.empty():
            self.events.get_nowait()
        result = await self.send("Page.navigate", {"url": url})
        if result.get("errorText"):
            raise CDPError(f"Could not open the page: {result['errorText']}")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while (left := deadline - loop.time()) > 0:
            try:
                event = await asyncio.wait_for(self.events.get(), left)
            except TimeoutError:
                break
            if event["method"] == "Page.loadEventFired":
                break
        await asyncio.sleep(settle)

    async def evaluate(self, expression: str) -> Any:
        result = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in result:
            raise CDPError(result["exceptionDetails"].get("text", "script error"))
        return result["result"].get("value")
