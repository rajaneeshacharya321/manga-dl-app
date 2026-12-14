"""
Shared download + CBZ packaging utilities, used by every site scraper.
"""
import json
import logging
import os
import re
import shutil
import zipfile
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}


def get_og_image(url, session=None, timeout=15):
    """
    Fetch a manga page and pull its <meta property="og:image" content="...">
    cover image. This is generic/site-agnostic -- og:image is a standard
    convention, not something specific to any one scraper -- so it works as
    a fallback thumbnail source for any site module, not just Madara.

    Best-effort, like every other lookup in this project: any failure
    (network, missing tag, etc.) returns None rather than raising, since a
    missing thumbnail should never break the rest of a search.

    The two failure modes look identical to a caller (both just get None
    back), but they mean very different things, so both get logged here
    at DEBUG so logs/manga_dl.log can distinguish them if a specific
    site's thumbnails keep coming up empty:
      - request failure (network error, 403, etc.) -- a bot-protection
        block would typically show up as this, with a real HTTP status
        code attached
      - page fetched fine (200) but no og:image tag present -- could be a
        genuinely cover-less page, but could also be an anti-bot
        interstitial/challenge page (e.g. Cloudflare) that returned 200
        with no real page content; the logged page title makes that
        distinguishable from a real manga page at a glance
    """
    from bs4 import BeautifulSoup

    log = get_logger("common")

    try:
        soup = get_soup(url, session=session, referer=url)
    except requests.RequestException as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        log.debug("get_og_image: request failed for url=%s status=%s err=%s",
                   url, status, e)
        return None

    tag = soup.select_one('meta[property="og:image"]')
    if not tag:
        title = soup.title.string.strip() if soup.title and soup.title.string else None
        log.debug("get_og_image: no og:image tag for url=%s page_title=%r "
                   "(if this doesn't look like the real manga page's title, "
                   "it's likely an anti-bot interstitial rather than a "
                   "genuinely missing cover)", url, title)
        return None
    content = tag.get("content", "").strip()
    return content or None


def get_logger(name, log_dir="logs"):
    """
    Shared logger used across all modules so every request we make and every
    response we parse (or fail to parse) lands in one place.

    - logs/manga_dl.log gets EVERYTHING (DEBUG+): full query strings, raw
      response summaries, tracebacks on caught exceptions.
    - Console only gets INFO+ (the normal print()-style progress messages
      you already see), so this doesn't spam your terminal -- check the log
      file when something looks wrong (e.g. a search that should've found
      a title but didn't).
    """
    logger = logging.getLogger(name)
    if not logger.handlers:
        os.makedirs(log_dir, exist_ok=True)
        fh = logging.FileHandler(os.path.join(log_dir, "manga_dl.log"), encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        ))
        logger.addHandler(fh)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
    return logger


def get_soup(url, session=None, referer=None):
    """Fetch a page and return a BeautifulSoup object."""
    from bs4 import BeautifulSoup
    s = session or requests.Session()
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    r = s.get(url, headers=headers, timeout=20)
    r.raise_for_status()
    # Deliberately parse r.content (raw bytes), not r.text: when a page
    # doesn't declare its charset cleanly, requests' encoding guess can be
    # wrong (seen in practice as "Omniscient Readerâ€™s Viewpoint" instead
    # of "Omniscient Reader's Viewpoint" -- classic UTF-8-decoded-as-
    # Latin-1 mojibake). BeautifulSoup's own encoding detection (via
    # UnicodeDammit) working from the raw bytes is more reliable here.
    return BeautifulSoup(r.content, "html.parser")


def download_image(url, referer=None, session=None, max_retries=3):
    """Download a single image, returns raw bytes. Raises on failure."""
    s = session or requests.Session()
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer  # many manga CDNs check this
    last_err = None
    for attempt in range(1, max_retries + 1):
        try:
            r = s.get(url, headers=headers, timeout=20)
            r.raise_for_status()
            content_type = r.headers.get("Content-Type", "")
            if not content_type.startswith("image/"):
                raise requests.RequestException(f"unexpected content-type: {content_type}")
            return r.content
        except requests.RequestException as e:
            last_err = e
    raise RuntimeError(f"Failed to download {url} after {max_retries} attempts: {last_err}")


