"""
Scraper for AsuraScans (asurascans.com).

2026 update: the series and chapter HTML pages now sit behind a Cloudflare
managed challenge (HTTP 403 "Just a moment..."), which is what showed up as
"couldn't reach" when loading chapters. The site's own front end talks to a
JSON API on api.asurascans.com that is NOT behind that challenge, so search,
chapter list and chapter images go through it first:

    GET /api/search?q=<query>                      -> {"data": [series...]}
    GET /api/series/<slug>/chapters                -> {"data": [chapters...]}
    GET /api/series/<slug>/chapters/<chapter-slug> -> {"data": {"chapter": {"pages": [{"url": ...}]}}}

<slug> is the series slug WITHOUT the "-<8 hex>" token the public URLs carry
(public_url "/comics/damn-reincarnation-c3ec229b" -> slug "damn-reincarnation").
Chapter URLs we hand out look like
    https://asurascans.com/comics/<public-slug>/chapter/<chapter-slug>
which is only used to round-trip back into get_chapter_image_urls().

The old HTML scrapers (confirmed from real saved HTML earlier: plain <img
data-page-index="N"> tags) are kept as _html_* fallbacks for when the API is
unreachable.
"""
import re
from urllib.parse import quote, urljoin, urlsplit

import requests

from common import get_soup, get_logger, HEADERS

logger = get_logger("asurascans")

SITE_BASE = "https://asurascans.com"
API_BASE = "https://api.asurascans.com"
_API_HEADERS = {"Accept": "application/json", "Origin": SITE_BASE, "Referer": SITE_BASE + "/"}
_TOKEN_SUFFIX = re.compile(r"-[0-9a-f]{8}$")
_CHAPTER_URL = re.compile(r"/comics/([^/?#]+)/chapter/([^/?#]+)")


class AsuraLocked(Exception):
    """The chapter exists but is early-access / premium locked -- no point falling back to HTML."""


def _api_get(path, params=None, session=None):
    s = session or requests.Session()
    headers = dict(HEADERS)
    headers.update(_API_HEADERS)
    r = s.get(API_BASE + path, params=params, headers=headers, timeout=20)
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        raise RuntimeError(f"AsuraScans API returned non-JSON for {path}")


def _rows(data):
    if isinstance(data, dict):
        data = data.get("data")
    return data if isinstance(data, list) else []


def _public_slug(manga_url):
    """Last path segment after /comics/ (token suffix included), or the bare string."""
    path = urlsplit(manga_url).path if ("://" in manga_url or manga_url.startswith("/")) else manga_url
    m = re.search(r"/comics/([^/?#]+)", path)
    return m.group(1) if m else path.strip("/")


def _series_slugs(url_or_slug):
    """API slug candidates: token stripped first, the full public slug as a fallback."""
    slug = _public_slug(url_or_slug)
    out = []
    for s in (_TOKEN_SUFFIX.sub("", slug), slug):
        if s and s not in out:
            out.append(s)
    return out


def _chapter_title(ch):
    n = ch.get("number")
    try:
        label = "Chapter " + (str(int(n)) if float(n).is_integer() else str(n))
    except (TypeError, ValueError):
        label = "Chapter"
    sub = (ch.get("title") or "").strip()
    return f"{label} - {sub}" if sub else label


def _api_chapter_list(manga_url, session=None):
    public = _public_slug(manga_url)
    last_err = None
    for slug in _series_slugs(manga_url):
        try:
            data = _api_get(f"/api/series/{quote(slug)}/chapters", session=session)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                last_err = e
                continue
            raise
        rows = _rows(data)
        # Long series might be paginated: follow meta.total if it says there is more.
        meta = data.get("meta") if isinstance(data, dict) else None
        total = meta.get("total") if isinstance(meta, dict) else None
        page = 1
        while isinstance(total, int) and len(rows) < total and page < 50:
            page += 1
            try:
                more = _rows(_api_get(f"/api/series/{quote(slug)}/chapters", params={"page": page}, session=session))
            except Exception:
                break
            seen_ids = {r.get("id") for r in rows}
            fresh = [r for r in more if r.get("id") not in seen_ids]
            if not fresh:
                break
            rows.extend(fresh)
        if not rows:
            continue
        rows = [r for r in rows if isinstance(r, dict) and r.get("slug")]
        rows.sort(key=lambda r: (r.get("number") is None, r.get("number") or 0))   # oldest -> newest
        return [{"title": _chapter_title(r),
                 "url": f"{SITE_BASE}/comics/{public}/chapter/{r['slug']}"} for r in rows]
    if last_err:
        raise last_err
    return []


