"""MangaHentai (mangahentai.me): a custom Thai site, NOT Madara. Series /manga/<slug>, chapters /read/<slug>/<n>, search /search?q=."""
import re
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from common import HEADERS

BASE = "https://mangahentai.me"
_IMG = re.compile(r"https://[^\"'\s<>\\]+/file/[^\"'\s<>\\]+\.(?:jpg|jpeg|png|webp)", re.I)
_PAGE_ALT = re.compile("\u0e2b\u0e19\u0e49\u0e32\\s*(\\d+)\\s*$")   # the Thai word for "page" and a number, at the end of the alt text


def _get(url, session=None, **kw):
    s = session or requests.Session()
    r = s.get(url, headers=HEADERS, timeout=25, **kw)
    r.raise_for_status()
    return r


def search(query, session=None, promote_alt_titles=False):
    r = _get(BASE + "/search", session, params={"q": query})
    soup = BeautifulSoup(r.text, "html.parser")
    out, seen = [], set()
    for a in soup.select("a.card[href]"):
        url = urljoin(BASE + "/", a["href"])
        if "/manga/" not in url or url in seen:
            continue
        seen.add(url)
        cap = a.select_one(".caption")
        title = (a.get("title") or (cap.get_text(strip=True) if cap else "")).strip()
        img = a.select_one(".thumb img")
        entry = {"title": title, "url": url}
        if img and img.get("src"):
            entry["thumbnail"] = urljoin(BASE + "/", img["src"])
        if title:
            out.append(entry)
    return out


def chapter_list(url, session=None, *args, **kwargs):
    """Oldest first. The series page only prints the first chapter and the latest ~18 links, so the numbers in between are filled in:
    /read/<slug>/<n> for every n from the lowest to the highest number found (checked on Dirty Talk: 1..80 all exist)."""
    slug = [p for p in urlsplit(url).path.split("/") if p][-1]
    html = _get(url, session).text
    found = {float(n) for n in re.findall(r"/read/%s/(\d+(?:\.\d+)?)" % re.escape(slug), html)}
    if not found:
        return []
    lo, hi = min(found), max(found)
    nums = set(found)
    if hi - lo < 5000:
        nums |= {float(i) for i in range(int(lo), int(hi) + 1)}
    out = []
    for n in sorted(nums):
        label = "%g" % n
        out.append({"title": "Chapter " + label, "url": "%s/read/%s/%s" % (BASE, slug, label)})
    return out


def chapter_images(chapter_url, session=None):
    """Reader images are <img> tags whose alt text ends in the Thai word for "page" and a number. Older chapters sit under .../file/...,
    newer ones under .../img-api/, so the alt text is what identifies them."""
    html = _get(chapter_url, session).text
    soup = BeautifulSoup(html, "html.parser")
    pages = []
    for img in soup.find_all("img"):
        m = _PAGE_ALT.search((img.get("alt") or "").strip())
        src = (img.get("src") or img.get("data-src") or "").strip()
        if m and src:
            pages.append((int(m.group(1)), urljoin(chapter_url, src)))
    seen, out = set(), []
    for _, u in sorted(pages, key=lambda x: x[0]):
        if u not in seen:
            seen.add(u)
            out.append(u)
    if out:
        return out
    for u in _IMG.findall(html):                       # fallback: any image under /file/
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


SITE = {
    "id": "mangahentai",
    "name": "MangaHentai",
    "domain": "mangahentai.me",
    "color": "#d4568a",
    "search_fn": search,
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": chapter_images,
}