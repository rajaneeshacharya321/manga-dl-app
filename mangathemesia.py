"""
Parser for sites running the "MangaThemesia" WordPress theme family
(class names like .bs/.bsx/.bigor/.tt/.limit/.chfiv) -- a different theme
from Madara, so madara.py's selectors never match these sites at all.

Confirmed against REAL saved HTML from arenascan.com:
  - homepage (https://arenascan.com/)
  - https://arenascan.com/page/2/

Card markup (confirmed, appears identically on both saved pages):
    <div class="bs styletere stylefiv">
      <div class="bsx">
        <a href="https://arenascan.com/manga/<slug>/" title="<title>">
          <div class="limit">
            <img src="https://cdn.arenascan.com/.../cover.webp" ... />
          </div>
        </a>
        <div class="bigor">
          <div class="tt"><a href="...">Title</a></div>
          <ul class="chfiv">...</ul>
        </div>
      </div>
    </div>

The "Popular Today" slider on the homepage uses a bare `class="bs"` (no
styletere/stylefiv) with `.tt` as a plain div (no nested <a>) -- scoping
the card selector to `div.bs.styletere.stylefiv` naturally excludes that
slider without needing to scope by container, since the slider markup is
otherwise identical.

Pagination: confirmed via the saved page 2's own <link rel="canonical">
and its "Previous"/"Next" links -- {base_url}/page/{n}/ for n>1, base_url
itself for page 1.

NOT yet confirmed: chapter-list and chapter-image-urls markup (no manga
detail page or chapter-reader page has been captured for this site yet).
get_chapter_list/get_chapter_image_urls are intentionally left as
NotImplementedError stubs -- do NOT guess this markup; capture a real
manga page and a real chapter-reader page for this site and update this
module the same way madara.py/asurascans.py were built, following this
project's normal never-guess-markup process.
"""
from urllib.parse import urljoin

from common import get_logger

logger = get_logger("mangathemesia")


def _parse_listing_html(html):
    """
    Pure parsing, no network -- kept separate so it's directly testable
    against a saved HTML page. Confirmed selector, see module docstring.

    Returns [{"title": ..., "url": ..., "thumbnail": ...}, ...]
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    results = []
    for card in soup.select("div.bs.styletere.stylefiv"):
        link = card.select_one(".bsx > a[href]")
        title_el = card.select_one(".bigor .tt a") or card.select_one(".bigor .tt")
        img = card.select_one("img")
        if not link or not title_el:
            continue
        url = link.get("href", "").strip()
        title = title_el.get_text(strip=True)
        thumb = (img.get("data-src") or img.get("src")) if img else None
        if url and title:
            results.append({"title": title, "url": url, "thumbnail": (thumb or "").strip() or None})
    return results


def _parse_search_html(html, selector=".listupd div.bs"):
    """Search-results cards: `.listupd div.bs` > `.bsx > a[href]`, title = link title attr / `.tt` text."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    results, seen = [], set()
    for card in soup.select(selector):
        link = card.select_one(".bsx > a[href]") or card.select_one("a[href]")
        if not link:
            continue
        url = (link.get("href") or "").strip()
        tt = card.select_one(".tt")
        title = (tt.get_text(" ", strip=True) if tt else "") or (link.get("title") or "").strip()
        img = card.select_one("img")
        thumb = ((img.get("data-src") or img.get("src")) if img else "") or ""
        if url and title and url not in seen:
            seen.add(url)
            results.append({"title": title, "url": url, "thumbnail": thumb.strip() or None})
    return results


def get_home_listing(base_url, page=1, session=None, timeout=15):
    """
    "Latest Update" home feed for the Explore -> per-source browse page.
    Same best-effort contract as madara.get_home_listing: any failure
    returns [] rather than raising.
    """
    import requests
    from common import HEADERS

    s = session or requests.Session()
    url = urljoin(base_url, f"/page/{page}/") if page > 1 else base_url
    logger.debug("MangaThemesia home-listing request: url=%s", url)
    try:
        r = s.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        if "charset" not in (r.headers.get("content-type") or "").lower():
            r.encoding = "utf-8"          # requests would guess latin-1 and turn curly apostrophes into "?"
        results = _parse_listing_html(r.text)
        if not results:                       # themes whose home cards are plain div.bs (no styletere/stylefiv), e.g. violetmanga
            results = _parse_search_html(r.text)
        if not results:                       # custom home rails (violetmanga: div.bs inside swiper sliders, outside .listupd)
            results = _parse_search_html(r.text, "div.bs")
        logger.info("MangaThemesia home listing for %s page %d: %d found", base_url, page, len(results))
        return results
    except requests.RequestException as e:
        logger.warning("MangaThemesia home-listing fetch failed for %s: %s", base_url, e)
        return []


def search(base_url, query, session=None, timeout=15):
    """
    UNCONFIRMED: no real search-results page has been captured for this
    site yet. This theme family's native WP search (?s=<query>) typically
    reuses the same .listupd/.bs card markup as the archive/home pages
    (confirmed pattern across other MangaThemesia sites in general), so
    this reuses _parse_listing_html on that assumption -- but it has NOT
    been confirmed against a real saved arenascan.com search-results page.
    If this returns wrong/empty results for a query that should have
    matches, save https://arenascan.com/?s=<query> and check this first.
    """
    import requests
    from urllib.parse import quote
    from common import HEADERS

    s = session or requests.Session()
    url = urljoin(base_url, f"/?s={quote(query)}")
    logger.debug("MangaThemesia search request (UNCONFIRMED markup): url=%s", url)
    try:
        r = s.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        if "charset" not in (r.headers.get("content-type") or "").lower():
            r.encoding = "utf-8"          # requests would guess latin-1 and turn curly apostrophes into "?"
        # Confirmed 2026-12-06 on a REAL arenascan.com search page: results are plain `div.bs` cards inside
        # `.listupd` (no styletere/stylefiv classes, title is the bare `.tt` text), so the home-feed parser finds 0.
        return _parse_listing_html(r.text) or _parse_search_html(r.text)
    except requests.RequestException as e:
        logger.warning("MangaThemesia search fetch failed for %r on %s: %s", query, base_url, e)
        return []


def smart_search(base_url, query, session=None, promote_alt_titles=False, max_results=None):
    """Same word/alt-title fan-out wrapper pattern as madara.smart_search."""
    from smart_search import smart_search as _generic_smart_search

    def _search(q, session=None):
        return search(base_url, q, session=session)

    return _generic_smart_search(_search, query, session=session, max_results=max_results,
                                  promote_alt_titles=promote_alt_titles)


def get_chapter_list(manga_url, session=None):
    """
    NOT YET IMPLEMENTED -- no real manga detail page has been captured for
    this site/theme yet. Raises so callers/method_resolve treat this as
    "this method doesn't work for this step" rather than silently
    returning a guessed-wrong empty list.
    """
    raise NotImplementedError(
        "mangathemesia.get_chapter_list: chapter-list markup not yet confirmed "
        "for this site -- capture a real manga page and update this module."
    )


def get_chapter_image_urls(chapter_url, session=None):
    """NOT YET IMPLEMENTED -- see get_chapter_list's docstring."""
    raise NotImplementedError(
        "mangathemesia.get_chapter_image_urls: chapter-reader markup not yet "
        "confirmed for this site -- capture a real chapter page and update "
        "this module."
    )