COVER_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def find_cached_cover(manga_dir):
    """
    Returns the path to a manga's locally cached cover image, if one
    exists on disk, or None. Cheap disk-only lookup -- no network.

    Looks for a file literally named `cover.<ext>` (case-insensitive --
    `Cover.jpg`, `cover.JPG`, etc. all match). This is the exact naming
    convention apps like Kotatsu use for a manga's cover sitting alongside
    its chapter files, so a manga folder that was never touched by this
    app at all -- copied in by hand from a Kotatsu backup, synced from
    another device, whatever -- gets its cover picked up automatically,
    with no re-download and no _meta.json required.

    Also matches the legacy `_cover.<ext>` name (underscore prefix) that
    an earlier version of this app wrote, so covers already cached before
    this rename keep working without needing to be re-fetched.
    """
    if not os.path.isdir(manga_dir):
        return None
    legacy_match = None
    for name in os.listdir(manga_dir):
        stem, ext = os.path.splitext(name)
        ext = ext.lower()
        if ext not in COVER_EXTENSIONS:
            continue
        if stem.lower() == "cover":
            return os.path.join(manga_dir, name)
        if stem.lower() == "_cover" and legacy_match is None:
            legacy_match = os.path.join(manga_dir, name)
    return legacy_match


def cache_cover_image(manga_dir, thumbnail_url):
    """
    Best-effort local copy of a manga's cover, saved as cover<ext> inside
    its own folder alongside the .cbz files -- same filename convention
    Kotatsu uses, so covers cached by this app and covers copied in from
    a Kotatsu backup are indistinguishable to find_cached_cover() above.
    This is what lets the Downloads library and manga page show a real
    thumbnail fully offline instead of re-fetching it from the source
    site every time. Skipped entirely (no request made) if a cover is
    already cached, so this never re-downloads on every chapter grab --
    only once per manga.

    Like every other thumbnail lookup in this project, failure here is
    silent TO THE CALLER (never raises, never fails a chapter download
    over a missing cover) -- but every skip/failure reason is now logged
    at DEBUG, since "the cover just never shows up" was previously
    indistinguishable between several different causes (no thumbnail_url
    passed in at all, already cached, download failed, wrong content-type,
    etc.) with nothing in manga_dl.log to tell them apart.
    Returns the path written, or None if skipped/failed.
    """
    logger = get_logger("common")
    if not thumbnail_url:
        logger.debug("cache_cover_image: no thumbnail_url given for %s -- skipping", manga_dir)
        return None
    if find_cached_cover(manga_dir):
        logger.debug("cache_cover_image: %s already has a cached cover -- skipping", manga_dir)
        return None
    try:
        content = download_image(thumbnail_url, referer=thumbnail_url)
    except Exception as e:
        logger.warning("cache_cover_image: failed to fetch %s for %s: %s", thumbnail_url, manga_dir, e)
        return None

    ext = os.path.splitext(thumbnail_url.split("?")[0])[1].lower()
    if ext not in COVER_EXTENSIONS:
        ext = ".jpg"  # unrecognized/missing extension -- download_image()
        # already confirmed this is a real image via Content-Type, so a
        # generic .jpg is a safe-enough guess for browsers, which sniff
        # actual image content rather than trusting the extension alone.

    os.makedirs(manga_dir, exist_ok=True)
    path = os.path.join(manga_dir, f"cover{ext}")
    with open(path, "wb") as f:
        f.write(content)
    logger.info("cache_cover_image: cached cover for %s -> %s", manga_dir, path)
    return path


