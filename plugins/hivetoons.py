"""HiveToons (hivetoons.org): custom React engine, not Madara. Written from a Manga Scout recording + live checks (2026-12-08).
Search:   GET /series/?searchTerm=<q>   (server-rendered; the old ?s=...&post_type=wp-manga is ignored and returns the home page)
          cards: a[href="/series/<slug>"][title] with the cover <img> inside
Series:   /series/<slug>  holds only the newest page of chapters, but its hydration state has post:{id:<n>,slug:"<slug>"}
Chapters: GET https://api.hivetoons.org/api/chapters?postId=<id>&skip=0&take=all&order=desc  -> {post:{chapters:[...]}, totalChapterCount}
          each: number, slug ("chapter-637"), title, price, isPermanentlyLocked; page URL = /series/<slug>/<chapter slug>
Reader:   img[data-reader-page-image] in data-reader-index order (src on storage.hivetoon.com)
Locked/paid chapters are still listed; the site decides what the reader page returns."""
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = 'https://hivetoons.org'
API = 'https://api.hivetoons.org'
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/124.0 Safari/537.36")
_SERIES = re.compile(r'^/series/[^/?#]+/?$')


def _get(url, session=None, params=None, headers=None):
    s = session or requests.Session()
    h = {"User-Agent": _UA, "Referer": BASE + "/"}
    h.update(headers or {})
    r = s.get(url, params=params, timeout=30, headers=h)
    r.raise_for_status()
    return r


def _cards(html):
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for a in soup.select('a[href^="/series/"][title]'):
        href = a.get("href", "")
        if not _SERIES.match(href):
            continue
        url = urljoin(BASE, href.rstrip("/"))
        if url in seen:
            continue
        title = (a.get("title") or "").strip()
        if not title:
            continue
        img = a.find("img")
        thumb = (img.get("src") or img.get("data-src")) if img else None
        seen.add(url)
        out.append({"title": title, "url": url, "thumbnail": thumb or None})
    return out


def search(query, session=None, promote_alt_titles=False):
    return _cards(_get(BASE + "/series/", session, params={"searchTerm": query}).text)


def home_feed(page=1, session=None):
    params = {"page": int(page)} if page and int(page) > 1 else None
    return _cards(_get(BASE + "/series/", session, params=params).text)


def _post_id(html, slug):
    m = re.search(r'post:\$R\[\d+\]=\{id:(\d+),slug:"%s"' % re.escape(slug), html)
    if not m:
        m = re.search(r'mangaPostId:(\d+)', html)
    return m.group(1) if m else None


def chapter_list(url, session=None, *args, **kwargs):
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    pid = _post_id(_get(url, session).text, slug)
    if not pid:
        return []
    data = _get(API + "/api/chapters", session,
                params={"postId": pid, "skip": 0, "take": "all", "order": "desc"},
                headers={"Origin": BASE}).json()
    rows = ((data or {}).get("post") or {}).get("chapters") or []
    chapters, seen = [], set()
    for c in rows:
        cs = c.get("slug")
        if not cs:
            continue
        href = "%s/series/%s/%s" % (BASE, slug, cs)
        if href in seen:
            continue
        seen.add(href)
        num = c.get("number")
        label = "Chapter %s" % (int(num) if isinstance(num, float) and num.is_integer() else num)
        t = (c.get("title") or "").strip()
        chapters.append({"title": "%s: %s" % (label, t) if t else label, "url": href,
                         "_n": num if isinstance(num, (int, float)) else None})
    if chapters and all(c["_n"] is not None for c in chapters):
        chapters.sort(key=lambda c: c["_n"])                    # oldest -> newest
    else:
        chapters.reverse()                                       # API order is newest first
    for c in chapters:
        c.pop("_n", None)
    return chapters


def chapter_images(chapter_url, session=None):
    soup = BeautifulSoup(_get(chapter_url, session).content, "html.parser")
    imgs = soup.select("img[data-reader-page-image]")
    imgs.sort(key=lambda i: int(i.get("data-reader-index") or 0))
    urls = []
    for img in imgs:
        src = img.get("src") or img.get("data-src")
        if src and not src.startswith("data:"):
            src = urljoin(chapter_url, src)
            if src not in urls:
                urls.append(src)
    return urls


SITE = {
    "id": 'hivetoons',
    "name": 'HiveToon',
    "domain": 'hivetoons.org',
    "color": '#f5a623',
    "search_fn": search,
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": chapter_images,
    "home_fn": home_feed,
}
