# LibreEcho Browser add-on

[![Add repository to my Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fpowdermilkman%2Flibreecho-browser)

A Home Assistant add-on that gives the
[LibreEcho integration](https://github.com/powdermilkman/ha-libreecho) a real
web browser: Chromium with a saved profile, a live view in the sidebar for
signing in to sites, and a small read-only API the integration's Browser
plugin uses to read pages and search.

See [the add-on's documentation](libreecho_browser/DOCS.md).

This repository also holds the **Wake Word Trainer** add-on
(`wake_word_trainer/`): TaterTotterson's microWakeWord trainer, training on
the CPU, in the sidebar. See [its documentation](wake_word_trainer/DOCS.md).

## How it fits together

```
Echo / Voice PE ──> LibreEcho integration ──(token, internal network)──> API :8100
                                                                         │ CDP
                    HA sidebar "Browser" ──(ingress)──> noVNC :8099 ──> Chromium (/data/profile)
```

- `libreecho_browser/run.sh` starts Xvfb, Chromium (debugging port on
  127.0.0.1 only), x11vnc (localhost only) and the server.
- `libreecho_browser/app/server.py` serves the API (bearer token, made on
  first start and kept in `/data/api_token`) and the ingress live view
  (noVNC, with its websocket bridged to x11vnc; only Home Assistant's ingress
  proxy may connect). On start it tells Home Assistant where the API is
  (Supervisor discovery, service `libreecho`).
- `libreecho_browser/app/cdp.py` is a minimal Chrome DevTools Protocol client.

### API (version 1)

All requests need `Authorization: Bearer <token>`.

| Request | Body | Answer |
|---|---|---|
| `GET /api/health` | | `{ok, browser, api}` |
| `POST /api/read` | `{url, max_chars?}` (500–30000, default 8000) | `{url, title, description, text, truncated}` |
| `POST /api/search` | `{query, limit?}` | `{query, results: [{title, url, snippet}]}` |
| `GET /api/current` | | `{url, title, tabs}` of the visible tab |
| `POST /api/open` | `{url}` | shows the page in the visible tab |

Only http(s) addresses; local network addresses are refused unless the
option allows them (checked again after redirects). Errors come back as
`{error}` with status 400 (refused) or 502 (the browser failed).

## Developing

```sh
pip install aiohttp pytest pytest-aiohttp
pytest tests
```

The tests start no browser. To try the API by hand, start Chromium with
`--remote-debugging-port=9222`, then
`LEB_DATA=/tmp/leb LEB_TOKEN=dev LEB_INGRESS_PEER= python libreecho_browser/app/server.py`.
