"""Allporncomic: Madara theme with a custom search page and "collections".
Built from real pages (2026-12-08): /?s=<q> renders article.mdr-sr-card (title in h2.mdr-sr-title a, cover in a.mdr-sr-cover img, 24 per page,
pager /page/N/?s=<q>) and ignores post_type=wp-manga. Collections (/collection/<name>/) are listed separately in the search page and are not
series, so they are skipped here. Chapters and images use the shared Madara functions (series pages carry a static li.wp-manga-chapter list,
reader images are img.wp-manga-chapter-img inside div.page-break)."""
import re
import madara
from urllib.parse import urljoin

BASE = 'https://allporncomic.com'
MAX_PAGES = 2          # 24 results per page; a second page is fetched only when the first one is full
_BADGE = re.compile(r"^\s*(?:NEW\s*)?\d+\s*pages?\s*", re.I)   # the site puts "14 pages" and a "NEW" badge inside the chapter link


def _search(query, session=None):
    import requests
    from bs4 import BeautifulSoup
    from common import HEADERS
    s = session or requests.Session()
    out, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        url = BASE + ("/page/%d/" % page if page > 1 else "/")
        r = s.get(url, params={"s": query}, headers=HEADERS, timeout=60)
        r.raise_for_status()
        cards = BeautifulSoup(r.text, "html.parser").select("article.mdr-sr-card")
        for card in cards:
            a = card.select_one(".mdr-sr-title a[href]") or card.select_one("a.mdr-sr-cover[href]")
            if not a:
                continue
            full = urljoin(r.url, a["href"].strip())
            title = a.get_text(" ", strip=True)
            if not title or full in seen:
                continue
            seen.add(full)
            entry = {"title": title, "url": full}
            img = card.select_one(".mdr-sr-cover img")
            th = (img.get("data-src") or img.get("src") or "") if img else ""
            if th and not th.startswith("data:"):
                entry["thumbnail"] = urljoin(r.url, th.strip())
            out.append(entry)
        if len(cards) < 24:
            break
    return out


def search(query, session=None, promote_alt_titles=False):
    from smart_search import smart_search as _generic
    return _generic(_search, query, session=session, promote_alt_titles=promote_alt_titles)


def chapter_list(url, *args, **kwargs):
    """The shared Madara chapter list with the "14 pages" / "NEW" badge text removed from each title."""
    out = []
    for ch in madara.get_chapter_list(url, *args, **kwargs) or []:
        try:
            ch = dict(ch, title=_BADGE.sub("", ch.get("title") or "").strip() or ch.get("title"))
        except (AttributeError, TypeError):
            pass
        out.append(ch)
    return out


SITE = {
    "id": 'allporncomic',
    "name": 'Allporncomic',
    "domain": 'allporncomic.com',
    "color": '#e0a63f',
    "search_fn": search,
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": madara.get_chapter_image_urls,
    "home_fn": lambda page=1, session=None: madara.get_home_listing(BASE + "/porncomic", page=page, session=session),
}
