"""Page sessions: let the assistant click, type, choose and scroll, step by step.

A session is a background tab that stays open between requests (closed after
``IDLE`` seconds unused). Each answer lists the page's visible controls with
numbers ("refs"); the next step names a ref.

Steps that would send something off (a form posted, a "Buy", "Send", "Post",
"Delete"... button, Enter in a form that isn't a search) are not done unless
the request says ``confirmed``; without it the answer says what would happen,
so the assistant can ask the person first. Passwords and card details are
never typed: the person types those in the live view.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from typing import Any, Callable

from cdp import Browser, CDPError, Tab
from pagejs import DEEP

IDLE = 600
MAX_SESSIONS = 3
TEXT_CHARS = 4000
TYPE_MAX = 500

RISKY_RE = re.compile(
    r"\b(buy|purchase|order|checkout|check out|pay|place|subscribe|unsubscribe|donate|"
    r"send|post|publish|submit|reply|comment|share|tweet|delete|remove|cancel|confirm|"
    r"sign up|register|create account|book|reserve|transfer|apply|vote|upvote|downvote|"
    r"follow|like|accept|agree|join|save changes|update account|add to cart|add to basket)\b",
    re.I,
)

SNAPSHOT_JS = DEEP + r"""
(() => {
  const sel = 'a[href],button,input:not([type=hidden]),select,textarea,summary,'
    + '[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=option],'
    + '[role=switch],[role=combobox],[contenteditable=true]';
  __leb.all('[data-leb-ref]').forEach(e => e.removeAttribute('data-leb-ref'));
  const out = [];
  let n = 0;
  // Controls in an open pop-up first: they're what the person can use now.
  const popups = __leb.dialogs();
  const seen = new Set();
  const candidates = [...popups.flatMap(d => __leb.all(sel, d)), ...__leb.all(sel)]
    .filter(el => !seen.has(el) && seen.add(el));
  for (const el of candidates) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
    if (el.disabled) continue;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    let kind = el.getAttribute('role') || (
      tag === 'a' ? 'link'
      : tag === 'input' ? (['submit', 'button', 'reset', 'image'].includes(type) ? 'button'
        : ['checkbox', 'radio'].includes(type) ? type : 'textbox')
      : tag === 'textarea' ? 'textbox' : tag === 'select' ? 'select'
      : el.isContentEditable ? 'textbox' : tag);
    const label = (el.getAttribute('aria-label') || (kind !== 'textbox' && kind !== 'select' && el.innerText)
      || (kind === 'button' && el.value) || el.getAttribute('placeholder')
      || el.getAttribute('title') || el.getAttribute('alt')
      || (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('name') || '')
      .replace(/\s+/g, ' ').trim().slice(0, 80);
    if (!label && kind === 'link') continue;
    n++;
    el.setAttribute('data-leb-ref', String(n));
    const item = {ref: n, kind, label};
    if (kind === 'textbox') {
      item.value = type === 'password' ? '' : String(el.value || el.innerText || '').slice(0, 60);
      if (type && type !== 'text') item.type = type;
    }
    if (kind === 'select') item.options = [...el.options].slice(0, 20).map(o => o.text.trim());
    if (type === 'checkbox' || type === 'radio') item.checked = el.checked;
    if (r.bottom < 0 || r.top > innerHeight) item.offscreen = true;
    if (popups.some(d => d.contains(el))) item.popup = true;
    out.push(item);
    if (n >= 150) break;
  }
  let text = document.body ? __leb.text(document.body) : '';
  if (popups.length) {
    const shown = popups.map(d => __leb.text(d));
    for (const t of shown) text = text.replace(t, '');
    text = 'Open pop-up:\n' + shown.join('\n\n') + '\n\nPage behind it:\n' + text.trim();
  }
  return {url: location.href, title: document.title, elements: out, text,
    scroll: {y: Math.round(scrollY), height: document.documentElement.scrollHeight, view: innerHeight}};
})()
"""

INSPECT_JS = r"""
(ref => {
  const el = __leb.all('[data-leb-ref="' + ref + '"]')[0];
  if (!el) return null;
  el.scrollIntoView({block: 'center', inline: 'center'});
  const r = el.getBoundingClientRect();
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') || '').toLowerCase();
  const form = el.form || el.closest('form');
  const hint = [el.name, el.id, el.getAttribute('placeholder'), el.getAttribute('aria-label')]
    .filter(Boolean).join(' ');
  const auto = el.getAttribute('autocomplete') || '';
  return {
    x: r.left + r.width / 2, y: r.top + r.height / 2, tag, type,
    label: (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('title')
      || el.getAttribute('placeholder') || '').replace(/\s+/g, ' ').trim().slice(0, 80),
    submits: !!form && ((tag === 'button' && (type === '' || type === 'submit'))
      || (tag === 'input' && ['submit', 'image'].includes(type))),
    form: form ? {
      method: (form.getAttribute('method') || 'get').toLowerCase(),
      search: form.getAttribute('role') === 'search' || !!form.querySelector('input[type=search]')
        || /search/i.test((form.getAttribute('action') || '') + ' ' + form.id + ' ' + form.className),
    } : null,
    secret: type === 'password' || /^cc-|one-time-code|current-password|new-password/.test(auto)
      || /card.?num|cvv|cvc|security.?code|passw/i.test(hint),
    editable: tag === 'textarea' || el.isContentEditable || (tag === 'input'
      && !['submit', 'button', 'reset', 'image', 'checkbox', 'radio', 'file', 'range', 'color'].includes(type)),
    select: tag === 'select',
  };
})
"""


CLICK_JS = r"""
(e => {
  if (!e) return false;
  const r = e.getBoundingClientRect();
  const at = {bubbles: true, cancelable: true, view: window, button: 0,
    clientX: r.left + r.width / 2, clientY: r.top + r.height / 2};
  e.dispatchEvent(new PointerEvent('pointerdown', at));
  e.dispatchEvent(new MouseEvent('mousedown', at));
  if (e.focus) e.focus();
  e.dispatchEvent(new PointerEvent('pointerup', at));
  e.dispatchEvent(new MouseEvent('mouseup', at));
  e.click();
  return true;
})(__leb.all('[data-leb-ref="%d"]')[0])
"""


class Refused(Exception):
    """A step the API won't do; the message is safe to show."""


