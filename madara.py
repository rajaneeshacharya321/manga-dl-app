"""
Scraper for Madara-theme WordPress manga sites.
Covers: ManhwaTop, MangaTop, and likely many other Madara-based sites
(hentai20 may also be Madara-based -- test and see).

Pattern: <img class="wp-manga-chapter-img" src="..." data-src="REAL_URL">
Rule: always prefer data-src (works whether lazyload has already fired or not).
"""
import re

from bs4 import BeautifulSoup

from common import get_soup, get_logger, HEADERS

logger = get_logger("madara")


def get_chapter_image_urls(chapter_url, session=None):
    soup = get_soup(chapter_url, session=session)

    # Madara theme wraps each page in <div class="page-break"><img ...></div>
    imgs = soup.select(".reading-content img.wp-manga-chapter-img")
    if not imgs:
        # fallback: any img inside .reading-content, in case the class changes
        imgs = soup.select(".reading-content img")

    urls = []
    for img in imgs:
        # ALWAYS prefer data-src -- src may still be the loading placeholder
        url = img.get("data-src") or img.get("src")
        if url:
            urls.append(url.strip())

    # Confirmed MangaTop bug: the reading-content block also includes 2
    # non-page images -- a branding banner and a "to be continued" graphic --
    # both served from the site's own theme-asset path
    # (manhuatop.org/wp-content/themes/...) rather than the real chapter CDN
    # (e.g. u1.manhuatop.org/manga_.../...). Confirmed via real saved HTML.
    # Filtering by that host is reliable and doesn't depend on guessing at
    # alt text/filenames, which could vary.
    urls = [u for u in urls if "/wp-content/themes/" not in u]

    return urls


def _parse_chapter_list_raw(soup, manga_url):
    """
    Pure parsing, no network, NO reordering -- returns chapters exactly as
    Madara lists them: newest-first. Shared by the direct-page path, the
    single-shot AJAX path, and the paginated-AJAX path below, since all
    three return the same li.wp-manga-chapter markup shape. Callers that
    want oldest-first (the public get_chapter_list contract) reverse the
    final combined list themselves -- reversing here would be wrong for
    the paginated case, where page 1 is the newest chapters and page N is
    the oldest, so the overall reverse has to happen after every page is
    concatenated in page-order, not per-page.
    """
    from urllib.parse import urljoin

    chapter_links = soup.select("li.wp-manga-chapter a")
    if not chapter_links:
        chapter_links = soup.select(".version-chap li a")

    chapters = []
    for a in chapter_links:
        href = a.get("href", "").strip()
        title = a.get_text(strip=True)
        if href:
            chapters.append({"title": title, "url": urljoin(manga_url, href)})

    return chapters


