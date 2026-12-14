"""
Dedicated parser for Aqua Manga (aquamanga.io; it was aquareader.org until
December 2026, and aquamanga.com before that).
This site runs a heavily customized "madara-child" theme -- almost none of
its markup matches vanilla Madara (class names are all "aqua-*", not the
standard Madara "page-item-detail"/"c-tabs-item__content" classes), so
madara.py's generic selectors never match here at all. That's very likely
why this source wasn't loading anything in the app.

Confirmed against REAL saved HTML from the aquareader.org homepage, and
re-checked on 2026-12-06 against the live aquamanga.io homepage (pages 1 and
2: 20 cards each, all with thumbnails, same markup).

"Latest updates" grid-view card markup (confirmed):
    <div class="aqua-manga-grid aqua-latest-view is-active" data-view="grid">
      <article class="aqua-manga-card">
        <a href="https://aquamanga.io/manga/<slug>/"
           class="aqua-manga-card__cover-link aqua-cover-wrap">
          <img src="https://aquamanga.io/wp-content/uploads/.../cover.jpg" ... />
        </a>
        <div class="aqua-manga-card__body">
          <h3 class="aqua-manga-card__title"><a href="...">Title</a></h3>
          ...
        </div>
      </article>
      ...
    </div>

The same page also repeats every card in "detailed" and "list" view
variants (data-view="detailed"/"list") purely for CSS layout toggling in
the browser -- scoping the selector to the grid-view container only
avoids parsing (and returning) each manga three times.

Pagination: confirmed via the page's own "Latest updates" pager --
{base_url}/?lu_page=<n> for n>1, base_url itself for page 1.

Search (checked 2026-12-06 on aquamanga.io): the async request behind the
search modal is the standard Madara one -- POST /wp-admin/admin-ajax.php with
action=wp-manga-search-manga and title=<query> -- and it answers
{"success": true, "data": [{"title", "url", "type"}, ...]}. method_resolve's
"madara" method therefore already searches this site without help from this
module; search() below is left as a stub.

NOT yet confirmed: search-results markup (the site's search is a modal
that's filled in by an async JSON request, not a plain HTML results page,
so this can't be scraped the same simple way) and chapter-list/
chapter-image-urls markup (no manga detail page or chapter-reader page has
been captured yet). Those three are intentionally left unimplemented --
do NOT guess this markup; capture the real pages and follow this project's
normal never-guess-markup process before adding them.
"""
from urllib.parse import urljoin

from common import get_logger

logger = get_logger("aquamanga")


def _parse_home_html(html):
    """
    Pure parsing, no network -- kept separate so it's directly testable
    against a saved HTML page. Confirmed selector, see module docstring.

    Returns [{"title": ..., "url": ..., "thumbnail": ...}, ...]
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    results = []
    grid = soup.select_one('div.aqua-manga-grid[data-view="grid"]') \
        or soup.select_one("div.aqua-manga-grid")
    if not grid:
        return results
    for card in grid.select("article.aqua-manga-card"):
        link = card.select_one("a.aqua-manga-card__cover-link[href]")
        title_el = card.select_one(".aqua-manga-card__title a")
        img = card.select_one("img")
        if not link or not title_el:
            continue
        url = link.get("href", "").strip()
        title = title_el.get_text(strip=True)
        thumb = (img.get("data-src") or img.get("src")) if img else None
        if url and title:
            results.append({"title": title, "url": url, "thumbnail": (thumb or "").strip() or None})
    return results


def get_home_listing(base_url, page=1, session=None, timeout=15):
    """
    "Latest updates" home feed for the Explore -> per-source browse page.
    Same best-effort contract as madara.get_home_listing: any failure
    returns [] rather than raising.
    """
    import requests
    from common import HEADERS

    s = session or requests.Session()
    url = urljoin(base_url, f"/?lu_page={page}") if page > 1 else base_url
    logger.debug("AquaManga home-listing request: url=%s", url)
    try:
        r = s.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        results = _parse_home_html(r.text)
        logger.info("AquaManga home listing page %d: %d found", page, len(results))
        return results
    except requests.RequestException as e:
        logger.warning("AquaManga home-listing fetch failed: %s", e)
        return []


def search(base_url, query, session=None):
    """
    NOT YET IMPLEMENTED -- Aqua Manga's search box is a modal filled by an
    async request (its trending-list markup is server-rendered, but typed
    queries hit some JSON endpoint that hasn't been captured from
    DevTools' Network tab yet), not a plain ?s= results page. Raises so
    method_resolve doesn't silently return a guessed-wrong empty list.
    """
    raise NotImplementedError(
        "aquamanga.search: this site's search is filled via an async "
        "request, not a plain HTML page -- capture the real request from "
        "DevTools' Network tab (Search box -> Network -> filter XHR) and "
        "wire it up here."
    )


def get_chapter_list(manga_url, session=None):
    """NOT YET IMPLEMENTED -- see module docstring."""
    raise NotImplementedError(
        "aquamanga.get_chapter_list: chapter-list markup not yet confirmed "
        "-- capture a real manga page and update this module."
    )


def get_chapter_image_urls(chapter_url, session=None):
    """NOT YET IMPLEMENTED -- see module docstring."""
    raise NotImplementedError(
        "aquamanga.get_chapter_image_urls: chapter-reader markup not yet "
        "confirmed -- capture a real chapter page and update this module."
    )