def _api_chapter_images(chapter_url, session=None):
    m = _CHAPTER_URL.search(chapter_url)
    if not m:
        raise ValueError(f"not an AsuraScans chapter url: {chapter_url}")
    public, ch_slug = m.group(1), m.group(2)

    # Saved library entries from the old site used /chapter/<number>; the API slug is "chapter-<number>" (dots become dashes).
    candidates = [ch_slug]
    if re.fullmatch(r"\d+(?:\.\d+)?", ch_slug):
        candidates.append("chapter-" + ch_slug.replace(".", "-"))

    for slug in _series_slugs(public):
        for cs in candidates:
            try:
                data = _api_get(f"/api/series/{quote(slug)}/chapters/{quote(cs)}", session=session)
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 404:
                    continue
                raise
            d = data.get("data") if isinstance(data, dict) else None
            d = d if isinstance(d, dict) else {}
            pages = (d.get("chapter") or {}).get("pages") or []
            urls = [p["url"].strip() for p in pages if isinstance(p, dict) and (p.get("url") or "").strip()]
            if urls:
                return urls
            if d.get("is_locked") or d.get("access_gate"):
                raise AsuraLocked("This chapter is locked (early access / premium) on AsuraScans.")
    return []


def _api_search(query, session=None):
    data = _api_get("/api/search", params={"q": query}, session=session)
    results = []
    for r in _rows(data):
        if not isinstance(r, dict):
            continue
        rel = r.get("public_url") or (f"/comics/{r['slug']}" if r.get("slug") else None)
        title = (r.get("title") or "").strip()
        if not (rel and title):
            continue
        results.append({
            "title": title,
            "url": urljoin(SITE_BASE, rel),
            "thumbnail": r.get("cover") or r.get("cover_url") or None,
        })
    return results


def get_chapter_image_urls(chapter_url, session=None):
    try:
        urls = _api_chapter_images(chapter_url, session=session)
        if urls:
            logger.info("AsuraScans API: %d page(s) for %s", len(urls), chapter_url)
            return urls
        logger.warning("AsuraScans API returned no pages for %s, trying HTML", chapter_url)
    except AsuraLocked:
        raise
    except Exception as e:
        logger.warning("AsuraScans API chapter images failed for %s: %s -- trying HTML", chapter_url, e)
    return _html_get_chapter_image_urls(chapter_url, session=session)


def get_chapter_list(manga_url, session=None):
    """Returns [{"title": "Chapter 5", "url": "https://..."}, ...] oldest -> newest."""
    try:
        chapters = _api_chapter_list(manga_url, session=session)
        if chapters:
            logger.info("AsuraScans API: %d chapter(s) for %s", len(chapters), manga_url)
            return chapters
        logger.warning("AsuraScans API returned no chapters for %s, trying HTML", manga_url)
    except Exception as e:
        logger.warning("AsuraScans API chapter list failed for %s: %s -- trying HTML", manga_url, e)
    return _html_get_chapter_list(manga_url, session=session)


def search(query, session=None):
    """Returns [{"title": ..., "url": ..., "thumbnail": ...}, ...] via the site's own search API (HTML browse page as fallback)."""
    try:
        results = _api_search(query, session=session)
        logger.info("AsuraScans API search(%r) -> %d result(s): %s", query, len(results), [r["title"] for r in results])
        return results
    except Exception as e:
        logger.warning("AsuraScans API search(%r) failed: %s -- trying HTML", query, e)
    return _html_search(query, session=session)


def _html_get_chapter_image_urls(chapter_url, session=None):
    soup = get_soup(chapter_url, session=session)

    imgs = soup.select("img[data-page-index]")
    if not imgs:
        # fallback in case markup changes
        imgs = soup.select("img.w-full.block")

    # sort by data-page-index to guarantee correct order regardless of DOM order
    def page_index(img):
        try:
            return int(img.get("data-page-index", 0))
        except ValueError:
            return 0

    imgs = sorted(imgs, key=page_index)

    urls = []
    for img in imgs:
        url = img.get("src")
        if url and url.strip():
            urls.append(url.strip())

    return urls


