# Changelog

## 0.2.1

- Open pop-ups (receipts, details boxes, dialogs) are read first, and their
  buttons are listed first. Reading a page no longer drops a pop-up, or the
  page behind one that hides itself from screen readers while it is open.
- Text and controls inside web components (shadow DOM) and same-site frames
  are read too.
- A click that opens a new tab (like "View receipt" in a new window) carries
  the page session on in that tab. Clicks now count as a person's click, so
  sites let them open tabs.

## 0.2.0

- Page sessions: the assistant can work through a page step by step (click,
  type, choose, scroll, back). Each answer lists the page's controls by
  number. Steps that would send something off are held until the person
  says yes; passwords and card details are refused.
- Clicks are pressed from inside the page, since a background tab draws no
  frames for protocol mouse events. Going back to a cached page no longer
  waits for a load event that never comes.

## 0.1.6

- old.reddit.com only shows its posts to someone signed in. When it shows
  a wall instead, the page is read from the new site (fewer posts).

## 0.1.5

- Reddit pages are read from old.reddit.com, which sends the whole page
  (25 posts) at once with the same sign-in; the new site sends only a few
  and loads the rest while scrolling.

## 0.1.4

- Feeds are read whole. A page with many articles (Reddit's front page,
  news lists, search results) was read as only its first article; now the
  main area is read, and the whole page when the main area is tiny.

## 0.1.3

- Pages are read once they have really finished: after the load event the
  browser waits until no requests are in flight and the text has stopped
  changing (longer while there is hardly any text, like a "Loading..."
  placeholder), for at most 12 seconds more. Pages that fill themselves in
  with scripts are no longer read half-empty.

## 0.1.2

- The live view in the sidebar connects (its websocket address doubled the
  ingress prefix).

## 0.1.1

- Home Assistant now finds the browser by itself: the start script gets the
  Supervisor token (it ran without it, so discovery was skipped).
- Quieter log: Chromium's harmless D-Bus messages are no longer shown.

## 0.1.0

- First version: Chromium with a saved profile, live view in the sidebar,
  and a read-only API (read a page, search, see or open the visible page)
  for the LibreEcho integration, found by Home Assistant automatically.
