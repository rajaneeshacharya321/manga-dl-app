# Manga DL (PC)

A local manga downloader and reader with a web interface. It runs on your own computer: a small
Python server starts, your browser opens, and you search, read and download from many manga sites in
one place.

> **Status:** personal project in active development. Sites change often, so some sources will
> be broken at any given time (the app tracks which ones work, see *Site health* below).

## Features

- **One search for many sites.** About 90 site scrapers (Madara, MangaThemesia and other engines),
  searched together, with a **Titles** selector: search the title as typed, add alternative titles
  (English / native), or choose a custom number of titles.
- **Explore** a site's home feed, hide sites you don't use, pin your favourites to a fixed rank and
  restore removed sites.
- **Reader** with reading progress, and a **Home / History** page with a progress ring on every
  title, plus **Favorites**.
- **Downloads queue** that keeps finished jobs; chapters are saved to a folder you choose.
- **Local library**: scan folders of downloaded chapters and read them offline.
- **Site health**: a verifier and ranking system that learns which sites currently answer, and
  moves working ones to the top.
- **Cloudflare helper**: an optional in-app "Solve" window (Windows, via Edge WebView2) for sites
  that show a browser check.
- **Plugins**: add a site by dropping a `.py` file into `plugins/`, no rebuild needed
  (see [`plugins/README.md`](plugins/README.md)).
- **Backups and settings** for directories, downloads and updates.
- **Android app** built from the same code (see [`android/`](android/README.md)). APK builds are published in [manga-dl-apk](https://github.com/rajaneeshacharya321/manga-dl-apk/releases).

## Why this exists

Following a series across many sites means a pile of tabs, different readers and no memory of where you stopped. Manga DL puts search, reading and downloading in one place, remembers your progress, and keeps the chapters you save readable offline.

## Install

**Android (7.0 or newer):** download `MangaDL.apk` from the [latest release](https://github.com/rajaneeshacharya321/manga-dl-apk/releases/latest), open it, and allow installs from your browser or file manager when Android asks.

**PC, from source** (needs Python 3):

```bash
git clone https://github.com/rajaneeshacharya321/manga-dl-app.git
cd manga-dl-app
pip install -r requirements.txt
python launcher.py        # starts the server and opens your browser
```

`pywebview` in `requirements.txt` is optional: it is only used for the Cloudflare "Solve" window. A Windows exe can be built with the `build-exe.yml` workflow in the Actions tab.

Your data lives in `MangaDL_data/` next to the program. Downloads go to `~/manga_dl/downloads` (changeable in Settings).

## How to use

1. **Search.** Type a title; the sites are searched together. The **Titles** selector adds the English or native title.
2. **Read.** Open a result and pick a chapter. Your progress shows as a ring on the title and in **Home / History**.
3. **Download.** Queue chapters, then read them offline from the local library.
4. **Tidy up.** Pin favourite sites, hide ones you don't use, and use **Solve** if a site shows a Cloudflare check (Windows).

## Tests

```bash
python -m unittest discover -s tests     # offline unit tests
node tests/browser_smoke.mjs             # headless Chrome/Edge smoke test of the web UI
```

## Project layout

| Path | What it does |
|------|--------------|
| `server.py` | Flask server and the API behind the web UI |
| `launcher.py` | Starts the server and opens the browser (used by the exe) |
| `sites.py`, `madara.py`, `mangathemesia.py`, ... | Site definitions and scraper engines |
| `smart_search.py`, `search_policy.py`, `title_lookup.py` | Multi-title search and ranking |
| `site_health.py`, `site_prefs.py` | Which sites work, hidden / pinned sites |
| `static/` | The web UI (HTML, CSS, JavaScript) |
| `plugins/` | Extra sites loaded at start-up |
| `android/` | Android wrapper app (Chaquopy) |
| `docs/HANDOFF.md` | Long design and change notes |

## Responsible use

This tool does not host or distribute any manga. It fetches pages from third-party websites that you
could also open in a browser. Many of these sites publish content without the rights holders'
permission, and some contain adult content. You are responsible for following the law and each
site's terms where you live, and for supporting official releases when they are available. The
project has no affiliation with any of the sites.

## License

[MIT](LICENSE)
