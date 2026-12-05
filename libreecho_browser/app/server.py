"""LibreEcho Browser: the reading API and the live view.

Two listeners:

- **Ingress (8099)**, only for Home Assistant's ingress proxy: the noVNC live
  view of the browser, so a person can sign in to sites (2FA included) from
  the Home Assistant sidebar, at home or away.
- **API (8100)**, on the internal add-on network, for the LibreEcho
  integration, with a bearer token: read a page, search the web, see what the
  visible tab shows, open a page in the visible tab, and page sessions that
  click, type, choose and scroll step by step (browse.py).

A step that would send something off (post a form, "Buy", "Send", "Delete")
is only done when the request says it was confirmed, and passwords and card
details are never typed through the API.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
from pathlib import Path
import secrets
import socket
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse

from aiohttp import ClientSession, WSMsgType, web

from browse import Refused, Sessions
from cdp import Browser, CDPError, Tab
from pagejs import DEEP

_LOGGER = logging.getLogger("libreecho_browser")

DATA = Path(os.environ.get("LEB_DATA", "/data"))
NOVNC = Path(os.environ.get("LEB_NOVNC", "/usr/share/novnc"))
VNC_PORT = int(os.environ.get("LEB_VNC_PORT", "5900"))
INGRESS_PORT = int(os.environ.get("LEB_INGRESS_PORT", "8099"))
API_PORT = int(os.environ.get("LEB_API_PORT", "8100"))
CDP_URL = os.environ.get("LEB_CDP", "http://127.0.0.1:9222")
SUPERVISOR = "http://supervisor"
INGRESS_PEER = "172.30.32.2"

TEXT_DEFAULT = 8000
TEXT_MAX = 30000
PARALLEL_READS = 2
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)")
SEARCH_URL = os.environ.get("LEB_SEARCH_URL", "https://html.duckduckgo.com/html/?q=")

EXTRACT_JS = DEEP + r"""
(() => {
  // An open pop-up (a receipt, a details box) is what the person is looking
  // at: it comes first.
  const popups = __leb.dialogs().map(d => __leb.text(d)).filter(Boolean);
  // One article is the page's story; several (a feed, search results) are
  // read together from the main area.
  const articles = document.querySelectorAll('article');
  const main = document.querySelector('main') || document.querySelector('[role=main]');
  let root = (articles.length === 1 ? articles[0] : null) || main || document.body;
  if (!root) return {title: document.title, text: popups.join('\n\n')};
  const words = e => (e && e.innerText || '').trim().length;
  if (root !== document.body && words(root) < 200 && words(document.body) > 2 * words(root)) {
    root = document.body;  // the "main" part was only a small piece
  }
  root.querySelectorAll(
    'script,style,noscript,template,nav,footer,aside,form,svg,dialog,[role=dialog],'
    + '[role=alertdialog],[aria-modal=true],[role=navigation],[role=banner],[role=contentinfo]'
  ).forEach(e => e.remove());
  let text = __leb.text(root);
  if (popups.length) text = 'Open pop-up:\n' + popups.join('\n\n') + '\n\nPage behind it:\n' + text;
  const desc = document.querySelector('meta[name=description]');
  return {title: document.title, description: desc ? desc.content : '', text};
})()
"""

SEARCH_JS = r"""
(() => Array.from(document.querySelectorAll('.result')).map(r => {
  const a = r.querySelector('a.result__a');
  const s = r.querySelector('.result__snippet');
  return a ? {title: a.innerText.trim(), href: a.href, snippet: s ? s.innerText.trim() : ''} : null;
}).filter(Boolean))()
"""


REDDIT_HOSTS = {"reddit.com", "www.reddit.com", "new.reddit.com"}


def reading_url(url: str) -> str:
    """The address to read a page at, for sites with a lighter version.

    Reddit's new site sends only a few posts and loads the rest as it is
    scrolled; old.reddit.com sends the whole page (25 posts) as plain HTML,
    with the same sign-in, but only to someone signed in: when it shows a
    wall instead (LIGHTER_OK_JS), the page is read from the new site.
    """
    parts = urlparse(url)
    if (parts.hostname or "").lower() in REDDIT_HOSTS and not parts.path.startswith(("/media", "/gallery")):
        return parts._replace(netloc="old.reddit.com").geturl()
    return url


LIGHTER_OK_JS = "document.querySelectorAll('#siteTable .thing').length >= 3"


def options() -> dict[str, Any]:
    try:
        return json.loads((DATA / "options.json").read_text())
    except (OSError, ValueError):
        return {}


def api_token() -> str:
    """The integration's token: made once, kept in /data."""
    path = DATA / "api_token"
    try:
        token = path.read_text().strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    path.write_text(token)
    path.chmod(0o600)
    return token


