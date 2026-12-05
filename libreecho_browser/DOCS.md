# LibreEcho Browser

A web browser for your LibreEcho assistant. The assistant uses it to read
web pages and search the web ("look up when the tip opens on Saturday"), and
you use it from the **Browser** entry in the Home Assistant sidebar to sign in
to sites the assistant should be able to read as you, such as a school portal
or a delivery tracker. Sign-ins, two-step codes included, are kept in the
add-on's own browser profile, which is saved with the add-on and its backups.

## Setting up

1. Install and start the add-on.
2. Home Assistant offers the LibreEcho integration the browser
   (Settings > Devices & services shows it as discovered). Accept it.
3. Open **Browser** in the sidebar to sign in to any site you want the
   assistant to read.

## What the assistant can do with it

- **Read a page**: it opens the page in a background tab, takes its text and
  closes the tab.
- **Search**: DuckDuckGo results (titles, links, snippets).
- **See or open the visible page**: "open the parcel tracker login on the
  browser" puts the page on the sidebar's screen for you to sign in.

It reads and navigates only. It never types, clicks, fills in or submits
anything, so a page can't get it to buy, post or send something.

## Options

- **Allow local network addresses** (off): lets it read pages on your own
  network. Off by default so a web page can't point it at devices at home.
- **Screen size** (1280x800): the browser's screen in the live view.

## Privacy

Pages are read by the browser on your Home Assistant machine. Their text
goes to the model you chose for LibreEcho's research work, like anything
else the assistant reads. The API is reachable only from inside Home
Assistant's internal network and needs a token that the add-on hands to the
integration itself.