def _html_get_chapter_list(manga_url, session=None):
    """
    Returns [{"title": "Chapter 5", "url": "https://..."}, ...] oldest -> newest.
    """
    from urllib.parse import urljoin
    soup = get_soup(manga_url, session=session)

    links = soup.select("a[href*='/chapter/']")
    chapters = []
    seen = set()
    for a in links:
        href = a.get("href", "").strip()
        if not href:
            continue
        full_url = urljoin(manga_url, href)  # make relative URLs absolute

        # title text often has chapter-number + subtitle + date all mashed
        # together with no spacing (e.g. "Chapter14126.Scenario Destroyer
        # (1)Oct 28, 2023") -- just take the first line/span if structured,
        # otherwise fall back to the raw text.
        title_el = a.select_one(".chapternum") or a.select_one("span")
        title = title_el.get_text(strip=True) if title_el else a.get_text(strip=True)

        if full_url not in seen:
            seen.add(full_url)
            chapters.append({"title": title or full_url, "url": full_url})

    # Pages list newest-first, and extra links (a "First Chapter" / "Latest" button) point at real chapters too, so page order cannot be
    # trusted: order by the chapter number in the URL (.../chapter/<n>) whenever every link has one, and use the page order only otherwise.
    import re as _re
    nums = [_re.search(r"/chapter/(\d+(?:\.\d+)?)/?(?:[?#].*)?$", c["url"]) for c in chapters]
    if chapters and all(nums):
        for c, m in zip(chapters, nums):
            c["_n"] = float(m.group(1))
            n = m.group(1)
            if not _re.match(r"(?i)^chapter\s*\d", c["title"] or ""):
                c["title"] = "Chapter " + n                      # "First Chapter", "Latest" ... -> the chapter they lead to
            else:
                c["title"] = _re.sub(r"(?i)^chapter\s*(?=\d)", "Chapter ", c["title"])
        chapters.sort(key=lambda c: c["_n"])
        for c in chapters:
            c.pop("_n", None)
    else:
        chapters.reverse()  # series pages usually list newest-first
    return chapters


def _html_search(query, session=None):
    """
    Confirmed from real search results page HTML.
    https://asurascans.com/browse?search=<query> returns server-rendered
    result cards even without JS:
        <div class="series-card">
          <a href="/comics/<slug>"><img src="cover.webp" alt="Title"></a>
          <div class="p-3"><a href="..."><h3>Title</h3></a></div>
        </div>
    Returns [{"title": ..., "url": ..., "thumbnail": ...}, ...]
    """
    from urllib.parse import quote, urljoin

    search_url = f"https://asurascans.com/browse?search={quote(query)}"
    logger.debug("AsuraScans search request: url=%s query=%r", search_url, query)
    soup = get_soup(search_url, session=session)

    results = []
    for card in soup.select("div.series-card"):
        link = card.select_one("a[href^='/comics/']")
        title_el = card.select_one("h3")
        img = card.select_one("img")
        if not link:
            continue
        results.append({
            "title": title_el.get_text(strip=True) if title_el else link.get_text(strip=True),
            "url": urljoin(search_url, link["href"]),
            "thumbnail": img["src"] if img and img.get("src") else None,
        })
    logger.info("AsuraScans search(%r) -> %d result(s): %s", query, len(results),
                [r["title"] for r in results])
    return results


def _astro_decode_node(node):
    if not (isinstance(node, list) and len(node) == 2 and isinstance(node[0], int)):
        return node
    tag, payload = node
    if tag == 0:
        return (
            {k: _astro_decode_node(v) for k, v in payload.items()}
            if isinstance(payload, dict) else payload
        )
    if tag == 1:
        return (
            [_astro_decode_node(v) for v in payload]
            if isinstance(payload, list) else payload
        )
    return payload


def _decode_astro_props(props):
    return {k: _astro_decode_node(v) for k, v in props.items()}