def _private(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False  # the browser will say it can't find it
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if not address.is_global:
            return True
    return False


def check_url(url: str, allow_local: bool) -> str:
    url = (url or "").strip()
    if url and "://" not in url:
        if SCHEME_RE.match(url):  # javascript:, data:, mailto: ...
            raise Refused("Only web pages (http or https) can be read")
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise Refused("Only web pages (http or https) can be read")
    if parsed.username or parsed.password:
        raise Refused("Addresses with a user name or password can't be read")
    if not allow_local and _private(parsed.hostname):
        raise Refused("Addresses on the local network can't be read (see the add-on's options)")
    return url


def result_link(href: str) -> str:
    """DuckDuckGo's redirect link -> the real address."""
    parsed = urlparse(href)
    if parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return target[0]
    return href


class Reader:
    def __init__(self, browser: Browser, allow_local: bool) -> None:
        self.browser = browser
        self.allow_local = allow_local
        self._slots = asyncio.Semaphore(PARALLEL_READS)
        self.sessions = Sessions(browser, lambda url: check_url(url, allow_local))

    async def read(self, url: str, max_chars: int = TEXT_DEFAULT) -> dict[str, Any]:
        url = check_url(url, self.allow_local)
        max_chars = max(500, min(int(max_chars or TEXT_DEFAULT), TEXT_MAX))
        async with self._slots, Tab(self.browser) as tab:
            lighter = reading_url(url)
            if lighter != url:
                await tab.goto(lighter)
                if not await tab.evaluate(LIGHTER_OK_JS):
                    # Not signed in: the lighter site shows a wall instead.
                    await tab.goto(url)
            else:
                await tab.goto(url)
            final = await tab.evaluate("location.href")
            try:
                check_url(final, self.allow_local)
            except Refused as err:
                raise Refused(f"The page sent the browser elsewhere: {err}") from None
            page = await tab.evaluate(EXTRACT_JS) or {}
        text = page.get("text") or ""
        return {
            "url": final,
            "title": page.get("title") or "",
            "description": page.get("description") or "",
            "text": text[:max_chars],
            "truncated": len(text) > max_chars,
        }

    async def search(self, query: str, limit: int = 8) -> dict[str, Any]:
        query = " ".join((query or "").split())[:300]
        if not query:
            raise Refused("Nothing to search for")
        async with self._slots, Tab(self.browser) as tab:
            await tab.goto(SEARCH_URL + quote_plus(query), settle=3)
            found = await tab.evaluate(SEARCH_JS) or []
        results = []
        for item in found:
            link = result_link(item.get("href", ""))
            if urlparse(link).hostname in (None, "duckduckgo.com") or "/y.js" in link:
                continue  # adverts
            results.append({"title": item["title"], "url": link, "snippet": item["snippet"]})
            if len(results) >= max(1, min(int(limit), 20)):
                break
        return {"query": query, "results": results}

    async def current(self) -> dict[str, Any]:
        """What the visible tab (the one in the live view) shows."""
        pages = [p for p in await self.browser.pages() if not p["url"].startswith("devtools")]
        if not pages:
            return {"url": "", "title": ""}
        page = pages[0]
        return {"url": page["url"], "title": page["title"], "tabs": len(pages)}

    async def open(self, url: str) -> dict[str, Any]:
        """Show a page in the visible tab, e.g. a sign-in page for the person to use."""
        url = check_url(url, self.allow_local)
        pages = [p for p in await self.browser.pages() if not p["url"].startswith("devtools")]
        if pages:
            await self.browser.send("Target.activateTarget", {"targetId": pages[0]["targetId"]})
            attached = await self.browser.send(
                "Target.attachToTarget", {"targetId": pages[0]["targetId"], "flatten": True}
            )
            session = attached["sessionId"]
            try:
                await self.browser.send("Page.navigate", {"url": url}, session)
            finally:
                await self.browser.send("Target.detachFromTarget", {"sessionId": session})
        else:
            await self.browser.send("Target.createTarget", {"url": url})
        return {"opened": url}


# -- the API ------------------------------------------------------------------


def make_api(reader: Reader, token: str) -> web.Application:
    @web.middleware
    async def auth(request: web.Request, handler):
        given = request.headers.get("Authorization", "")
        if not secrets.compare_digest(given.encode(), f"Bearer {token}".encode()):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            return await handler(request)
        except Refused as err:
            return web.json_response({"error": str(err)}, status=400)
        except (CDPError, TimeoutError) as err:
            return web.json_response({"error": f"The browser failed: {err}"}, status=502)

    async def body(request: web.Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise Refused("Send JSON") from None
        if not isinstance(data, dict):
            raise Refused("Send a JSON object")
        return data

    async def health(request: web.Request) -> web.Response:
        await reader.browser.connect(timeout=5)
        return web.json_response(
            {"ok": True, "browser": reader.browser.version.get("Browser", ""), "api": 2}
        )

    async def read(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await reader.read(data.get("url", ""), data.get("max_chars")))

    async def search(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await reader.search(data.get("query", ""), data.get("limit", 8)))

    async def current(request: web.Request) -> web.Response:
        return web.json_response(await reader.current())

    async def open_(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await reader.open(data.get("url", "")))

    async def browse(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await reader.sessions.start(data.get("url", "")))

    async def browse_step(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await reader.sessions.step(data.get("session", ""), data))

    async def browse_close(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response({"closed": await reader.sessions.close(data.get("session", ""))})

    app = web.Application(middlewares=[auth], client_max_size=64 * 1024)
    app.add_routes([
        web.get("/api/health", health),
        web.post("/api/read", read),
        web.post("/api/search", search),
        web.get("/api/current", current),
        web.post("/api/open", open_),
        web.post("/api/browse", browse),
        web.post("/api/browse/step", browse_step),
        web.post("/api/browse/close", browse_close),
    ])
    return app


# -- the live view ---------------------------------------------------------------


def make_ingress(vnc_port: int, only_from: str | None) -> web.Application:
    @web.middleware
    async def ingress_only(request: web.Request, handler):
        if only_from and request.remote != only_from:
            return web.Response(status=403, text="Open this from the Home Assistant sidebar.")
        return await handler(request)

    async def index(request: web.Request) -> web.Response:
        prefix = request.headers.get("X-Ingress-Path", "").rstrip("/")
        # noVNC resolves "path" against the page's own address, so a relative
        # "websockify" lands under the ingress prefix.
        raise web.HTTPFound(
            f"{prefix}/vnc.html?autoconnect=1&resize=scale&reconnect=1&show_dot=1&path=websockify"
        )

    async def websockify(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(protocols=("binary",), max_msg_size=0)
        await ws.prepare(request)
        try:
            vnc_reader, vnc_writer = await asyncio.open_connection("127.0.0.1", vnc_port)
        except OSError:
            await ws.close(message=b"live view not running")
            return ws

        async def to_browser() -> None:
            while data := await vnc_reader.read(65536):
                await ws.send_bytes(data)
            await ws.close()

        pump = asyncio.create_task(to_browser())
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    vnc_writer.write(msg.data)
                    await vnc_writer.drain()
                elif msg.type == WSMsgType.TEXT:
                    vnc_writer.write(msg.data.encode("latin-1"))
                    await vnc_writer.drain()
        finally:
            pump.cancel()
            vnc_writer.close()
        return ws

    app = web.Application(middlewares=[ingress_only])
    app.add_routes([
        web.get("/", index),
        web.get("/websockify", websockify),
        # Older noVNC builds resolve the path from the site root instead.
        web.get(r"/{prefix:.*}/websockify", websockify),
    ])
    if NOVNC.is_dir():
        app.router.add_static("/", NOVNC)
    return app


# -- discovery ------------------------------------------------------------------


async def announce(token: str) -> None:
    """Tell Home Assistant's LibreEcho integration where the API is."""
    supervisor_token = os.environ.get("SUPERVISOR_TOKEN")
    if not supervisor_token:
        _LOGGER.info("Not running under the Supervisor; skipping discovery")
        return
    headers = {"Authorization": f"Bearer {supervisor_token}"}
    async with ClientSession(headers=headers) as session:
        try:
            async with session.get(f"{SUPERVISOR}/addons/self/info") as resp:
                info = (await resp.json()).get("data", {})
            host = info.get("hostname") or socket.gethostname()
            config = {"host": host, "port": API_PORT, "token": token}
            async with session.post(
                f"{SUPERVISOR}/discovery", json={"service": "libreecho", "config": config}
            ) as resp:
                if resp.status >= 400:
                    _LOGGER.warning("Discovery was refused: %s", await resp.text())
                else:
                    _LOGGER.info("Told Home Assistant the browser is at %s:%s", host, API_PORT)
        except Exception as err:  # noqa: BLE001 - the add-on works without it
            _LOGGER.warning("Could not tell Home Assistant about the browser: %s", err)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    opts = options()
    token = os.environ.get("LEB_TOKEN") or api_token()
    browser = Browser(CDP_URL)
    await browser.connect(timeout=60)
    _LOGGER.info("Browser ready: %s", browser.version.get("Browser"))
    reader = Reader(browser, bool(opts.get("allow_local_addresses", False)))

    runners = []
    for app, port in (
        (make_api(reader, token), API_PORT),
        (make_ingress(VNC_PORT, os.environ.get("LEB_INGRESS_PEER", INGRESS_PEER) or None),
         INGRESS_PORT),
    ):
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()
        runners.append(runner)
    await announce(token)
    try:
        await asyncio.Event().wait()
    finally:
        for runner in runners:
            await runner.cleanup()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
