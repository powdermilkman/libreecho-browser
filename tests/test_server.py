"""API checks without a browser: a stub reader stands in for Chromium."""

import pytest

import server
from server import Refused, check_url, make_api, make_ingress, result_link


def test_check_url_adds_https_and_refuses_other_schemes():
    assert check_url("example.com/x", allow_local=True) == "https://example.com/x"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "chrome://settings", "", "http://"):
        with pytest.raises(Refused):
            check_url(bad, allow_local=True)
    with pytest.raises(Refused):
        check_url("http://user:pw@example.com", allow_local=True)


def test_check_url_refuses_local_addresses_unless_allowed():
    for local in ("http://127.0.0.1:8123", "http://192.168.1.1", "http://[::1]/", "http://169.254.169.254/"):
        with pytest.raises(Refused):
            check_url(local, allow_local=False)
        assert check_url(local, allow_local=True) == local


def test_result_link_unwraps_duckduckgo():
    href = "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.home-assistant.io%2F&rut=x"
    assert result_link(href) == "https://www.home-assistant.io/"
    assert result_link("https://example.com/a") == "https://example.com/a"


class StubBrowser:
    version = {"Browser": "Chrome/1"}

    async def connect(self, timeout=30):
        pass


class StubReader:
    browser = StubBrowser()

    async def read(self, url, max_chars=None):
        check_url(url, allow_local=False)
        return {"url": url, "text": "hi"}

    async def search(self, query, limit=8):
        return {"query": query, "results": []}

    async def current(self):
        return {"url": "about:blank", "title": ""}

    async def open(self, url):
        return {"opened": url}


async def test_api_needs_the_token(aiohttp_client):
    client = await aiohttp_client(make_api(StubReader(), "secret"))
    assert (await client.get("/api/health")).status == 401
    assert (await client.get("/api/health", headers={"Authorization": "Bearer nope"})).status == 401
    resp = await client.get("/api/health", headers={"Authorization": "Bearer secret"})
    assert resp.status == 200
    assert (await resp.json())["api"] == 2


async def test_api_read_and_refusals(aiohttp_client):
    client = await aiohttp_client(make_api(StubReader(), "s"))
    auth = {"Authorization": "Bearer s"}
    resp = await client.post("/api/read", json={"url": "https://example.com"}, headers=auth)
    assert (await resp.json())["text"] == "hi"
    resp = await client.post("/api/read", json={"url": "http://10.0.0.1"}, headers=auth)
    assert resp.status == 400
    assert "local network" in (await resp.json())["error"]
    resp = await client.post("/api/read", data="not json", headers=auth)
    assert resp.status == 400


async def test_ingress_only_from_the_proxy_and_redirects_into_novnc(aiohttp_client):
    client = await aiohttp_client(make_ingress(5900, "172.30.32.2"))
    assert (await client.get("/")).status == 403
    client = await aiohttp_client(make_ingress(5900, None))
    resp = await client.get(
        "/", headers={"X-Ingress-Path": "/api/hassio_ingress/abc"}, allow_redirects=False
    )
    assert resp.status == 302
    location = resp.headers["Location"]
    assert location.startswith("/api/hassio_ingress/abc/vnc.html?")
    assert location.endswith("path=websockify")


def test_token_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATA", tmp_path)
    first = server.api_token()
    assert len(first) > 30
    assert server.api_token() == first


def test_reddit_is_read_from_old_reddit():
    assert server.reading_url("https://www.reddit.com/") == "https://old.reddit.com/"
    assert server.reading_url("https://reddit.com/r/aww/top") == "https://old.reddit.com/r/aww/top"
    assert server.reading_url("https://www.reddit.com/media?url=x") == "https://www.reddit.com/media?url=x"
    assert server.reading_url("https://example.com/") == "https://example.com/"