def risky(info: dict[str, Any], action: str, enter: bool = False) -> str | None:
    """Why this step needs the person's OK first, or None."""
    form = info.get("form") or {}
    label = info.get("label") or ""
    if action == "click":
        if info.get("submits") and not (form.get("search") or form.get("method") == "get"):
            return f"it sends the form ('{label or 'submit'}')"
        if RISKY_RE.search(label):
            return f"the button says '{label}'"
    if action == "type" and enter and form and not form.get("search") and form.get("method") != "get":
        return "pressing Enter sends the form"
    return None


class Session:
    def __init__(self, tab: Tab) -> None:
        self.tab = tab
        self.id = secrets.token_urlsafe(9)
        self.used = time.monotonic()
        self.lock = asyncio.Lock()


class Sessions:
    def __init__(self, browser: Browser, check_url: Callable[[str], str]) -> None:
        self.browser = browser
        self.check_url = check_url
        self._sessions: dict[str, Session] = {}

    async def start(self, url: str) -> dict[str, Any]:
        url = self.check_url(url)
        await self.reap()
        while len(self._sessions) >= MAX_SESSIONS:
            oldest = min(self._sessions.values(), key=lambda s: s.used)
            await self.close(oldest.id)
        tab = Tab(self.browser)
        await tab.__aenter__()
        session = Session(tab)
        self._sessions[session.id] = session
        try:
            async with session.lock:
                await tab.goto(url)
                return await self._answer(session)
        except Exception:
            await self.close(session.id)
            raise

    async def step(self, session_id: str, data: dict[str, Any]) -> dict[str, Any]:
        await self.reap()
        session = self._sessions.get(session_id or "")
        if session is None:
            raise Refused("That page session has ended: start again from the address")
        async with session.lock:
            session.used = time.monotonic()
            result = await self._do(session, data)
            if result is not None:
                return result
            return await self._answer(session)

    async def _do(self, session: Session, data: dict[str, Any]) -> dict | None:
        tab = session.tab
        action = data.get("action")
        confirmed = data.get("confirmed") is True
        if action == "open":
            url = self.check_url(data.get("url", ""))
            await tab.goto(url)
            return None
        if action == "back":
            await tab.run(lambda: tab.evaluate("history.back()"), settle=8)
            return None
        if action == "scroll":
            where = data.get("direction", "down")
            js = {
                "down": "scrollBy(0, innerHeight * 0.8)", "up": "scrollBy(0, -innerHeight * 0.8)",
                "top": "scrollTo(0, 0)", "bottom": "scrollTo(0, document.documentElement.scrollHeight)",
            }.get(where)
            if js is None:
                raise Refused("direction is down, up, top or bottom")
            await tab.run(lambda: tab.evaluate(js), timeout=5, settle=5)
            return None
        if action not in ("click", "type", "select"):
            raise Refused("action is open, click, type, select, scroll or back")
        try:
            ref = int(data.get("ref"))
        except (TypeError, ValueError):
            raise Refused("Name the control by its ref number") from None
        info = await tab.evaluate(f"{DEEP}({INSPECT_JS})({ref})")
        if not info:
            raise Refused(f"There is no control {ref} on the page now; look at the new list")
        enter = data.get("enter") is True
        if action == "type":
            if info.get("secret"):
                raise Refused(
                    "Passwords, codes and card details aren't typed by the assistant: "
                    "the person types them in Browser, in the Home Assistant sidebar"
                )
            if not info.get("editable"):
                raise Refused(f"Control {ref} isn't a text box")
        if action == "select" and not info.get("select"):
            raise Refused(f"Control {ref} isn't a list to choose from")
        why = risky(info, action, enter)
        if why and not confirmed:
            return {
                "needs_confirmation": True,
                "why": why,
                "step": {k: data[k] for k in ("action", "ref", "text", "option", "enter") if k in data},
                "url": await tab.evaluate("location.href"),
            }
        if action == "click":
            # Mouse events through the protocol wait for a frame, which a
            # background tab doesn't draw: press it from the page instead.
            before = set(await tab.opened())
            await tab.run(lambda: tab.evaluate(DEEP + CLICK_JS % ref, user_gesture=True), settle=10)
            await self._follow(session, before)
        elif action == "type":
            text = str(data.get("text", ""))[:TYPE_MAX]

            async def typing() -> None:
                await tab.evaluate(
                    DEEP + f"(e => {{ e.focus(); if (e.select) e.select(); "
                    f"else document.execCommand('selectAll'); }})"
                    f"(__leb.all('[data-leb-ref=\"{ref}\"]')[0])"
                )
                await tab.send("Input.insertText", {"text": text})
                if enter:
                    await tab.key("Enter", 13, "\r")

            before = set(await tab.opened())
            await tab.run(typing, settle=10 if enter else 3)
            if enter:
                await self._follow(session, before)
        else:
            option = json.dumps(str(data.get("option", "")))
            chosen = await tab.evaluate(
                DEEP + f"(e => {{ const o = [...e.options].find(o => o.text.trim() === {option}"
                f" || o.value === {option}); if (!o) return false; e.value = o.value;"
                f" e.dispatchEvent(new Event('input', {{bubbles: true}}));"
                f" e.dispatchEvent(new Event('change', {{bubbles: true}})); return true; }})"
                f"(__leb.all('[data-leb-ref=\"{ref}\"]')[0])"
            )
            if not chosen:
                raise Refused(f"Control {ref} has no option {data.get('option')!r}")
            await tab.run(lambda: asyncio.sleep(0), timeout=5, settle=5)
        return None

    async def _follow(self, session: Session, before: set[str]) -> None:
        """If the step opened a new tab (a receipt, a details page), carry on there."""
        new = [t for t in await session.tab.opened() if t not in before]
        if not new:
            return
        old = session.tab
        tab = await Tab(self.browser).adopt(new[-1])
        session.tab = tab
        try:
            loading = await tab.evaluate("document.readyState") != "complete"
            await tab.run(lambda: asyncio.sleep(0), timeout=15, settle=8, expect_load=loading)
        except CDPError:
            pass
        await old.__aexit__(None, None, None)

    async def _answer(self, session: Session) -> dict[str, Any]:
        page = await session.tab.evaluate(SNAPSHOT_JS) or {}
        try:
            self.check_url(page.get("url", ""))
        except Exception as err:  # noqa: BLE001 - the same refusal as reading
            await self.close(session.id)
            raise Refused(f"The page went somewhere that can't be used: {err}") from None
        text = page.get("text") or ""
        return {
            "session": session.id,
            "url": page.get("url", ""),
            "title": page.get("title", ""),
            "text": text[:TEXT_CHARS],
            "truncated": len(text) > TEXT_CHARS,
            "elements": page.get("elements", []),
            "scroll": page.get("scroll", {}),
        }

    async def close(self, session_id: str) -> bool:
        session = self._sessions.pop(session_id or "", None)
        if session is None:
            return False
        try:
            await session.tab.__aexit__(None, None, None)
        except CDPError:
            pass
        return True

    async def reap(self) -> None:
        now = time.monotonic()
        for session in [s for s in self._sessions.values() if now - s.used > IDLE]:
            if not session.lock.locked():
                await self.close(session.id)
