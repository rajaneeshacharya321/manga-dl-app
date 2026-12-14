"""
Scraper for hentai20.io (and likely other sites using the same "ts_reader"
theme -- this is a common WordPress manga reader theme, not Madara).

Confirmed from real saved HTML: the page embeds a JS call like:

    ts_reader.run({"post_id":378678, ... ,
        "sources":[{"source":"Server 1","images":["https://img.hentai1.io/.../001.jpg", ...]}]
    });

This JSON blob is far more reliable than scraping <img> tags (no lazy-load
issues, guaranteed order, and it's the exact same data the site's own JS
reader uses). We extract and parse it directly with a regex + json.loads.
"""
import json
import re
from common import get_soup, get_logger

logger = get_logger("hentai20")


def get_chapter_image_urls(chapter_url, session=None):
    from common import HEADERS
    import requests

    s = session or requests.Session()
    r = s.get(chapter_url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    html = r.text

    match = re.search(r"ts_reader\.run\((\{.*?\})\);", html, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(1))
            sources = data.get("sources", [])
            if sources:
                # first source/server is usually the primary one
                return sources[0].get("images", [])
        except json.JSONDecodeError:
            pass  # fall through to HTML fallback below

    # Fallback: scrape <img class="ts-main-image"> tags directly
    soup = get_soup(chapter_url, session=s)
    imgs = soup.select("img.ts-main-image")
    urls = []
    for img in imgs:
        url = img.get("src") or img.get("data-src")
        if url and url.strip():
            urls.append(url.strip())
    return urls


def get_chapter_list(manga_url, session=None):
    """
    Returns [{"title": "Chapter 5", "url": "https://..."}, ...] oldest -> newest.

    GUESS -- untested against real HTML. This WP theme family (often called
    "MangaStream"/"WP Manga Stream", which is what ts_reader belongs to)
    typically lists chapters as:
        <ul class="eplister"><li><a href="...">
            <span class="chapternum">Chapter 5</span></a></li></ul>
    If this returns nothing, save the manga's main page HTML and send it over.
    """
    soup = get_soup(manga_url, session=session)
    from urllib.parse import urljoin

    chapter_links = soup.select(".eplister li a") or soup.select("ul.clstyle li a")
    if not chapter_links:
        # fallback: any link whose href contains "chapter"
        chapter_links = [a for a in soup.select("a[href]") if "chapter" in a["href"].lower()]

    chapters = []
    seen = set()
    for a in chapter_links:
        href = a.get("href", "").strip()
        title = a.get_text(strip=True)
        if href:
            full_url = urljoin(manga_url, href)
            if full_url not in seen:
                seen.add(full_url)
                chapters.append({"title": title or full_url, "url": full_url})

    chapters.reverse()  # usually listed newest-first
    return chapters


def search(query, session=None):
    """
    Confirmed from real search results page HTML.
    https://hentai20.io/?s=<query> is plain WordPress search. Real matches
    live in a specific block right under the "Search '<query>'" heading:
        <div class="listupd">
          <div class="bs"><div class="bsx">
            <a href="..." title="Title"><img src="cover.jpg"></a>
            <div class="tt">Title</div>
          </div></div>
        </div>
    IMPORTANT: the page ALSO has unrelated "Popular this week/month/all-time"
    sidebar widgets (div.serieslist.pop) that show on every page regardless
    of the search query -- we deliberately scope to .listupd only so those
    don't get mixed into the results.
    Returns [{"title": ..., "url": ..., "thumbnail": ...}, ...]
    """
    from urllib.parse import quote

    search_url = f"https://hentai20.io/?s={quote(query)}"
    logger.debug("hentai20 search request: url=%s query=%r", search_url, query)
    soup = get_soup(search_url, session=session)

    results_container = soup.select_one("div.listupd")
    if not results_container:
        logger.info("hentai20 search(%r) -> 0 result(s) (no .listupd container)", query)
        return []

    results = []
    for card in results_container.select("div.bsx"):
        link = card.select_one("a")
        title_el = card.select_one(".tt")
        img = card.select_one("img")
        if not link:
            continue
        thumb = None
        if img:
            thumb = img.get("src") or img.get("data-src")
        results.append({
            "title": title_el.get_text(strip=True) if title_el else link.get_text(strip=True),
            "url": link.get("href", "").strip(),
            "thumbnail": thumb,
        })
    logger.info("hentai20 search(%r) -> %d result(s): %s", query, len(results),
                [r["title"] for r in results])
    return results


def get_home_listing(page=1, session=None):
    """
    Explore page's per-source "browse" feed -- the site's own "Latest
    Update" homepage section (not the "Popular Today" slider or the
    "Recommendation" genre tabs, which use the exact same .listupd markup
    and would otherwise get mixed in if we selected .listupd globally).

    Confirmed from real saved homepage HTML. Structure:
        <div class="bixbox">
          <div class="releases"><h2>Latest Update</h2>...</div>
          <div class="listupd">
            <div class="utao styletwo"><div class="uta">
              <div class="imgu"><a class="series" href="...">
                <img src="real-cover.jpg" .../>
              </a></div>
              <div class="luf"><a class="series" href="...">
                <h4>Manga Title</h4>
              </a>...</div>
            </div></div>
            ...
            <div class="native-ad-item ..."> <!-- ad, not a .utao, skipped by the selector below --> </div>
            ...
          </div>
        </div>
    Unlike the Madara sites, covers here are plain <img src="..."> with the
    real URL already in src -- no lazy-load placeholder to work around.

    Pagination: page 1 is the homepage itself; page N>1 is /page/N/ (with
    the trailing slash -- confirmed via the network tab that /page/N
    without it 301-redirects to /page/N/, so we request the canonical form
    directly and skip that extra round trip).
    """
    if not page or page < 1:
        page = 1
    url = "https://hentai20.io/" if page == 1 else f"https://hentai20.io/page/{page}/"
    soup = get_soup(url, session=session)

    container = None
    for box in soup.select("div.bixbox"):
        heading = box.select_one(".releases h2")
        if heading and "latest update" in heading.get_text(strip=True).lower():
            container = box.select_one("div.listupd")
            break
    if container is None:
        logger.info("hentai20 get_home_listing(page=%d) -> no 'Latest Update' "
                     "section found (theme/markup may have changed)", page)
        return []

    results = []
    seen = set()
    for entry in container.select(".utao"):
        link = entry.select_one(".luf a.series") or entry.select_one("a.series")
        if not link:
            continue
        href = link.get("href", "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        title_el = entry.select_one(".luf h4")
        title = title_el.get_text(strip=True) if title_el else link.get_text(strip=True)
        img = entry.select_one(".imgu img")
        thumb = (img.get("src") or img.get("data-src")).strip() if img else None
        results.append({"title": title, "url": href, "thumbnail": thumb or None})

    logger.info("hentai20 get_home_listing(page=%d) -> %d result(s)", page, len(results))
    return results


def smart_search(query, session=None, max_results=None, promote_alt_titles=False):
    """
    Same fan-out/merge/rank strategy as madara.smart_search(), shared via
    smart_search.py: the query as-is, word-by-word fan-out, alt-title
    fan-out (AniList/Jikan/MangaDex/MangaUpdates), dedupe by url, re-rank
    by similarity to the original query. hentai20's own search already
    returns real thumbnails per result, so those carry through the merge
    untouched (first-seen wins -- a later thumbnail-less duplicate of the
    same url never overwrites it).
    """
    from smart_search import smart_search as _generic_smart_search
    return _generic_smart_search(search, query, session=session, max_results=max_results,
                                  promote_alt_titles=promote_alt_titles)


if __name__ == "__main__":
    import sys
    from common import download_chapter_images, make_cbz, safe_filename

    if len(sys.argv) > 1 and sys.argv[1] == "--search":
        if len(sys.argv) < 3:
            print("Usage: python hentai20.py --search <query>")
            sys.exit(1)
        results = search(sys.argv[2])
        if not results:
            print("No results found.")
        for r in results:
            print(f"{r['title']}: {r['url']}  [thumb: {r.get('thumbnail')}]")
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--smart-search":
        if len(sys.argv) < 3:
            print("Usage: python hentai20.py --smart-search <query>")
            sys.exit(1)
        results = smart_search(sys.argv[2])
        if not results:
            print("No results found.")
        for r in results:
            print(f"{r['title']}: {r['url']}  [thumb: {r.get('thumbnail')}]")
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "--list":
        if len(sys.argv) < 3:
            print("Usage: python hentai20.py --list <manga_series_url>")
            sys.exit(1)
        for ch in get_chapter_list(sys.argv[2]):
            print(f"{ch['title']}: {ch['url']}")
        sys.exit(0)

    if len(sys.argv) < 2:
        print("Usage: python hentai20.py <chapter_url>")
        print("       python hentai20.py --list <manga_series_url>")
        print("       python hentai20.py --search <query>")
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
