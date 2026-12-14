"""HotComics (hotcomics.io, formerly hotcomics.me): custom engine, not Madara. Written from a Manga Scout recording (2026-12-07).
Search:   GET /en/search?keyword=<q>  -> ul.normal > li[itemtype=ComicSeries] > a  (h4.title, img)
Series:   /en/<slug>/<id>.html        -> li.normal_ep, the episode URL sits inside onclick="popupLogin('<url>', ...)"
Episode:  img#set_image_N             -> src, or data-src / data-backup-sources when lazy-loaded
Some episodes may be login-gated; those are still listed, the site decides what the images request returns."""
import json
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = 'https://hotcomics.io'
_POPUP = re.compile(r"popupLogin\(\s*'([^']+)'")


def _soup(url, session=None, params=None):
    s = session or requests.Session()
    r = s.get(url, params=params, timeout=25, headers={"Referer": BASE + "/"})
    r.raise_for_status()
    return BeautifulSoup(r.content, "html.parser")


def _cards(soup):
    out, seen = [], set()
    for a in soup.select('li[itemtype*="ComicSeries"] > a[href]'):
        href = urljoin(BASE, a["href"])
        if not href.endswith(".html") or href in seen:
            continue
        t = a.select_one("h4.title")
        title = (t.get_text(" ", strip=True) if t else "") or (a.select_one("img") or {}).get("alt", "")
        if not title:
            continue
        img = a.select_one("img")
        thumb = ((img.get("src") or img.get("data-src")) if img else None) or None
        seen.add(href)
        out.append({"title": title, "url": href, "thumbnail": thumb})
    return out


def search(query, session=None, promote_alt_titles=False):
    return _cards(_soup(BASE + "/en/search", session, params={"keyword": query}))


def home_feed(page=1, session=None):
    if page and int(page) > 1:
        return []
    return _cards(_soup(BASE + "/en/", session))


def chapter_list(url, session=None, *args, **kwargs):
    soup = _soup(url, session)
    chapters, seen = [], set()
    for li in soup.select("li.normal_ep"):
        a = li.find("a")
        m = _POPUP.search((a.get("onclick") if a else "") or "")
        href = m.group(1) if m else (urljoin(BASE, a["href"]) if a and a.get("href") else "")
        if not href or href in seen:
            continue
        seen.add(href)
        title_el = li.select_one(".cell-title strong")
        num_el = li.select_one(".cell-num .num")
        title = title_el.get_text(" ", strip=True) if title_el else ""
        num = num_el.get_text(strip=True) if num_el else ""
        if num.isdigit():
            title = ("Episode %s - %s" % (num, title)) if title else "Episode %s" % num
        chapters.append({"title": title or href.rsplit("/", 1)[-1], "url": href, "_n": int(num) if num.isdigit() else None})
    if chapters and all(c["_n"] is not None for c in chapters):
        chapters.sort(key=lambda c: c["_n"])                      # oldest -> newest, whatever order the page uses
    for c in chapters:
        c.pop("_n", None)
    return chapters


def chapter_images(chapter_url, session=None):
    soup = _soup(chapter_url, session)
    urls = []
    for img in soup.find_all("img", id=re.compile(r"^set_image_\d+$")):
        src = img.get("src") or img.get("data-src")
        if not src or src.startswith("data:"):
            try:
                src = (json.loads(img.get("data-backup-sources") or "[]") or [None])[0]
            except ValueError:
                src = None
        if src and src not in urls:
            urls.append(urljoin(chapter_url, src))
    return urls


SITE = {
    "id": 'hotcomics',
    "name": 'HotComics',
    "domain": 'hotcomics.io',
    "color": '#e5484d',
    "search_fn": search,
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": chapter_images,
    "home_fn": home_feed,
}
