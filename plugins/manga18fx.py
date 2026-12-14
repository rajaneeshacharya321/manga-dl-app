"""Manga18fx: hand-written 2026-12-06 from the Manga Scout recording scout_recordings/manga18fx.com and live checks.
Search: /search?q=<q> (div.thumb-manga cards). Chapters: anchors /manga/<slug>/chapter-N on the series page (the "Read First"/"Read Last"
buttons duplicate real entries and are dropped). Images: .read-content img on the chapter page (hosted on img02.manga18fx.com)."""
import re
import urllib.parse
from urllib.parse import urljoin

from common import get_soup
from smart_search import smart_search as _smart

BASE = 'https://manga18fx.com'
_CH = re.compile(r"/chapter-(\d+(?:[-.]\d+)*)/?$")


def search(query, session=None):
    soup = get_soup(BASE + "/search?q=" + urllib.parse.quote_plus(query), session=session, referer=BASE + "/")
    out, seen = [], set()
    for card in soup.select("div.thumb-manga"):
        a = card.find("a", href=True)
        if not a:
            continue
        url = urljoin(BASE, a["href"])
        title = (a.get("title") or "").strip()
        if not title:
            h = card.find_next("h3")
            title = h.get_text(" ", strip=True) if h else ""
        if not title or url in seen:
            continue
        seen.add(url)
        img = card.find("img")
        thumb = (img.get("data-src") or img.get("src") or "").strip() if img else ""
        out.append({"title": title, "url": url, "thumbnail": urljoin(BASE, thumb) if thumb else None})
    return out


def chapter_list(manga_url, session=None):
    soup = get_soup(manga_url, session=session, referer=BASE + "/")
    path = urllib.parse.urlsplit(manga_url).path.rstrip("/")
    found = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0]
        if not href.startswith(path + "/chapter-"):
            continue
        m = _CH.search(href)
        if not m:
            continue
        text = " ".join(a.get_text(" ", strip=True).split())
        if text in ("Read First", "Read Last", "") and href in found:
            continue
        if href not in found or text.startswith("Chapter"):
            found[href] = text if text.startswith("Chapter") else "Chapter " + m.group(1).replace("-", ".")
    def key(h):
        return float(_CH.search(h).group(1).replace("-", "."))
    return [{"title": found[h], "url": urljoin(BASE, h)} for h in sorted(found, key=key)]


def chapter_images(chapter_url, session=None):
    soup = get_soup(chapter_url, session=session, referer=BASE + "/")
    urls = []
    for img in soup.select(".read-content img"):
        u = (img.get("data-src") or img.get("data-lazy-src") or img.get("src") or "").strip()
        if u and not u.startswith("data:"):
            u = urljoin(chapter_url, u)
            if u not in urls:
                urls.append(u)
    return urls


def home_feed(page=1, session=None):
    soup = get_soup(BASE + ("/page/%d" % page if page > 1 else "/"), session=session, referer=BASE + "/")
    out, seen = [], set()
    for card in soup.select("div.thumb-manga"):
        a = card.find("a", href=True)
        if not a or not re.search(r"/manga/[^/]+/?$", a["href"]):
            continue
        url = urljoin(BASE, a["href"])
        title = (a.get("title") or "").strip()
        if not title or url in seen:
            continue
        seen.add(url)
        img = card.find("img")
        thumb = (img.get("data-src") or img.get("src") or "").strip() if img else ""
        out.append({"title": title, "url": url, "thumbnail": urljoin(BASE, thumb) if thumb else None})
    return out


SITE = {
    "id": 'manga18fx',
    "name": 'Manga18fx',
    "domain": 'manga18fx.com',
    "color": '#e0a63f',
    "search_fn": lambda query, session=None, promote_alt_titles=False: _smart(
        search, query, session=session, promote_alt_titles=promote_alt_titles),
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": chapter_images,
    "home_fn": home_feed,
}