def _parse_chapter_links_generic(soup, manga_url):
    """
    Fallback for sites that were set up as Madara (their search works) but whose manga page does not use the li.wp-manga-chapter markup,
    e.g. chapters at the site root (/series-name-chapter-88/) or under /series/<slug>/chapter-N. Takes every link on the page that has the
    series slug in its path and a chapter number, drops duplicates, and returns newest-first (highest number first) like Madara does.
    """
    import re
    from urllib.parse import urljoin, urlparse

    path = urlparse(manga_url).path.rstrip("/")
    slug = path.rsplit("/", 1)[-1].lower()
    host = urlparse(manga_url).netloc.lower()
    if not slug:
        return []
    num_re = re.compile(r"chapter[-_/ ]*(\d+(?:[-._]\d+)?)", re.I)
    found = {}
    for a in soup.select("a[href]"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        full = urljoin(manga_url, href).split("#")[0]
        u = urlparse(full)
        if u.netloc.lower() != host or slug not in u.path.lower() or u.path.rstrip("/") == path:
            continue
        m = num_re.search(u.path)
        if not m:
            continue
        try:
            num = float(m.group(1).replace("-", ".").replace("_", "."))
        except ValueError:
            continue
        if full not in found:
            title = a.get_text(" ", strip=True)
            if not title or len(title) > 80 or not re.search(r"\d", title):
                title = "Chapter " + m.group(1).replace("-", ".")
            found[full] = (num, title)
    ordered = sorted(found.items(), key=lambda kv: kv[1][0], reverse=True)
    return [{"title": t, "url": url} for url, (n, t) in ordered]


def _parse_chapter_list_html(soup, manga_url):
    """
    Same as _parse_chapter_list_raw, but flips to oldest-first -- correct
    for a single already-complete page/response (the direct-page-HTML path
    and the old single-shot AJAX path), where there's only one "page" to
    reverse.
    """
    chapters = _parse_chapter_list_raw(soup, manga_url)
    chapters.reverse()  # Madara lists newest-first; flip to oldest-first
    return chapters


def _extract_max_page(soup):
    """
    Reads the chapter-list pagination widget (confirmed real markup, e.g.:
        <div class="pagination">
          <span class="page page-1"><a href="/?t=1" data-page="1">1</a></span>
          <span class="page current page-2">2</span>
          ...
          <span class="page page-27"><a href="/?t=27" data-page="27">27</a></span>
          <span class="page page-3"><a href="/?t=3" data-page="3"> >> </a></span>
        </div>
    ) and returns the highest data-page value found. The final ">>" (next)
    link deliberately reuses an earlier page number as its data-page, so
    taking the max across every [data-page] is safe -- it just won't be
    the largest. Returns 1 if there's no pagination widget at all (single
    page of chapters, nothing more to fetch).
    """
    max_page = 1
    for el in soup.select(".pagination [data-page]"):
        try:
            max_page = max(max_page, int(el["data-page"]))
        except (KeyError, ValueError, TypeError):
            continue
    return max_page


def _generic_oldest_first(soup, manga_url):
    """Last resort once the page HTML and the chapters AJAX both gave nothing: see _parse_chapter_links_generic."""
    found = _parse_chapter_links_generic(soup, manga_url)
    found.reverse()
    if found:
        logger.info("get_chapter_list: no Madara chapter markup for %s; used generic chapter links -> %d", manga_url, len(found))
    return found


def get_chapter_list(manga_url, session=None):
    """
    Returns a list of dicts: [{"title": "Chapter 5", "url": "https://..."}, ...]
    ordered oldest -> newest.

    Two paths, tried in order:

    1. Direct parse of the manga page's own HTML (works for smaller Madara
       sites that inline the chapter list):
        <ul class="main version-chap ...">
          <li class="wp-manga-chapter ...">
            <a href="https://site.com/manga/slug/chapter-5/">Chapter 5</a>
          </li>
          ...
        </ul>

    2. AJAX fallback for larger Madara sites -- endpoint CONFIRMED via real
       browser DevTools (Network tab) against a live ManhwaTop page: this
       is NOT the generic wp-admin/admin-ajax.php endpoint (that guess was
       wrong, returned HTTP 400 -- the two real admin-ajax.php calls a
       Madara manga page makes are for view-counting and the
       login-history widget, unrelated to chapters). The real endpoint is
       specific to this theme's chapter widget:
           POST {manga_url}ajax/chapters/?t={page}   (form data: t={page})
       CONFIRMED PAGINATED via real DevTools capture against a live
       MangaTop page (script.js's wp_manga_load_chapters call): clicking
       page "2" in the chapter-list pager fires a real second POST to
       .../ajax/chapters/?t=2 with form body t=2, returning only that
       page's chapters as an HTML fragment (same li.wp-manga-chapter
       markup as path 1). The response also carries its own pagination
       widget (<div class="pagination">...<span data-page="27">...) that
       tells us how many pages exist in total -- see _extract_max_page.
       Earlier code assumed one POST returned every chapter (that held
       for the specific ManhwaTop manga tested at the time, which
       happened to have few enough chapters to fit on page 1 with no
       pagination widget present at all), but that was never actually
       confirmed against a multi-page case -- MangaTop's real 27-page
       response is the case that disproves it as a general rule. So this
       always walks pages 1..max_page and concatenates, which is also
       correct (a no-op single extra check) for the single-page case.
    """
    from urllib.parse import urljoin
    import requests
    from bs4 import BeautifulSoup

    soup = get_soup(manga_url, session=session)
    chapters = _parse_chapter_list_html(soup, manga_url)
    if chapters:
        return chapters

    s = session or requests.Session()
    # Confirmed exact path via DevTools: {manga_url}ajax/chapters/ -- build
    # off manga_url (not base_url) since it's relative to the specific
    # manga's own URL, not the site root.
    base = manga_url if manga_url.endswith("/") else manga_url + "/"
    ajax_url = urljoin(base, "ajax/chapters/")

    def _fetch_page(page_num):
        """POST one page of the chapters widget. Returns parsed soup, or
        None on a request failure/HTTP error (logged either way)."""
        try:
            resp = s.post(
                ajax_url,
                params={"t": page_num},
                data={"t": page_num},
                headers=HEADERS,
                timeout=20,
            )
            if resp.status_code >= 400:
                logger.warning(
                    "get_chapter_list: chapters AJAX page %d returned HTTP "
                    "%s for url=%s; response body (truncated): %r",
                    page_num, resp.status_code, ajax_url, resp.text[:1000]
                )
                return None
        except requests.RequestException as e:
            logger.warning(
                "get_chapter_list: chapters AJAX page %d request failed "
                "url=%s: %s", page_num, ajax_url, e
            )
            return None
        return BeautifulSoup(resp.content, "html.parser")

    logger.info(
        "get_chapter_list: page HTML had no chapters, trying confirmed "
        "chapters-widget AJAX endpoint url=%s (page 1)", ajax_url
    )
    page1_soup = _fetch_page(1)
    if page1_soup is None:
        return _generic_oldest_first(soup, manga_url)

    all_chapters_newest_first = _parse_chapter_list_raw(page1_soup, manga_url)
    if not all_chapters_newest_first:
        return _generic_oldest_first(soup, manga_url)
    max_page = _extract_max_page(page1_soup)
    logger.info(
        "get_chapter_list: chapters AJAX page 1 for url=%s -> %d "
        "chapter(s); pagination widget reports %d total page(s)",
        manga_url, len(all_chapters_newest_first), max_page
    )

    seen_urls = {c["url"] for c in all_chapters_newest_first}
    for page_num in range(2, max_page + 1):
        page_soup = _fetch_page(page_num)
        if page_soup is None:
            logger.warning(
                "get_chapter_list: stopping early at page %d/%d (request "
                "failed) for url=%s -- returning what was fetched so far",
                page_num, max_page, manga_url
            )
            break
        page_chapters = _parse_chapter_list_raw(page_soup, manga_url)
        new_count = 0
        for c in page_chapters:
            if c["url"] not in seen_urls:
                seen_urls.add(c["url"])
                all_chapters_newest_first.append(c)
                new_count += 1
        logger.info(
            "get_chapter_list: chapters AJAX page %d/%d for url=%s -> %d "
            "chapter(s) (%d new)",
            page_num, max_page, manga_url, len(page_chapters), new_count
        )

    all_chapters_newest_first.reverse()  # -> oldest-first, per the public contract
    logger.info(
        "get_chapter_list: chapters AJAX endpoint for url=%s -> %d total "
        "chapter(s) across %d page(s)",
        manga_url, len(all_chapters_newest_first), max_page
    )
    return all_chapters_newest_first


def search(base_url, query, session=None, raw=False):
    """
    Search a Madara site for manga by title.
    Uses the exact AJAX endpoint Madara's own search box calls:
        POST {base_url}/wp-admin/admin-ajax.php
        data: {"action": "wp-manga-search-manga", "title": query}
    Confirmed directly from real site JS (manhwatop.com source).

    NOTE: the site's own JS only reads title/url/type from each result,
    but the raw JSON response might contain more fields (e.g. a thumbnail
    URL) that just aren't used by that JS. Call with raw=True to inspect
    the actual full response before assuming a field doesn't exist.

    Returns [{"title": ..., "url": ...}, ...]
    """
    import requests
    from common import HEADERS
    from urllib.parse import urljoin

    s = session or requests.Session()
    if not raw:
        # Plain domain ONLY: the site's own /?s= search page. admin-ajax.php is never used for normal searches
        # (it broke Cloudflare "Solve" links and gave nothing useful). Be patient: wait for the page to load,
        # and retry with growing pauses before giving up.
        import time
        plain = []
        for attempt, pause in enumerate((0, 6, 12, 20)):
            if pause:
                logger.info("Madara plain search(%r) on %s: empty, waiting %ds before retry %d", query, base_url, pause, attempt)
                time.sleep(pause)
            try:
                plain = _html_search(base_url, query, s)
            except Exception as e:
                if type(e).__name__ in ("CloudFlareProtected", "CloudFlareBlocked"):
                    raise
                logger.warning("Madara plain search attempt %d failed for %s: %s", attempt + 1, base_url, e)
                plain = []
            if plain:
                break
        logger.info("Madara plain search(%r) -> %d result(s)", query, len(plain))
        return plain
    # raw=True is only the developer inspection path (python madara.py --search-raw ...); it still calls the AJAX endpoint.
    ajax_url = urljoin(base_url, "/wp-admin/admin-ajax.php")
    logger.debug("Madara AJAX search request: url=%s query=%r", ajax_url, query)
    data = None
    ajax_error = None
    try:
        resp = s.post(
            ajax_url,
            data={"action": "wp-manga-search-manga", "title": query},
            headers=HEADERS,
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:             # HTTP 429 ("ip_temporarily_banned"), a full HTML page instead of JSON, a Cloudflare check ...
        ajax_error = e
        if type(e).__name__ in ("CloudFlareProtected", "CloudFlareBlocked"):
            raise
    logger.debug("Madara AJAX search raw response for %r: %s", query, data)

    if raw:
        if data is None and ajax_error is not None:
            raise ajax_error
        return data  # return untouched for inspection

    results = []
    items = data.get("data", []) if isinstance(data, dict) else []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        # most sites: title/url; some themes (toonily): label/value/url + thumbnail
        title = str(item.get("title") or item.get("label") or item.get("value") or "").strip()
        url = str(item.get("url") or "").strip()
        if title and url:  # skip Madara's "no results" placeholder entries
            entry = {"title": title, "url": urljoin(base_url, url)}   # some sites answer with /manga/slug (no host)
            if item.get("thumbnail"):
                entry["thumbnail"] = urljoin(base_url, str(item["thumbnail"]))
            results.append(entry)
    if not results and ajax_error is not None:
        raise ajax_error
    logger.info("Madara search(%r) -> %d result(s): %s", query, len(results),
                [r["title"] for r in results])
    return results


_SERIES_PATH = re.compile(r"^/(?:manga|webtoon|serie|series|read|manhwa|manhua|comic|comics|title)/[^/]+/?$", re.I)


def _html_search(base_url, query, session):
    """Fallback for sites whose AJAX search is banned / returns HTML: the plain WordPress search page (/?s=<q>&post_type=wp-manga).
    Result cards are parsed like the home listing; anything else falls back to links that look like a series page."""
    import requests
    from urllib.parse import urljoin, urlsplit
    from common import HEADERS
    import time
    r = None
    for attempt in range(3):                       # be patient: slow pages / Cloudflare delays often clear within seconds
        try:
            r = session.get(urljoin(base_url, "/"), params={"s": query, "post_type": "wp-manga"}, headers=HEADERS, timeout=60)
            r.raise_for_status()
            break
        except requests.RequestException as e:
            if type(e).__name__ in ("CloudFlareProtected", "CloudFlareBlocked"):
                raise
            logger.warning("Madara HTML search attempt %d failed for %s: %s", attempt + 1, base_url, e)
            r = None
            time.sleep(6)
    if r is None:
        return []
    try:
        found = _parse_home_listing_html(r.text) or []
    except Exception:
        found = []
    if found:
        return [dict(x) for x in found if x.get("title") and x.get("url")]
    soup = BeautifulSoup(r.text, "html.parser")
    out, seen = [], set()
    # Standard Madara search-result cards (confirmed on real ksgroupscans.com + kissmanga.in pages, 2026-12-07):
    # div.c-tabs-item__content > .post-title a (title+url) and .tab-thumb img (data-src, or src unless it is the dflazy placeholder).
    for card in soup.select("div.c-tabs-item__content"):
        a = card.select_one(".post-title a[href]") or card.select_one("h3 a[href], h4 a[href]")
        if not a:
            continue
        full = urljoin(r.url, a["href"].strip())
        title = a.get_text(" ", strip=True) or (a.get("title") or "").strip()
        if not title or full in seen:
            continue
        seen.add(full)
        entry = {"title": title, "url": full}
        img = card.select_one(".tab-thumb img") or card.select_one("img")
        if img:
            th = img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
            if th and "dflazy" not in th:
                entry["thumbnail"] = urljoin(r.url, th.strip())
        out.append(entry)
    if out:
        return out
    # Themed Madara variants (hentai4free: div.page-item-detail.h4f-manga-card inside .c-tabs-item / .search-wrap) keep the cards
    # of the result grid under a different class. Only look inside the search-results container so a homepage is not mistaken for results.
    for card in soup.select(".c-tabs-item .page-item-detail, .search-wrap .page-item-detail"):
        a = card.select_one(".post-title a[href]") or card.select_one("h3 a[href], h4 a[href]") or card.select_one(".item-thumb a[href]")
        if not a:
            continue
        full = urljoin(r.url, a["href"].strip())
        img = card.select_one("img")
        title = a.get_text(" ", strip=True) or (a.get("title") or "").strip() or ((img.get("alt") or "").strip() if img else "")
        if not title or full in seen:
            continue
        seen.add(full)
        entry = {"title": title, "url": full}
        if img:
            th = img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
            if th and "dflazy" not in th and not th.startswith("data:"):
                entry["thumbnail"] = urljoin(r.url, th.strip())
        out.append(entry)
    if out:
        return out
    for a in soup.find_all("a", href=True):
        full = urljoin(r.url, a["href"])
        if not _SERIES_PATH.match(urlsplit(full).path) or full in seen:
            continue
        img = a.find("img")
        title = a.get_text(" ", strip=True) or ((img.get("alt") or "").strip() if img else "")
        words = [w for w in re.split(r"\W+", query.lower()) if len(w) > 1]
        if not title or (words and not any(w in title.lower() for w in words)):
            continue                                  # a homepage served for ?s= (or a "hot"/"latest" strip) is not a result list
        seen.add(full)
        entry = {"title": title, "url": full}
        if img and (img.get("data-src") or img.get("src")):
            entry["thumbnail"] = img.get("data-src") or img.get("src")
        out.append(entry)
    return out


def smart_search(base_url, query, session=None, max_results=None, promote_alt_titles=False):
    """
    Wraps search() to work around Madara's own (sometimes poor) relevance
    ranking -- e.g. querying a manga's English title can fail to surface it
    at all, while other loosely-related titles outrank it, even when the
    English title literally contains the query words.

    The actual fan-out/merge/rank strategy (query as-is, word-by-word
    fan-out, alt-title fan-out, dedupe-by-url, re-rank by similarity) is
    generic and shared with every other site module now -- see
    smart_search.py. This is just a thin adapter closing over base_url,
    since Madara's plain search() needs it as an extra argument that other
    sites' search(query, session=None) don't have.

    max_results: caps the returned list if set. Defaults to None (uncapped) --
    the old hardcoded 15-result cap lived here, but that's a UI/presentation
    concern now (the frontend windows/lazily-reveals results itself), not
    something the scraper layer should silently discard.

    Returns the same shape as search(): [{"title": ..., "url": ...}, ...]
    """
    from smart_search import smart_search as _generic_smart_search

    def _search(q, session=None):
        return search(base_url, q, session=session)

    return _generic_smart_search(_search, query, session=session, max_results=max_results,
                                  promote_alt_titles=promote_alt_titles)


def _parse_search_page_thumbnails(html):
    """
    Pure parsing, no network -- kept separate so it's directly testable
    against a saved HTML page.

    Selector (div.c-tabs-item__content, <a href>, <img data-src|src>) was
    originally confirmed from a real saved mangatop.org search page. BUT:
    as of a live re-check (2026-07-29), fetching
    https://manhwatop.com/?s=<query>&post_type=wp-manga -- and, worse,
    https://mangatop.org/?s=<query>&post_type=wp-manga too -- returns the
    plain HOMEPAGE, not a search-results grid, for both sites. That's not
    a selector mismatch (no selector fixes a page that doesn't contain the
    search results at all); either both sites have since dropped/redirected
    their native WP search, or something in front of them (cache, bot
    protection) is serving the homepage for these URLs now instead of real
    results. This function/its caller already treats zero thumbnails found
    as a normal, silent no-op (see get_search_page_thumbnails), so nothing
    breaks -- it's just currently dead weight for both sites, not a live
    thumbnail source. Left in place (rather than deleted) in case the
    search page starts working again; see get_search_page_thumbnails for
    the has-it-come-back-to-life diagnostic log.

    Returns {manga_url: thumbnail_url}.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    thumbs = {}
    for card in soup.select("div.c-tabs-item__content"):
        link = card.select_one("a[href]")
        if not link:
            continue
        img = card.select_one("img")
        thumb = (img.get("data-src") or img.get("src")) if img else None
        url = link.get("href", "").strip()
        if url and thumb:
            thumbs[url] = thumb.strip()
    return thumbs


def get_search_page_thumbnails(base_url, query, session=None, timeout=15):
    """
    Scrape the WordPress-native search page (?s=<query>&post_type=wp-manga)
    for real cover-thumbnail URLs, keyed by manga URL.

    This is a SUPPLEMENTARY thumbnail source, not a replacement for
    smart_search()'s AJAX-based alt-title fan-out -- this page's own
    relevance/ranking for "wrong title variant" queries is unverified, so we
    only use it to backfill thumbnails onto results smart_search() already
    found, matched by URL. A smart_search() result found only via an alt
    title (and not also present on this page) simply gets no thumbnail --
    that's fine, callers already treat thumbnail as optional.

    Best-effort like every other lookup in this project: any failure here
    returns {} rather than raising, so a thumbnail-fetch problem never
    breaks search itself.
    """
    import requests
    from urllib.parse import urljoin, quote
    from common import HEADERS

    s = session or requests.Session()
    search_url = urljoin(base_url, f"/?s={quote(query)}&post_type=wp-manga")
    logger.debug("Madara search-page thumbnail request: url=%s", search_url)
    try:
        r = s.get(search_url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        thumbs = _parse_search_page_thumbnails(r.text)
        if not thumbs:
            # Zero matches is the expected/silent case in normal operation
            # (see _parse_search_page_thumbnails' docstring -- this page
            # currently just serves the homepage for both known Madara
            # sites), but log the page title at DEBUG so a look at
            # logs/manga_dl.log can tell "search page is dead again" (title
            # looks like a homepage title) apart from "site markup actually
            # changed" (title looks search-related but selector missed it)
            # without needing to re-fetch the URL by hand to check.
            from bs4 import BeautifulSoup
            title_tag = BeautifulSoup(r.text, "html.parser").title
            title = title_tag.string.strip() if title_tag and title_tag.string else None
            logger.debug("Madara search-page thumbnails for %r: 0 found "
                         "(response page_title=%r)", query, title)
        else:
            logger.info("Madara search-page thumbnails for %r: %d found", query, len(thumbs))
        return thumbs
    except requests.RequestException as e:
        logger.warning("Madara search-page thumbnail lookup failed for %r: %s", query, e)
        return {}


def _parse_home_listing_html(html):
    """
    Pure parsing, no network -- kept separate so it's directly testable
    against a saved HTML page (same reason _parse_search_page_thumbnails is
    split out above).

    Checked against real saved pages of mangatop.org and manhwatop.com (Manga
    Scout recordings of /manga/?m_orderby=latest). Two things the first guess
    got wrong:
      * Every card is a div.page-item-detail, but only SOME carry the extra
        type class: on manhwatop 3 of 12 have ".manga", the rest have none, so
        "div.page-item-detail.manga" lost most of the list.
      * The cover link (.item-thumb a) can lead to the LATEST CHAPTER
        (mangatop: .../series/<slug>/chapter-65/), while the title link
        (.post-title a / .h3 a / h3 a) is the series page. The title link is
        used for the url, the cover link only when a card has no title link.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    results = []
    for card in soup.select("div.page-item-detail"):
        title_link = card.select_one(".post-title a[href], .h3 a[href], h3 a[href]")
        link = title_link or card.select_one(".item-thumb a[href], a[href]")
        img = card.select_one("img")
        if not link:
            continue
        url = link.get("href", "").strip()
        title = (title_link.get_text(strip=True) if title_link else link.get("title", "")).strip()
        thumb = (img.get("data-src") or img.get("src")) if img else None
        if url and title:
            results.append({"title": title, "url": url, "thumbnail": (thumb or "").strip() or None})
    return results


def get_home_listing(base_url, page=1, session=None, timeout=15):
    """
    Best-effort "latest updates" home feed for a Madara site, for the
    Explore -> per-source browse page. Same best-effort contract as
    get_search_page_thumbnails(): any failure returns [] rather than
    raising, so a broken home feed never takes down the rest of Explore.

    NOTE: see _parse_home_listing_html's docstring -- the selectors were
    checked against real saved pages of mangatop.org and manhwatop.com.
    """
    import requests
    from urllib.parse import urljoin
    from common import HEADERS

    s = session or requests.Session()
    url = urljoin(base_url, f"/manga/?m_orderby=latest&paged={page}")
    logger.debug("Madara home-listing request: url=%s", url)
    try:
        r = s.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        results = _parse_home_listing_html(r.text)
        logger.info("Madara home listing for %s page %d: %d found", base_url, page, len(results))
        return results
    except requests.RequestException as e:
        logger.warning("Madara home-listing fetch failed for %s: %s", base_url, e)
        return []


if __name__ == "__main__":
    import sys
    from common import download_chapter_images, make_cbz, safe_filename, batch_download

    if len(sys.argv) > 1 and sys.argv[1] == "--batch":
        if len(sys.argv) < 3:
            print("Usage: python madara.py --batch <manga_series_url> [start] [end]")
            print("       start/end: chapter number (int) or chapter title text.")
            print("       Omit both for all chapters.")
            sys.exit(1)
        manga_url = sys.argv[2]
        raw_start = sys.argv[3] if len(sys.argv) > 3 else None
        raw_end = sys.argv[4] if len(sys.argv) > 4 else None
        start = int(raw_start) if raw_start and raw_start.isdigit() else raw_start
        end = int(raw_end) if raw_end and raw_end.isdigit() else raw_end

        chapters = get_chapter_list(manga_url)
        if not chapters:
            print("No chapters found.")
            sys.exit(1)
        slug = safe_filename(manga_url)
        batch_download(chapters, slug, get_chapter_image_urls, start=start, end=end)
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--search-raw":
        if len(sys.argv) < 4:
            print("Usage: python madara.py --search-raw <site_base_url> <query>")
            sys.exit(1)
        import json
        raw = search(sys.argv[2], sys.argv[3], raw=True)
        print(json.dumps(raw, indent=2)[:3000])  # first result's full fields
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--search":
        if len(sys.argv) < 4:
            print("Usage: python madara.py --search <site_base_url> <query>")
            sys.exit(1)
        results = smart_search(sys.argv[2], sys.argv[3])
        if not results:
            print("No results found.")
        for r in results:
            print(f"{r['title']}: {r['url']}")
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--search-exact":
        if len(sys.argv) < 4:
            print("Usage: python madara.py --search-exact <site_base_url> <query>")
            sys.exit(1)
        results = search(sys.argv[2], sys.argv[3])
        if not results:
            print("No results found.")
        for r in results:
            print(f"{r['title']}: {r['url']}")
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--list":
        if len(sys.argv) < 3:
            print("Usage: python madara.py --list <manga_series_url>")
            sys.exit(1)
        for ch in get_chapter_list(sys.argv[2]):
            print(f"{ch['title']}: {ch['url']}")
        sys.exit(0)

    if len(sys.argv) < 2:
        print("Usage: python madara.py <chapter_url>")
        print("       python madara.py --list <manga_series_url>")
        print("       python madara.py --search <site_base_url> <query>")
        sys.exit(1)

    chapter_url = sys.argv[1]
    print(f"Scraping {chapter_url} ...")
    urls = get_chapter_image_urls(chapter_url)
    print(f"Found {len(urls)} images")
    if not urls:
        print("No images found -- selector may need adjusting for this site.")
        sys.exit(1)

    out_dir = "temp_chapter"
    cbz_name = safe_filename(chapter_url) + ".cbz"
    download_chapter_images(urls, out_dir, referer=chapter_url)
    make_cbz(out_dir, cbz_name)
