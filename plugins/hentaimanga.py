"""HentaiManga (hentaimanga.me): small static custom engine ("madtheme" guess in the recording is wrong for the markup). Written
from a Manga Scout recording + live checks (2026-12-08).
Catalogue: GET /manga/ lists EVERY title on one page (no pagination: /manga/page/2/ is a 404, ?page=2 returns the same page).
Search:    the site's ?q= is ignored by the server; its own search box filters those cards in the browser against each
           article.manga-card[data-search] text. This plugin does the same: fetch /manga/ once (cached), keep cards whose
           data-search holds every word typed.
Series:    ul#chapter-list > li[data-chapter-item][data-chapter-number] > a   (all chapters are in the page)
Chapter:   img[src^="/assets/images/chapters/..."] in page order."""
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = 'https://hentaimanga.me'
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/124.0 Safari/537.36")
_CACHE = {"t": 0.0, "cards": []}
_TTL = 600


def _soup(url, session=None):
    s = session or requests.Session()
    r = s.get(url, timeout=30, headers={"User-Agent": _UA, "Referer": BASE + "/"})
    r.raise_for_status()
    return BeautifulSoup(r.content, "html.parser")


def _catalogue(session=None):
    if _CACHE["cards"] and time.time() - _CACHE["t"] < _TTL:
        return _CACHE["cards"]
    out, seen = [], set()
    for art in _soup(BASE + "/manga/", session).select("article.manga-card"):
        a = art.select_one("h2 a[href]") or art.select_one("a.cover-link[href]")
        if not a:
            continue
        url = urljoin(BASE, a["href"])
        title = a.get_text(" ", strip=True)
        if not title or url in seen:
            continue
        img = art.select_one("img")
        thumb = urljoin(BASE, img["src"]) if img and img.get("src") else None
        seen.add(url)
        out.append({"title": title, "url": url, "thumbnail": thumb,
                    "_hay": ((art.get("data-search") or "") + " " + title).lower()})
    if out:
        _CACHE.update(t=time.time(), cards=out)
    return out


def _public(cards):
    return [{k: v for k, v in c.items() if not k.startswith("_")} for c in cards]


def search(query, session=None, promote_alt_titles=False):
    words = [w for w in re.split(r"\s+", (query or "").lower().strip()) if w]
    cards = _catalogue(session)
    if not words:
        return _public(cards)
    return _public([c for c in cards if all(w in c["_hay"] for w in words)])


def home_feed(page=1, session=None):
    if page and int(page) > 1:
        return []
    return _public(_catalogue(session))


def chapter_list(url, session=None, *args, **kwargs):
    soup = _soup(url, session)
    chapters, seen = [], set()
    for li in soup.select("#chapter-list li[data-chapter-item]"):
        a = li.find("a", href=True)
        if not a:
            continue
        href = urljoin(BASE, a["href"])
        if href in seen:
            continue
        seen.add(href)
        try:
            n = float(li.get("data-chapter-number"))
        except (TypeError, ValueError):
            n = None
        chapters.append({"title": a.get_text(" ", strip=True) or href.rstrip("/").rsplit("/", 1)[-1],
                         "url": href, "_n": n})
    if chapters and all(c["_n"] is not None for c in chapters):
        chapters.sort(key=lambda c: c["_n"])                    # oldest -> newest
    else:
        chapters.reverse()                                       # the page lists newest first
    for c in chapters:
        c.pop("_n", None)
    return chapters


def chapter_images(chapter_url, session=None):
    soup = _soup(chapter_url, session)
    urls = []
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if "/assets/images/chapters/" in src:
            src = urljoin(chapter_url, src)
            if src not in urls:
                urls.append(src)
    return urls


SITE = {
    "id": 'hentaimanga',
    "name": 'Hentaimanga',
    "domain": 'hentaimanga.me',
    "color": '#4f7ce0',
    "search_fn": search,
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": chapter_images,
    "home_fn": home_feed,
}
