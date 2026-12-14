"""Drakescans: Next.js reader site (same engine as Drake Scans / Elf Toon). Hand-written 2026-12-06 from the Manga Scout recording scout_recordings/drakecomic.net.
Search: GET /api/search?q=...&contentMode=all returns {"series":[{title, slug, coverImage, type, ...}]}. Series page: /series/<type>/<slug>.
Limit: the series page lists only the first 100 chapters; later ones (e.g. 101-149 of a 149-chapter series) exist as /chapter/N but are not linked there, so they are not listed yet.
Chapters: anchors /series/<type>/<slug>/chapter/<n> on the series page. Images: <img src=/uploads/series/<slug>/c<id>/p0001.webp> on the chapter page."""
import re
from urllib.parse import urljoin, urlsplit

import requests

import common
from common import get_soup
from smart_search import smart_search as _smart

BASE = 'https://drakecomic.net'
_CH = re.compile(r"/chapter/(\d+(?:[.-]\d+)*)/?$")


def _get(url, session=None, **kw):
    s = session or requests
    r = s.get(url, headers=dict(common.HEADERS, Referer=BASE + "/"), timeout=25, **kw)
    r.raise_for_status()
    return r


def search(query, session=None):
    data = _get(BASE + "/api/search", session=session, params={"q": query, "contentMode": "all"}).json()
    out = []
    for s in data.get("series") or []:
        slug = s.get("urlSlug") or s.get("slug")
        if not slug or not s.get("title"):
            continue
        kind = (s.get("type") or "").upper()
        seg = "novel" if kind == "NOVEL" else "comic"
        cover = s.get("coverImage") or ""
        out.append({"title": s["title"], "url": f"{BASE}/series/{seg}/{slug}",
                    "thumbnail": urljoin(BASE, cover) if cover else None})
    return out


def chapter_list(manga_url, session=None):
    soup = get_soup(manga_url, session=session)
    path = urlsplit(manga_url).path.rstrip("/")
    seen, out = set(), []
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0].split("#")[0]
        if not href.startswith(path + "/chapter/") or not _CH.search(href):
            continue
        url = urljoin(BASE, href)
        if url in seen:
            continue
        seen.add(url)
        num = _CH.search(href).group(1)
        out.append((float(num.replace("-", ".")) if num.replace("-", "").replace(".", "").isdigit() else 0.0,
                    {"title": "Chapter " + num, "url": url}))
    out.sort(key=lambda t: t[0])            # oldest first, whatever order the page lists them in
    return [c for _, c in out]


def chapter_images(chapter_url, session=None):
    soup = get_soup(chapter_url, session=session)
    urls = []
    for img in soup.find_all("img"):
        u = (img.get("src") or img.get("data-src") or "").strip()
        if "/uploads/series/" in u and re.search(r"/p\d+[^/]*\.(?:webp|jpe?g|png|avif)$", u, re.I):
            u = urljoin(BASE, u)
            if u not in urls:
                urls.append(u)
    return urls


def home_feed(page=1, session=None):
    soup = get_soup(BASE + "/series" + (f"?page={page}" if page > 1 else ""), session=session)
    best, order, thumbs = {}, [], {}
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0]
        if not re.fullmatch(r"/series/comic/[^/]+", href):
            continue
        text = a.get_text(" ", strip=True)
        h3 = a.find("h3") or (a.find_parent() and a.find_parent().find("h3"))
        if h3 and h3.get_text(strip=True):
            text = h3.get_text(" ", strip=True)
        if href not in best:
            order.append(href)
            best[href] = ""
        if text and text.upper() not in ("MANHUA", "MANHWA", "MANGA", "NOVEL", "COMIC") and len(text) > len(best[href]):
            best[href] = text
        img = a.find("img")
        if img and img.get("src") and href not in thumbs:
            thumbs[href] = urljoin(BASE, img["src"])
    return [{"title": best[h], "url": urljoin(BASE, h), "thumbnail": thumbs.get(h)} for h in order if best[h]]


SITE = {
    "id": 'drakescans',
    "name": 'Drakescans',
    "domain": 'drakecomic.net',
    "color": '#7a6ff0',
    "search_fn": lambda query, session=None, promote_alt_titles=False: _smart(
        search, query, session=session, promote_alt_titles=promote_alt_titles),
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": chapter_images,
    "home_fn": home_feed,
}