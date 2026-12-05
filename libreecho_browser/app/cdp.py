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


STABLE = 1.5
STABLE_SHORT = 4.0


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
        return await self.adopt(made["targetId"])

    async def adopt(self, target_id: str) -> Tab:
        """Take over an existing tab (e.g. one a page opened)."""
        self.target_id = target_id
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

    async def opened(self) -> list[str]:
        """Tabs this tab's page opened (links to new tabs, window.open)."""
        targets = (await self.browser.send("Target.getTargets"))["targetInfos"]
        return [
            t["targetId"] for t in targets
            if t["type"] == "page" and t.get("openerId") == self.target_id
        ]

    async def goto(
        self, url: str, timeout: float = 25, settle: float = 12.0, quiet: float = 0.8
    ) -> None:
        """Navigate, then wait until the page has really finished (see ``run``)."""

        async def navigate() -> None:
            result = await self.send("Page.navigate", {"url": url})
            if result.get("errorText"):
                raise CDPError(f"Could not open the page: {result['errorText']}")

        await self.run(navigate, timeout=timeout, settle=settle, quiet=quiet, expect_load=True)

    async def run(
        self, action, timeout: float = 25, settle: float = 12.0, quiet: float = 0.8,
        expect_load: bool = False,
    ) -> None:
        """Do ``action`` (a coroutine function), then wait until the page is done.

        Many pages fill in their text with scripts after the load event, so
        this waits for the load event (when a navigation is expected or the
        action starts one), then until no request has been in flight for
        ``quiet`` seconds and the page's text has stayed the same for a while
        (longer when there is hardly any text yet), for at most ``settle``
        seconds more. Long-lived connections (websockets, event streams) and
        requests open for over 5 seconds don't count.
        """
        assert self.events is not None
        while not self.events.empty():
            self.events.get_nowait()
        await self.send("Network.enable")
        loop = asyncio.get_running_loop()
        inflight: dict[str, float] = {}
        state = {"loaded": not expect_load, "navigated": expect_load, "last": loop.time()}

        def handle(event: dict) -> None:
            method, params = event["method"], event.get("params", {})
            if method == "Page.loadEventFired" or (
                method == "Page.frameStoppedLoading" and params.get("frameId") == self.target_id
            ):
                state["loaded"] = True  # (a page back from the back-forward cache has no load event)
            elif method == "Page.frameStartedLoading" and params.get("frameId") == self.target_id:
                state["loaded"] = False  # the action started a navigation
                state["navigated"] = True
            elif method == "Network.requestWillBeSent":
                if params.get("type") not in ("WebSocket", "EventSource"):
                    inflight[params["requestId"]] = loop.time()
                    state["last"] = loop.time()
            elif method in ("Network.loadingFinished", "Network.loadingFailed"):
                if inflight.pop(params.get("requestId"), None) is not None:
                    state["last"] = loop.time()

        async def pump(until: float) -> None:
            while (left := until - loop.time()) > 0:
                try:
                    handle(await asyncio.wait_for(self.events.get(), left))
                except TimeoutError:
                    return

        try:
            await action()
            deadline = loop.time() + timeout
            await pump(loop.time() + 0.2)  # a navigation the action started
            while not state["loaded"] and loop.time() < deadline:
                await pump(min(deadline, loop.time() + 0.25))
            cap = min(deadline + settle, loop.time() + settle)
            previous, since = None, loop.time()
            while loop.time() < cap:
                await pump(min(cap, loop.time() + 0.4))
                now = loop.time()
                if not state["loaded"]:
                    continue
                try:
                    text = await self.evaluate(
                        "document.body ? document.body.innerText : ''"
                    ) or ""
                except CDPError:
                    text = ""
                if text != previous:
                    previous, since = text, now
                    continue
                busy = [t for t in inflight.values() if now - t < 5]
                if busy or now - state["last"] < quiet:
                    continue
                # Scripts often fill a page in after a timer, with no request to
                # watch: the text must stay the same for a while, longer when
                # there is hardly any (a "Loading..." placeholder) on a new page.
                short = state["navigated"] and len(text.strip()) < 300
                if now - since >= (STABLE_SHORT if short else STABLE):
                    return
        finally:
            try:
                await self.send("Network.disable")
            except CDPError:
                pass

    async def evaluate(self, expression: str, user_gesture: bool = False) -> Any:
        """Run a script in the page. ``user_gesture`` lets it do what only a
        person's click may, like open a link in a new tab."""
        result = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True,
             "userGesture": user_gesture},
        )
        if "exceptionDetails" in result:
            raise CDPError(result["exceptionDetails"].get("text", "script error"))
        return result["result"].get("value")


    async def key(self, key: str, code: int, text: str = "") -> None:
        """Press and release a key in the focused element."""
        down = {"type": "keyDown", "key": key, "code": key, "windowsVirtualKeyCode": code}
        if text:
            down["text"] = text
        await self.send("Input.dispatchKeyEvent", down)
        await self.send(
            "Input.dispatchKeyEvent",
            {"type": "keyUp", "key": key, "code": key, "windowsVirtualKeyCode": code},
        )