def download_chapter_images(image_urls, output_dir, referer=None, max_workers=6):
    """Download a list of image URLs in parallel, saved as 001.ext, 002.ext, ..."""
    if os.path.exists(output_dir):
        shutil.rmtree(output_dir)
    os.makedirs(output_dir)

    session = requests.Session()

    def _fetch_and_save(i, url):
        content = download_image(url, referer=referer, session=session)
        ext = os.path.splitext(url.split("?")[0])[1] or ".jpg"
        out_path = os.path.join(output_dir, f"{i:03}{ext}")
        with open(out_path, "wb") as f:
            f.write(content)
        print(f"  [{i}/{len(image_urls)}] saved {out_path}")
        return out_path

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_fetch_and_save, i, url): i
            for i, url in enumerate(image_urls, start=1)
        }
        for future in as_completed(futures):
            future.result()  # raise here if any page truly failed


def make_cbz(image_dir, cbz_path):
    """Zip a folder of images into a .cbz file."""
    if os.path.exists(cbz_path):
        os.remove(cbz_path)
    with zipfile.ZipFile(cbz_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in sorted(os.listdir(image_dir)):
            zf.write(os.path.join(image_dir, fname), fname)
    print(f"Done! Created {cbz_path}")


def safe_filename(text, maxlen=100):
    """Turn a chapter title/url into a safe filename fragment."""
    text = re.sub(r"[^\w\-]+", "_", text).strip("_")
    return text[:maxlen] or "chapter"


_ILLEGAL_FS_CHARS = re.compile(r'[\\/:*?"<>|]')
_MULTI_SPACE = re.compile(r"\s+")


def title_slug(title, maxlen=80):
    """
    Turn a manga TITLE into a clean, human-readable folder name -- kept
    as actual spaces, not underscores or dashes, and with no scheme/host
    noise in it (unlike the old scheme, which slugified the manga_url
    itself -- see server.py's _manga_dir_for/_fallback_title -- and
    surfaced folder names like "https_manhwatop_com_manga_im_an_evil_god
    _series"). This is meant to be looked at directly in a file browser,
    so "I Became The Tyrant" stays "I Became The Tyrant" rather than
    "I_Became_The_Tyrant" or "I-Became-The-Tyrant".

    Unlike safe_filename() (used for chapter filenames, where collision-
    proofing matters more than readability and underscores are fine),
    this only strips characters that are actually illegal in a folder
    name on disk, folds any dash/underscore a site's own title or slug
    might contain into a space, and collapses repeated whitespace.
    """
    text = _ILLEGAL_FS_CHARS.sub(" ", title or "")
    text = text.replace("-", " ").replace("_", " ")
    text = _MULTI_SPACE.sub(" ", text).strip()
    text = text.strip(" .")  # trailing dot/space is invalid on Windows
    return text[:maxlen].strip(" .") or "untitled"


def chapter_filename(position, title):
    """
    Build a chapter's on-disk filename from its 1-based POSITION in the
    manga's oldest->newest chapter list, not from its title alone.

    Title-only naming (the old scheme) collides whenever two chapters'
    titles reduce to the same safe_filename() output -- short/similar
    titles, or titles that both fall back to "chapter" after stripping
    non-word characters, all land on the same file. Once that file exists,
    every other chapter that hashes to it reads as "already downloaded"
    too (this was a real, confirmed bug). A position prefix makes that
    structurally impossible: two different positions can never produce the
    same filename, regardless of what the titles are.

    Zero-padded to 4 digits so filenames also sort correctly in a plain
    file browser for series with hundreds of chapters (0009_... before
    0010_..., where unpadded "9_..." would sort after "10_...").
    """
    return f"{position:04d}_{safe_filename(title)}.cbz"


# ---------------------------------------------------------------------------
# Batch download with skip-already-downloaded (manifest-tracked)
# ---------------------------------------------------------------------------

def load_manifest(manga_slug, base_dir="downloads"):
    """Load the download manifest for a manga. Returns {"downloaded_chapters": [...]}."""
    path = os.path.join(base_dir, f"{manga_slug}.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"downloaded_chapters": []}


def save_manifest(manga_slug, manifest, base_dir="downloads"):
    """Persist the manifest immediately -- called after each successful chapter
    so a crash mid-batch doesn't lose progress already made."""
    os.makedirs(base_dir, exist_ok=True)
    path = os.path.join(base_dir, f"{manga_slug}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)


def _resolve_bound(chapters, value, is_start):
    """
    Resolve a start/end bound to a 0-based index into `chapters`.
    value: None (open end), int (1-based position), or str (title match).
    Title matching tries an exact (case-insensitive) match first, then falls
    back to substring match, since titles from sites are often messy
    (e.g. "Chapter 5 - Some Subtitle").
    """
    if value is None:
        return 0 if is_start else len(chapters) - 1
    if isinstance(value, int):
        idx = value - 1
        return max(0, min(idx, len(chapters) - 1))
    if isinstance(value, str):
        needle = value.strip().lower()
        for i, ch in enumerate(chapters):
            if ch["title"].strip().lower() == needle:
                return i
        for i, ch in enumerate(chapters):
            if needle in ch["title"].strip().lower():
                return i
        raise ValueError(f"Could not find a chapter matching {value!r}")
    raise TypeError(f"start/end must be None, int, or str -- got {type(value)}")


def select_chapters(chapters, start=None, end=None):
    """
    chapters: oldest -> newest list from a site module's get_chapter_list().
    start/end: each None (unbounded), an int (1-based position in `chapters`),
        or a str matched against chapter title. Both bounds are inclusive.
    Returns the selected sublist, oldest -> newest.
    """
    if not chapters:
        return []
    start_idx = _resolve_bound(chapters, start, is_start=True)
    end_idx = _resolve_bound(chapters, end, is_start=False)
    if start_idx > end_idx:
        start_idx, end_idx = end_idx, start_idx
    return chapters[start_idx:end_idx + 1]


def batch_download(chapters, manga_slug, get_chapter_image_urls_fn,
                    start=None, end=None, base_dir="downloads", max_workers=6,
                    session=None):
    """
    Download a range of chapters, skipping ones already recorded in the
    manifest, and update the manifest after each successful chapter.

    chapters: full oldest->newest list from a site module's get_chapter_list()
    manga_slug: identifies this manga for the manifest + output folder
        (use safe_filename(manga_title) to build this)
    get_chapter_image_urls_fn: the site module's get_chapter_image_urls
        function (called as fn(chapter_url, session=session))
    start/end: optional range bounds -- see select_chapters(). None = all.

    Output layout:
        {base_dir}/{manga_slug}.json          <- manifest
        {base_dir}/{manga_slug}/<title>.cbz   <- one file per chapter

    Returns the final manifest dict.
    """
    manifest = load_manifest(manga_slug, base_dir)
    downloaded = set(manifest.get("downloaded_chapters", []))

    selected = select_chapters(chapters, start, end)
    manga_dir = os.path.join(base_dir, manga_slug)
    os.makedirs(manga_dir, exist_ok=True)

    to_fetch = [ch for ch in selected if ch["title"] not in downloaded]
    skipped = len(selected) - len(to_fetch)
    if skipped:
        print(f"Skipping {skipped} already-downloaded chapter(s).")

    for ch in to_fetch:
        print(f"Downloading {ch['title']} ...")
        try:
            urls = get_chapter_image_urls_fn(ch["url"], session=session)
            if not urls:
                print(f"  WARNING: no images found for {ch['title']}, skipping.")
                continue

            temp_dir = os.path.join(manga_dir, "_temp")
            cbz_path = os.path.join(manga_dir, safe_filename(ch["title"]) + ".cbz")
            download_chapter_images(urls, temp_dir, referer=ch["url"], max_workers=max_workers)
            make_cbz(temp_dir, cbz_path)
            shutil.rmtree(temp_dir, ignore_errors=True)

            downloaded.add(ch["title"])
            manifest["downloaded_chapters"] = sorted(downloaded)
            save_manifest(manga_slug, manifest, base_dir)
            print(f"  Saved {cbz_path}")
        except Exception as e:
            print(f"  FAILED {ch['title']}: {e}")
            continue

    return manifest