def get_home_listing(page=1, session=None):
    """
    Explore page's per-source "browse" feed, built from AsuraScans' own
    "Latest Updates" island on /comics (confirmed via real saved HTML).

    AsuraScans is an Astro app: the data isn't in plain markup, it's JSON
    embedded in an <astro-island component-url=".../LatestUpdates...">
    tag's `props` attribute. Astro serializes each prop value as
    [tag, payload]: tag 0 = plain object (recurse into its values), tag 1
    = array (recurse into each item); other tags (RegExp/Date/Map/Set/
    BigInt/URL/typed arrays) don't appear in this data. Confirmed by
    finding this exact decoder (the o/a/m functions) inlined in
    AsuraScans' own hydration bootstrap script in the page HTML.

    That island lists individual chapter updates (several per manga,
    newest first), so this dedupes down to one entry per manga -- its
    most recent chapter -- keeping the newest-first order, same shape as
    every other source's home listing.

    Pagination here is client-side (the page buttons have no href, just
    onclick), so `page` is passed through as a `?page=N` query param on
    a best-effort basis -- confirmed working for page 1 only. If this
    comes back empty for page>1, that query param is the first thing to
    check against a real saved HTML of that page.
    """
    import json
    from urllib.parse import urljoin
    from common import get_soup

    base_url = "https://asurascans.com"
    url = base_url + "/comics" + (f"?page={page}" if page and page > 1 else "")

    try:
        soup = get_soup(url, session=session)
    except Exception as e:
        logger.warning("AsuraScans home-listing fetch failed for %s: %s", url, e)
        return []

    island = None
    for tag in soup.select("astro-island[component-url]"):
        if "LatestUpdates" in tag.get("component-url", ""):
            island = tag
            break
    if island is None or not island.get("props"):
        logger.warning("AsuraScans home-listing: LatestUpdates island not found on %s", url)
        return []

    try:
        props = _decode_astro_props(json.loads(island["props"]))
    except (ValueError, TypeError) as e:
        logger.warning("AsuraScans home-listing: failed to parse props JSON: %s", e)
        return []

    chapters = props.get("chapters") or []
    results = []
    seen_slugs = set()
    for ch in chapters:
        if not isinstance(ch, dict):
            continue
        slug = ch.get("comic_slug")
        title = ch.get("comic_name")
        rel_url = ch.get("comic_public_url")
        if not (slug and title and rel_url) or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        results.append({
            "title": title,
            "url": urljoin(base_url, rel_url),
            "thumbnail": ch.get("comic_cover") or None,
        })

    logger.info("AsuraScans home listing page %d: %d found", page, len(results))
    return results


def smart_search(query, session=None, max_results=None, promote_alt_titles=False):
    """
    Same fan-out/merge/rank strategy as madara.smart_search(), shared via
    smart_search.py: the query as-is, word-by-word fan-out, alt-title
    fan-out (AniList/Jikan/MangaDex/MangaUpdates), dedupe by url, re-rank
    by similarity to the original query. AsuraScans' own search already
    returns real thumbnails per result, so those carry through the merge
    untouched (first-seen wins -- a later thumbnail-less duplicate of the
    same url never overwrites it).
    """
    from smart_search import smart_search as _generic_smart_search
    return _generic_smart_search(search, query, session=session, max_results=max_results,
                                  promote_alt_titles=promote_alt_titles)


if __name__ == "__main__":
    import sys
    from common import download_chapter_images, make_cbz, safe_filename, batch_download

    if len(sys.argv) > 1 and sys.argv[1] == "--batch":
        if len(sys.argv) < 3:
            print("Usage: python asurascans.py --batch <manga_series_url> [start] [end]")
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

    if len(sys.argv) > 1 and sys.argv[1] == "--search":
        if len(sys.argv) < 3:
            print("Usage: python asurascans.py --search <query>")
            sys.exit(1)
        results = search(sys.argv[2])
        if not results:
            print("No results found.")
        for r in results:
            print(f"{r['title']}: {r['url']}  [thumb: {r.get('thumbnail')}]")
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--smart-search":
        if len(sys.argv) < 3:
            print("Usage: python asurascans.py --smart-search <query>")
            sys.exit(1)
        results = smart_search(sys.argv[2])
        if not results:
            print("No results found.")
        for r in results:
            print(f"{r['title']}: {r['url']}  [thumb: {r.get('thumbnail')}]")
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--list":
        if len(sys.argv) < 3:
            print("Usage: python asurascans.py --list <manga_series_url>")
            sys.exit(1)
        for ch in get_chapter_list(sys.argv[2]):
            print(f"{ch['title']}: {ch['url']}")
        sys.exit(0)

    if len(sys.argv) < 2:
        print("Usage: python asurascans.py <chapter_url>")
        print("       python asurascans.py --list <manga_series_url>")
        print("       python asurascans.py --search <query>")
        sys.exit(1)

    chapter_url = sys.argv[1]
    print(f"Scraping {chapter_url} ...")
    urls = get_chapter_image_urls(chapter_url)
    print(f"Found {len(urls)} images")
    if not urls:
        print("No images found -- selector may need adjusting.")
        sys.exit(1)

    out_dir = "temp_chapter"
    cbz_name = safe_filename(chapter_url) + ".cbz"
    download_chapter_images(urls, out_dir, referer=chapter_url)
    make_cbz(out_dir, cbz_name)
