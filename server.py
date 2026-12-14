"""
Local web UI backend for manga_dl.

Deliberately two separate endpoints instead of one big "search everything"
call:
  - GET /api/sites            -> just the ordered site list (id/name), no
                                  searching. Lets the frontend know how many
                                  rows exist total *before* it fetches any
                                  results, so the vertical list has a known
                                  end (no infinite scroll spinner).
  - GET /api/search/<site_id> -> runs ONE site's search, uncapped.

This split is what makes the vertical lazy-search possible: the frontend
only calls /api/search/<next site> when the user actually scrolls down to
it, rather than firing all site searches up front.

Downloads live on disk under a configurable storage root (see /api/settings
below), organised as one folder per manga, one .cbz file per chapter inside
it -- never a single bundled .zip, and never a browser "Save As" prompt.
Every download endpoint writes straight to that folder and reports back in
JSON; the frontend is responsible for showing progress while that happens.

Run with:
    uv run server.py
Then open http://127.0.0.1:5000 in a browser.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from flask import Flask, jsonify, request, send_from_directory, send_file, Response
from urllib.parse import urlparse, quote

import common
import netguard
import requests
import search_policy
import site_health
import site_prefs
import training
from common import get_logger, chapter_filename, cache_cover_image, find_cached_cover
from sites import SITES, SITES_BY_ID, ALLOWED_THUMBNAIL_DOMAINS

netguard.install()          # idempotent: launcher.py already did it; this covers running server.py directly
import bridge
bridge.start()           # local port 47821: the Companion extension fetches Cloudflare-blocked pages for the app

# Health is NOT seeded from the old log any more: that history is not comparable with new speed/captcha
# measurements. Run optimize_ranking.py (or optimize_ranking.bat) to measure every site from scratch.

app = Flask(__name__, static_folder="static", static_url_path="")
logger = get_logger("server")

# ---------------------------------------------------------------------------
# Storage location -- configurable, persisted separately from the downloads
# themselves so changing it (or losing the config file) never touches what's
# already on disk.
# ---------------------------------------------------------------------------

# Config lives in its own dir (NOT inside the downloads folder itself --
# that would make config.json show up as a fake "manga" entry in the
# downloads-library scan below). ~/.manga_dl mirrors the project's own name
# so it's easy to find, and works unmodified on Windows/Linux/Mac via
# os.path.expanduser.
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".manga_dl")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULT_STORAGE_ROOT = os.path.join(os.path.expanduser("~"), "manga_dl", "downloads")

# Reserved subfolder names inside the storage root that are NOT manga -- the
# per-chapter temp extraction area. The downloads-library scan below must
# skip these, or it'd show up as a fake "manga" entry.
_RESERVED_DOWNLOAD_SUBDIRS = {"_tmp"}


def _load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            root = data.get("storage_root")
            roots = [r for r in (data.get("storage_roots") or []) if isinstance(r, str) and r]
            if root:
                if root not in roots:
                    roots.insert(0, root)
                return {"storage_root": root, "storage_roots": roots}
        except Exception as e:
            logger.warning("couldn't read config.json, using default: %s", e)
    return {"storage_root": DEFAULT_STORAGE_ROOT, "storage_roots": [DEFAULT_STORAGE_ROOT]}


# In-memory, mutated by /api/settings -- this is the single source of truth
# while the server is running; every route below reads the storage root via
# get_downloads_dir() rather than a fixed constant, so changing it in
# Settings takes effect immediately for the next download, no restart.
_STATE = _load_config()


def _save_config():
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(_STATE, f, indent=2)
    except Exception as e:
        logger.warning("couldn't persist config.json: %s", e)


def get_downloads_dir():
    """The preferred location: where NEW manga get downloaded."""
    root = _STATE["storage_root"]
    os.makedirs(root, exist_ok=True)
    return root


def get_storage_roots():
    """Preferred location first, then every other saved location that exists right now
    (a removed SD card is just skipped). Reading looks in all of them."""
    pref = _STATE["storage_root"]
    roots = [pref]
    seen = {os.path.normcase(os.path.normpath(pref))}
    for r in _STATE.get("storage_roots", []):
        key = os.path.normcase(os.path.normpath(r))
        if key not in seen and os.path.isdir(r):
            roots.append(r)
            seen.add(key)
    return roots


# ---------------------------------------------------------------------------
# Favorites -- a Kotatsu-style "library" list, independent of whether a
# manga has ever been downloaded. Lives in CONFIG_DIR (not the storage
# root) for the same reason config.json does: it should survive/ignore
# switching storage_root in Settings, and never show up as a fake folder
# in the downloads scan.
# ---------------------------------------------------------------------------

FAVORITES_PATH = os.path.join(CONFIG_DIR, "favorites.json")


def _favorite_key(site, manga_url):
    return f"{site}::{manga_url}"


def _read_favorites():
    """Best-effort disk read, same resilience pattern as _read_manga_meta:
    a missing or corrupt file just means an empty library, never a crash."""
    if os.path.exists(FAVORITES_PATH):
        try:
            with open(FAVORITES_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
        except Exception as e:
            logger.warning("couldn't read favorites.json, treating as empty: %s", e)
    return []


def _write_favorites(entries):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(FAVORITES_PATH, "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=2)
    except Exception as e:
        logger.warning("couldn't persist favorites.json: %s", e)


# ---------------------------------------------------------------------------
# Per-manga metadata sidecar
# ---------------------------------------------------------------------------

def _manga_meta_path(manga_dir):
    return os.path.join(manga_dir, "_meta.json")


def _read_manga_meta(manga_dir):
    """Best-effort disk-only read. Always returns a dict with sane defaults
    -- a missing or corrupt _meta.json (deleted, half-written, from an
    older version of the app) never raises; a fresh-looking default is
    returned instead, and the next write recreates the file cleanly."""
    meta_path = _manga_meta_path(manga_dir)
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("read_positions", [])
                data.setdefault("last_known_total", 0)
                # read_filenames is the local/untracked-manga counterpart to
                # read_positions -- a folder with no manga_url on record
                # (Kotatsu import, hand-copied, etc.) has no site chapter
                # list to assign stable 1-based positions from, so read
                # state for it is keyed by the chapter's .cbz filename
                # instead. See /api/local-manga and /api/local-read-chapter.
                data.setdefault("read_filenames", [])
                return data
        except Exception:
            pass
    return {
        "site": "", "manga_url": "", "manga_title": "", "thumbnail": "",
        "read_positions": [], "last_known_total": 0, "read_filenames": [],
    }


def _write_manga_meta(manga_dir, **updates):
    """
    Sidecar file written alongside a manga's .cbz files, purely so the
    Downloads library page and the manga page's offline view (which only
    scan the filesystem -- this app has never kept a separate database)
    can show a real title/cover/last-known chapter count and know which
    site+URL to re-query, instead of guessing from the folder's slugified
    name. Safe to call repeatedly; only keys actually passed in `updates`
    are changed, everything else already on disk is preserved. Resilient
    to the file having been deleted or gone corrupt since the last write --
    _read_manga_meta() always hands back a usable dict to merge onto.
    """
    # "(untitled)" is manga.js's placeholder for a missing `title` query
    # param (see mangaTitle in static/manga.js) -- never worth persisting
    # over whatever's already saved, since that would permanently bake a
    # placeholder in over a real title the first successful save wrote.
    updates = {k: v for k, v in updates.items() if v not in (None, "", "(untitled)")}
    if not updates:
        return
    try:
        os.makedirs(manga_dir, exist_ok=True)
        existing = _read_manga_meta(manga_dir)
        existing.update(updates)
        with open(_manga_meta_path(manga_dir), "w", encoding="utf-8") as f:
            json.dump(existing, f)
    except Exception as e:
        # Metadata is a nice-to-have, never worth failing an actual chapter
        # download over.
        logger.warning("couldn't write manga meta for %s: %s", manga_dir, e)


def _fallback_title(slug, manga_url):
    """
    Best-effort human-readable title for a manga folder whose _meta.json
    has no manga_title saved (see server.py module docstring history /
    handoff notes -- this replaces the old `slug.replace("_", " ")`
    fallback, which surfaced the raw https/host-bearing folder slug,
    e.g. "https manhwatop com manga im an evil god series").

    Prefers the manga_url's last non-empty path segment (this is what a
    Madara-style series slug actually looks like, e.g.
    "im-an-evil-god-series" -> "Im An Evil God Series") since it carries
    no scheme/host noise. Falls back to stripping a leading scheme/host
    off the folder slug itself only when no manga_url is on record at
    all -- still imperfect (the host is still baked into that slug), but
    better than showing it completely raw.
    """
    if manga_url:
        path = urlparse(manga_url).path.strip("/")
        segment = path.rsplit("/", 1)[-1] if path else ""
        if segment:
            return segment.replace("-", " ").replace("_", " ").title()

    # No manga_url on record -- clean up the raw safe_filename() slug
    # instead. That slug is "<scheme>_<host>_<path...>" with every "/",
    # ".", etc. collapsed to "_" -- so peel off the first two
    # underscore-separated tokens (scheme, host) as a rough approximation.
    parts = slug.split("_")
    if len(parts) > 2 and parts[0] in ("http", "https"):
        parts = parts[2:]
    return " ".join(parts).title() or slug


# ---------------------------------------------------------------------------
# manga_url -> folder-slug index
# ---------------------------------------------------------------------------
# A folder's name is now a clean common.title_slug(manga_title) (e.g. "I Am
# The Tyrant"), not the old raw safe_filename(manga_url) slug -- but a
# folder name has to stay STABLE for a given manga_url across every call
# site, and plenty of call sites (local-status, cover, open-folder,
# read-chapter, refresh-downloaded) only ever have the url on hand, not the
# title. This index is the single source of truth that makes that work:
# once a slug is chosen for a manga_url (the first time a title happens to
# be available -- see _manga_dir_for below), every later url-only lookup
# reuses the exact same folder instead of guessing a name that might not
# match what's already on disk.
#
# Lives as a dotfile directly in the storage root (not in CONFIG_DIR)
# specifically so it's tied to whichever root is active -- switching
# storage_root in Settings switches index right along with it. The
# downloads-library scan and friends already skip dotfiles, so this never
# shows up as a fake "manga" entry the way config.json would if it lived in
# the downloads dir instead.
_INDEX_FILENAME = ".manga_dl_index.json"


def _index_path(downloads_dir):
    return os.path.join(downloads_dir, _INDEX_FILENAME)


def _load_index(downloads_dir):
    path = _index_path(downloads_dir)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.warning("couldn't read manga index, treating as empty: %s", e)
    return {}


def _save_index(downloads_dir, index):
    try:
        with open(_index_path(downloads_dir), "w", encoding="utf-8") as f:
            json.dump(index, f, indent=2)
    except Exception as e:
        logger.warning("couldn't persist manga index: %s", e)


def _unique_slug(downloads_dir, desired, index, manga_url):
    """
    `desired` with a disambiguating " (2)", " (3)", ... suffix appended if
    it's already claimed by a DIFFERENT manga_url in the index, or if a
    folder of that name already exists on disk that isn't already this
    manga_url's own folder. Idempotent: re-resolving a manga_url that's
    already mapped to `desired` (its own folder) returns `desired`
    unchanged rather than incrementing forever.
    """
    used_by_others = {slug for url, slug in index.items() if url != manga_url}
    slug = desired
    n = 2
    while slug in used_by_others or (
        os.path.isdir(os.path.join(downloads_dir, slug)) and index.get(manga_url) != slug
    ):
        slug = f"{desired} ({n})"
        n += 1
    return slug


def _manga_dir_for(manga_url, manga_title=None):
    downloads_dir = get_downloads_dir()
    index = _load_index(downloads_dir)

    if manga_url not in index:
        for other_root in get_storage_roots()[1:]:
            other_slug = _load_index(other_root).get(manga_url)
            if other_slug and os.path.isdir(os.path.join(other_root, other_slug)):
                return os.path.join(other_root, other_slug), other_slug

    slug = index.get(manga_url)
    if not slug and manga_title:
        # First time this manga_url has ever been resolved WITH a title on
        # hand -- lock in a clean slug for it now, so every future url-only
        # lookup (local-status, cover, open-folder, ...) lands on this same
        # folder from here on.
        desired = common.title_slug(manga_title)
        slug = _unique_slug(downloads_dir, desired, index, manga_url)
        index[manga_url] = slug
        _save_index(downloads_dir, index)

    if not slug:
        # No title available and this manga_url has never been resolved
        # before -- e.g. a local-status check on a manga that's never even
        # had its page opened yet. Nothing is downloaded here yet either way
        # (a real download always carries a title -- see api_download_chapter
        # / api_chapters), so this fallback path never actually gets written
        # to disk; it's just a placeholder path to check os.path.isdir
        # against. Deliberately NOT saved to the index -- the next call that
        # does have a title (opening the manga page) picks the real slug.
        slug = common.safe_filename(manga_url)

    return os.path.join(downloads_dir, slug), slug


# ---------------------------------------------------------------------------
# One-time cleanup of folders created by older versions of this app
# ---------------------------------------------------------------------------

_migrated_roots = set()


def _migrate_legacy_folders():
    for root in get_storage_roots():
        _migrate_legacy_folders_in(root)


def _migrate_legacy_folders_in(downloads_dir):
    """
    Renames any manga folder still using the old raw
    safe_filename(manga_url) name (e.g. "https_manhwatop_com_manga_im_an
    _evil_god_series") to a clean common.title_slug(manga_title) name (e.g.
    "Im An Evil God Series"), and records the mapping in the index -- so
    folders downloaded before this scheme existed end up looking exactly
    like ones downloaded after it, with no separate migration step for the
    person to run.

    Only touches folders whose _meta.json has BOTH manga_url and
    manga_title on record -- that's what makes the rename safe (there's a
    known-correct new name to move to). A folder with neither -- e.g. one
    copied in from a Kotatsu backup, which never had a _meta.json this app
    wrote -- is left completely alone; there's nothing to safely rename it
    to, and it doesn't need renaming anyway (see /api/local-manga, which
    works from folder names as-is).

    Runs at most once per storage root per server process (cheap after
    that -- every _manga_dir_for call just reads the now-populated index).
    """
    if downloads_dir in _migrated_roots:
        return
    _migrated_roots.add(downloads_dir)
    if not os.path.isdir(downloads_dir):
        return

    index = _load_index(downloads_dir)
    changed = False

    for name in list(os.listdir(downloads_dir)):
        if name in _RESERVED_DOWNLOAD_SUBDIRS or name.startswith("."):
            continue
        old_dir = os.path.join(downloads_dir, name)
        if not os.path.isdir(old_dir) or name in index.values():
            continue

        meta = _read_manga_meta(old_dir)
        manga_url = meta.get("manga_url", "")
        manga_title = meta.get("manga_title", "")
        if not manga_url or not manga_title:
            continue  # e.g. a Kotatsu import -- nothing safe to rename to

        desired = common.title_slug(manga_title)
        if desired == name:
            index[manga_url] = name
            changed = True
            continue

        new_slug = _unique_slug(downloads_dir, desired, index, manga_url)
        new_dir = os.path.join(downloads_dir, new_slug)
        try:
            os.rename(old_dir, new_dir)
            index[manga_url] = new_slug
            changed = True
            logger.info("migrated manga folder: %r -> %r", name, new_slug)
        except OSError as e:
            logger.warning("couldn't migrate folder %r -> %r: %s", name, new_slug, e)

    if changed:
        _save_index(downloads_dir, index)


def _annotate_chapters(manga_dir, chapters):
    """
    Given a manga's oldest->newest chapter list, checks the on-disk .cbz
    cache for each chapter by POSITION (see common.chapter_filename --
    this is the fix for the "every chapter shows as downloaded" bug, which
    was caused by title-only filenames colliding), without downloading
    anything. Returns (chapters_with_position_and_downloaded_flag,
    downloaded_count, total_bytes).
    """
    downloaded_count = 0
    total_bytes = 0
    annotated = []
    for position, ch in enumerate(chapters, start=1):
        fname = chapter_filename(position, ch["title"] or ch["url"])
        cbz_path = os.path.join(manga_dir, fname)
        is_downloaded = os.path.exists(cbz_path)
        if is_downloaded:
            downloaded_count += 1
            try:
                total_bytes += os.path.getsize(cbz_path)
            except OSError:
                pass
        annotated.append({**ch, "position": position, "downloaded": is_downloaded})
    return annotated, downloaded_count, total_bytes


def _local_slug_if_downloaded(manga_url):
    """
    Folder slug of this manga's downloads when at least one .cbz chapter is on disk, else None.
    Disk-only (never writes the index): lets /api/chapters point the manga page at the offline copy when the live
    source can't be reached, instead of leaving a downloaded series unreadable.
    """
    if not manga_url:
        return None
    try:
        manga_dir, slug = _manga_dir_for(manga_url)
        if os.path.isdir(manga_dir) and any(f.lower().endswith(".cbz") for f in os.listdir(manga_dir)):
            return slug
    except Exception as e:
        logger.debug("local slug lookup failed for %s: %s", manga_url, e)
    return None


def _chapters_failure(manga_url, message, status=200):
    """The /api/chapters answer when the live list can't be had. Carries `local_slug` when chapters are on disk."""
    body = {"chapters": [], "error": message}
    slug = _local_slug_if_downloaded(manga_url)
    if slug:
        body["local_slug"] = slug
    return jsonify(body), status


@app.after_request
def _no_cache(response):
    """
    This is a local dev tool, not a deployed site -- there's no benefit to
    letting the browser cache anything, and real cost to it: Flask doesn't
    send explicit Cache-Control headers by default, so after extracting an
    updated zip over the project folder, a normal page reload can still
    silently serve yesterday's app.js/style.css from the browser's cache
    instead of hitting the server for the new one. This forces every
    response (HTML, JS, CSS, API calls) to always be re-fetched, so "I
    changed the code and re-ran the server" always actually shows up.
    """
    # Site icons are the one exception: they're tiny, never change, and
    # there can be 100+ of them on the Explore page -- re-requesting them
    # all on every visit is pure waste (and counts against a tunnel's
    # request/bandwidth quota when exposed publicly). See api_site_icon.
    if request.path in ("/api/site-icon", "/favicon.ico", "/api/reader/page", "/api/reader/remote"):
        return response
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


def _check_allowed(url):
    """
    Shared guard for every route that accepts a caller-supplied URL
    (thumbnail/chapters/download-chapter). Without this, any of those
    routes would fetch and parse/return content from an arbitrary URL a
    caller passes in -- an open SSRF-style proxy. Every domain in
    ALLOWED_THUMBNAIL_DOMAINS is one of our own site modules' confirmed
    real domains, never user-suppliable.
    Returns None if allowed, or an (response, status) tuple to return early.
    """
    host = urlparse(url).hostname or ""
    if host not in ALLOWED_THUMBNAIL_DOMAINS and not any(host.endswith("." + d) for d in ALLOWED_THUMBNAIL_DOMAINS):
        return jsonify({"error": f"domain not allowed: {host!r}"}), 400
    return None


_DOMAIN_TO_SITE_ID = {s["domain"]: s["id"] for s in SITES if s.get("domain")}


def _site_id_for_host(host):
    """
    Maps a thumbnail URL's host back to its site, for attributing thumbnail
    latency (site_health.record_thumbnail_latency). Exact domain match first,
    then a CDN-subdomain match (e.g. cdn.asurascans.com -> asurascans.com).
    Returns None if nothing matches.
    """
    if not host:
        return None
    if host in _DOMAIN_TO_SITE_ID:
        return _DOMAIN_TO_SITE_ID[host]
    for domain, site_id in _DOMAIN_TO_SITE_ID.items():
        if host.endswith("." + domain):
            return site_id
    return None


def _resolve_slug_dir(slug):
    """
    Shared guard for every route that accepts a caller-supplied folder
    `slug` instead of a manga_url -- the local/untracked-manga endpoints
    (local-manga, local-read-chapter, cover-by-slug, open-folder). `slug`
    must be a single, existing path segment directly under the storage
    root -- never a path separator or "..", so this can't be used to read
    or open anything outside the downloads folder.

    Returns (manga_dir, None) if valid, or (None, (response, status)) to
    return straight from the caller.
    """
    # A slug is the manga folder's path relative to a storage root, with "/" between folders: a plain name for a
    # manga directly inside the root, "Series Folder/Some Manga" for one a few folders down (see _iter_manga_dirs).
    if not slug or "\\" in slug or "\0" in slug:
        return None, (jsonify({"error": "missing or invalid slug"}), 400)
    parts = slug.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") or p in _RESERVED_DOWNLOAD_SUBDIRS for p in parts):
        return None, (jsonify({"error": "missing or invalid slug"}), 400)

    downloads_dir = get_downloads_dir()
    manga_dir = os.path.join(downloads_dir, *parts)
    for root in get_storage_roots():
        candidate = os.path.join(root, *parts)
        if os.path.isdir(candidate):
            downloads_dir, manga_dir = root, candidate
            break
    # Whatever the slug was, the folder must still sit inside the storage root it was found under.
    try:
        inside = os.path.commonpath([os.path.realpath(manga_dir), os.path.realpath(downloads_dir)]) == os.path.realpath(downloads_dir)
    except ValueError:
        inside = False
    if not inside:
        return None, (jsonify({"error": "invalid slug"}), 400)
    return manga_dir, None


_LIBRARY_MAX_DEPTH = 12


def _iter_manga_dirs(root):
    """Yields (slug, manga_dir, cbz_files) for every folder under `root`, at any depth, that holds .cbz chapters.
    A folder that holds chapters is a manga and is not searched further; a folder that doesn't is just a container
    (an author, a "Manhwa" shelf, an import folder ...) and is searched. Dot-folders and _tmp are skipped."""
    root = os.path.normpath(root)
    stack = [(root, "", 0)]
    while stack:
        folder, rel, depth = stack.pop()
        try:
            names = sorted(os.listdir(folder), key=str.lower)
        except OSError:
            continue
        files = [n for n in names if n.lower().endswith(".cbz") and os.path.isfile(os.path.join(folder, n))]
        if files and rel:
            yield rel, folder, files          # a folder with chapters is a manga; keep looking below it too (more manga may sit inside)
        if depth >= _LIBRARY_MAX_DEPTH:
            continue
        for n in names:
            if n in _RESERVED_DOWNLOAD_SUBDIRS or n.startswith("."):
                continue
            sub = os.path.join(folder, n)
            if os.path.isdir(sub) and not os.path.islink(sub):
                stack.append((sub, f"{rel}/{n}" if rel else n, depth + 1))


def _launch_kotatsu_app():
    """
    Bring Kotatsu itself to the foreground on Android/Termux -- this
    used to try handing it the chapter .cbz directly via a VIEW intent
    with a guessed MIME type (application/x-cbz etc, pinned to Kotatsu's
    package). That's now confirmed impossible, not just unverified:
    checked directly against Kotatsu's own AndroidManifest.xml (its
    `devel` branch source, inspected this session) -- Kotatsu declares
    NO VIEW intent-filter for any comic/archive MIME type at all, only a
    web deep-link, a `kotatsu://manga` scheme for its own catalog
    sources, and a plain LAUNCHER filter. So the old VIEW-intent attempt
    could never have matched any of Kotatsu's activities.

    Worse, it was actively lying about that: `am start` on this device
    apparently prints its "couldn't resolve intent" failure somewhere
    other than stdout (stderr, or a differently-worded message), so the
    old `"Error" not in result.stdout` check read every failed attempt
    as a success -- meaning _open_chapter() below always reported
    `opened: true` back to the browser with nothing having actually
    opened, which also meant the client-side fallback in site.js (the
    download + bring-Kotatsu-forward handoff) never ran either, since
    that only fires when the server admits it couldn't open the file.
    That silent false-success is what "Read just sits on Opening... then
    does nothing" was.

    This function launches Kotatsu's actual MainActivity by its exact
    component name (org.koitharu.kotatsu.main.ui.MainActivity, confirmed
    exported with the LAUNCHER filter in the manifest) instead -- a
    plain app-launch, the same as tapping its icon, no file/MIME
    matching involved, so there's nothing here for Android to silently
    fail to resolve. It still can't jump to the specific chapter (see
    above -- nothing outside Kotatsu can), only bring the app forward,
    same honest limit as the "Open Kotatsu" button already has.

    Returns True only once `am` has actually reported starting the
    activity (checking both stdout and stderr this time), False for
    anything else (not on Android/Termux, Kotatsu not installed, `am`
    missing, permission denied, etc.) -- the caller falls back to
    _open_in_file_manager() whenever this returns False.
    """
    if not shutil.which("am"):
        return False  # not on Android (or no shell access to `am`)
    try:
        result = subprocess.run(
            ["am", "start", "-n",
             "org.koitharu.kotatsu/org.koitharu.kotatsu.main.ui.MainActivity"],
            capture_output=True, text=True, timeout=10,
        )
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode == 0 and "Error" not in output:
            return True
        logger.warning("couldn't launch Kotatsu: rc=%s output=%r", result.returncode, output)
    except Exception as e:
        logger.warning("couldn't launch Kotatsu: %s", e)
    return False


def _open_chapter(path):
    """
    Open a downloaded chapter file for reading. Tries bringing Kotatsu
    itself forward first (see _launch_kotatsu_app), and only falls back
    to the OS's own default handler for that file type if Kotatsu isn't
    available or the launch didn't work -- same end result as before on
    any machine that isn't Android with Kotatsu installed.
    """
    if _launch_kotatsu_app():
        return
    _open_in_file_manager(path)


def _open_in_file_manager(path):
    """
    Reveal `path` (a folder or a file) in the OS's native file manager /
    default handler. Best-effort: this is a local tool, so the common
    case (someone running this on their own machine or phone, some kind
    of UI present) just works; if there's no handler available (e.g.
    running fully headless over SSH with no termux-api installed) this
    raises and the caller reports it as a normal JSON error rather than
    crashing the request.
    """
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: this branch only runs on Windows
    elif sys.platform == "darwin":
        subprocess.run(["open", path], check=True)
    elif shutil.which("termux-open"):
        # Termux (Android): xdg-open doesn't exist there. termux-open is
        # Termux:API's equivalent -- ships with the termux-api package,
        # `pkg install termux-api` (plus the companion Termux:API app from
        # F-Droid). Checked via shutil.which rather than an env var, since
        # that's the actual thing that has to be true for this to work.
        subprocess.run(["termux-open", path], check=True)
    else:
        subprocess.run(["xdg-open", path], check=True)


@app.route("/")
def index():
    """
    Explore is now the homepage -- the app opens straight into it, per
    feedback that this is the actual daily-use entry point (browse a
    source, or use the search box at the top), not the cross-site
    "search everything" page that used to live here.
    """
    return send_from_directory(app.static_folder, "history.html")


@app.route("/search")
def search_page():
    """
    The cross-site search page (searches every configured site at once)
    -- this used to be the homepage; moved here once Explore became "/".
    Still the same static shell/behavior, just a different URL.
    """
    return send_from_directory(app.static_folder, "index.html")


@app.route("/manga")
def manga_page():
    """
    The manga detail/download page. All the actual data (chapter list,
    thumbnail if not already known) is fetched client-side from the query
    params (site, url, title, thumbnail) -- this route just serves the
    static shell, same as index().
    """
    return send_from_directory(app.static_folder, "manga.html")


@app.route("/downloads")
def downloads_page():
    """The Downloads library page -- static shell, same pattern as manga_page()."""
    return send_from_directory(app.static_folder, "downloads.html")


@app.route("/manga-local")
def manga_local_page():
    """
    The manga detail page for a folder this app has no manga_url for --
    a Kotatsu import, or anything else copied in by hand. Distinct from
    manga_page(): everything it shows comes from /api/local-manga (a pure
    disk scan keyed by `slug`, not from a site's live chapter list), and
    "Read" opens the chapter with Kotatsu (see _open_chapter) instead of
    offering a Download button -- there's nothing to download, it's
    already on disk. Static shell, same pattern as manga_page().
    """
    return send_from_directory(app.static_folder, "manga-local.html")


# ---------------------------------------------------------------------------
# History -- titles whose page was opened, newest first, kept next to favorites.
# ---------------------------------------------------------------------------

HISTORY_PATH = os.path.join(CONFIG_DIR, "history.json")
_HISTORY_LIMIT = 100


def _read_history():
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_history(entries):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=2)
    except OSError as e:
        logger.warning("couldn't persist history.json: %s", e)


# Home-page pins: an ordered list of "site|manga_url" keys the user dragged to the top of Home.
HISTORY_PINS_PATH = os.path.join(CONFIG_DIR, "history_pins.json")


def _read_history_pins():
    try:
        with open(HISTORY_PINS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [str(k) for k in data] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_history_pins(keys):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(HISTORY_PINS_PATH, "w", encoding="utf-8") as f:
            json.dump(keys, f, indent=2)
    except OSError as e:
        logger.warning("couldn't persist history_pins.json: %s", e)


@app.route("/api/backup")
def api_backup():
    return jsonify({"app": "manga_dl", "version": 1, "history": _read_history(), "favorites": _read_favorites()})


@app.route("/api/restore", methods=["POST"])
def api_restore():
    """Add-only merge: entries already here are kept as they are, nothing is deleted."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("app") != "manga_dl":
        return jsonify({"error": "That isn't a manga_dl backup file."}), 400
    added = {}
    for name, read, write in (("history", _read_history, _write_history),
                              ("favorites", _read_favorites, _write_favorites)):
        current = read()
        key = lambda e: (e.get("site"), e.get("manga_url") or e.get("url") or json.dumps(e, sort_keys=True))
        seen = {key(e) for e in current}
        new = []
        for e in data.get(name) or []:
            if isinstance(e, dict) and key(e) not in seen:
                seen.add(key(e))
                new.append(e)
        if name == "history":
            new = new[:max(0, _HISTORY_LIMIT - len(current))]
        if new:
            write(current + new)
        added[name] = len(new)
    return jsonify({"added": added})


@app.route("/history")
def history_page():
    return send_from_directory(app.static_folder, "history.html")


HISTORY_COVER_DIR = os.path.join(CONFIG_DIR, "history_covers")
_hist_cover_busy = set()


def _hist_key(manga_url):
    import hashlib
    return hashlib.sha1(manga_url.encode("utf-8")).hexdigest()[:20]


def _hist_cover_path(key):
    if os.path.isdir(HISTORY_COVER_DIR):
        for name in os.listdir(HISTORY_COVER_DIR):
            if name.startswith(key + "."):
                return os.path.join(HISTORY_COVER_DIR, name)
    return None


def _cache_history_cover(manga_url, thumb_url):
    """Background: save this title's cover under the app's own data folder so History never depends on the site."""
    key = _hist_key(manga_url)
    if key in _hist_cover_busy or _hist_cover_path(key):
        return
    _hist_cover_busy.add(key)

    def work():
        try:
            url = thumb_url
            if not url:
                guard = _check_allowed(manga_url)
                if guard is None:
                    url = common.get_og_image(manga_url)
            if not url or not url.startswith("http"):
                return
            r = requests.get(url, timeout=20, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                "Referer": manga_url,
            })
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) > 8_000_000 or not r.content:
                return
            ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "image/avif": "avif"}.get(ctype, "jpg")
            os.makedirs(HISTORY_COVER_DIR, exist_ok=True)
            with open(os.path.join(HISTORY_COVER_DIR, f"{key}.{ext}"), "wb") as f:
                f.write(r.content)
        except Exception as e:
            logger.debug("history cover cache failed for %s: %s", manga_url, e)
        finally:
            _hist_cover_busy.discard(key)

    import threading
    threading.Thread(target=work, daemon=True).start()


@app.route("/api/history-cover")
def api_history_cover():
    key = re.sub(r"[^0-9a-f]", "", request.args.get("key", ""))
    path = _hist_cover_path(key) if key else None
    if not path:
        return ("", 404)
    return send_file(path, max_age=86400)


def _history_progress(manga_url, roots):
    """Percent of chapters read (0-100) for a history tile; 0 when nothing is known.
    The folder is found through the url index, or -- for a title that was read online and never downloaded -- under the plain
    url-derived name the reader falls back to; the best (most chapters read) of those folders wins."""
    best = 0
    for root, index in roots:
        names = []
        if index.get(manga_url):
            names.append(index[manga_url])
        try:
            names.append(common.safe_filename(manga_url))
        except Exception:
            pass
        for slug in dict.fromkeys(names):
            d = os.path.join(root, slug)
            if not os.path.isdir(d):
                continue
            meta = _read_manga_meta(d)
            read = [p for p in meta.get("read_positions", []) if isinstance(p, int)]
            read_n = max(len(read), len(meta.get("read_filenames", []) or []))
            if not read_n:
                continue
            try:
                on_disk = sum(1 for f in os.listdir(d) if f.lower().endswith(".cbz"))
            except OSError:
                on_disk = 0
            total = max(int(meta.get("last_known_total") or 0), max(read, default=0), on_disk, read_n)
            best = max(best, round(100 * read_n / total) if total else 0)
    return best


@app.route("/api/history")
def api_history():
    entries = _read_history()
    roots = []
    for root in get_storage_roots():
        try:
            roots.append((root, _load_index(root)))
        except Exception:
            pass
    pins = _read_history_pins()
    present = {f"{e.get('site')}|{e.get('manga_url')}" for e in entries}
    pins = [k for k in pins if k in present]          # a removed title loses its pin
    for i, e in enumerate(entries):
        k = f"{e.get('site')}|{e.get('manga_url')}"
        e["pin"] = pins.index(k) if k in pins else None
        e["progress"] = _history_progress(e.get("manga_url", ""), roots)
        e["site_name"] = (SITES_BY_ID.get(e.get("site")) or {}).get("name") or e.get("site", "")
        key = _hist_key(e.get("manga_url", ""))
        if _hist_cover_path(key):
            e["cover"] = f"/api/history-cover?key={key}"
        elif i < 40:
            _cache_history_cover(e.get("manga_url", ""), e.get("thumbnail", ""))   # backfill older entries
    return jsonify({"entries": entries})


@app.route("/api/history", methods=["POST"])
def api_history_post():
    """{site, manga_url, title, thumbnail} records a visit; add "remove": true to forget one, or {"clear": true} for all."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "JSON request required"}), 400
    if data.get("clear"):
        _write_history([])
        return jsonify({"ok": True})
    if isinstance(data.get("remove_many"), list):
        drop = {(str(x.get("site") or ""), str(x.get("manga_url") or "")) for x in data["remove_many"] if isinstance(x, dict)}
        _write_history([e for e in _read_history() if (e.get("site"), e.get("manga_url")) not in drop])
        return jsonify({"ok": True})
    site, url = str(data.get("site") or ""), str(data.get("manga_url") or "")
    if not site or not url:
        return jsonify({"error": "site and manga_url are required"}), 400
    old = _read_history()
    previous = next((e for e in old if e.get("site") == site and e.get("manga_url") == url), {})
    entries = [e for e in old if e is not previous]
    if not data.get("remove"):
        entries.insert(0, {
            "site": site, "manga_url": url,
            "title": str(data.get("title") or previous.get("title") or "(untitled)"),
            "thumbnail": str(data.get("thumbnail") or previous.get("thumbnail") or ""),
            "ts": int(time.time()),
        })
        _cache_history_cover(url, str(data.get("thumbnail") or previous.get("thumbnail") or ""))
    pinned = set(_read_history_pins())
    keep = entries[:_HISTORY_LIMIT] + [e for e in entries[_HISTORY_LIMIT:] if f"{e.get('site')}|{e.get('manga_url')}" in pinned]   # pinned titles never fall off the end
    _write_history(keep)
    return jsonify({"ok": True})


@app.route("/api/history/pins", methods=["POST"])
def api_history_pins():
    """{"keys": ["site|manga_url", ...]} -- the full ordered list of pinned Home titles ([] unpins everything)."""
    data = request.get_json(silent=True)
    keys = data.get("keys") if isinstance(data, dict) else None
    if not isinstance(keys, list):
        return jsonify({"error": "keys (a list) is required"}), 400
    present = {f"{e.get('site')}|{e.get('manga_url')}" for e in _read_history()}
    clean, seen = [], set()
    for k in keys:
        k = str(k)
        if k in present and k not in seen:
            seen.add(k)
            clean.append(k)
    _write_history_pins(clean)
    return jsonify({"ok": True, "pinned": len(clean)})


# Pinned order for the list pages (Local storage, Downloads): scope -> ordered list of keys.
LIST_PINS_PATH = os.path.join(CONFIG_DIR, "list_pins.json")
_LIST_PIN_SCOPES = {"storage", "downloads-live", "downloads-finished", "downloads-done"}


def _read_list_pins():
    try:
        with open(LIST_PINS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@app.route("/api/pins/<scope>")
def api_list_pins_get(scope):
    if scope not in _LIST_PIN_SCOPES:
        return jsonify({"error": "unknown scope"}), 404
    keys = _read_list_pins().get(scope)
    return jsonify({"keys": [str(k) for k in keys] if isinstance(keys, list) else []})


@app.route("/api/pins/<scope>", methods=["POST"])
def api_list_pins_post(scope):
    """{"keys": [...]} -- the full ordered list of pinned keys for this page ([] unpins everything)."""
    if scope not in _LIST_PIN_SCOPES:
        return jsonify({"error": "unknown scope"}), 404
    data = request.get_json(silent=True)
    keys = data.get("keys") if isinstance(data, dict) else None
    if not isinstance(keys, list):
        return jsonify({"error": "keys (a list) is required"}), 400
    clean, seen = [], set()
    for k in keys:
        k = str(k)[:300]
        if k and k not in seen:
            seen.add(k)
            clean.append(k)
    allpins = _read_list_pins()
    allpins[scope] = clean
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LIST_PINS_PATH, "w", encoding="utf-8") as f:
            json.dump(allpins, f, indent=2)
    except OSError as e:
        logger.warning("couldn't persist list_pins.json: %s", e)
        return jsonify({"error": "couldn't save"}), 500
    return jsonify({"ok": True, "pinned": len(clean)})


@app.route("/favorites")
def favorites_page():
    """
    The Favorites library -- a Kotatsu-style list of manga you've
    starred, independent of whether they've been downloaded. Static
    shell, same pattern as every other page() route; data comes from
    /api/favorites client-side.
    """
    return send_from_directory(app.static_folder, "favorites.html")


@app.route("/settings")
def settings_page():
    """Settings list (Kotatsu-style) -- static shell."""
    return send_from_directory(app.static_folder, "settings.html")


@app.route("/settings/downloads")
def settings_downloads_page():
    """Downloads settings: downloads folder + local manga directories."""
    return send_from_directory(app.static_folder, "settings-downloads.html")


@app.route("/settings/downloads/directories")
def settings_directories_page():
    """Local manga directories (storage locations) cards."""
    return send_from_directory(app.static_folder, "settings-directories.html")


@app.route("/settings/training")
def settings_training_page():
    """Site-ranking training."""
    return send_from_directory(app.static_folder, "settings-training.html")


@app.route("/settings/backup")
def settings_backup_page():
    """Backup and restore."""
    return send_from_directory(app.static_folder, "settings-backup.html")


@app.route("/explore")
def explore_page():
    """Explore page -- grid of sources, static shell."""
    return send_from_directory(app.static_folder, "explore.html")


@app.route("/source")
def source_page():
    """
    Per-source browse page (that source's own home/latest feed, plus a
    search box scoped to just that site). Which site is decided
    client-side from a ?site=<id> query param -- same pattern as
    manga_page() reading its own query params.
    """
    return send_from_directory(app.static_folder, "source.html")


_FOLDER_DIALOG_PS = r"""
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = 'Choose where Manga DL saves downloads'
$dialog.SelectedPath = $env:MANGA_DL_BROWSE_START
if ($dialog.ShowDialog($owner) -eq 'OK') { [Console]::Write($dialog.SelectedPath) }
"""


@app.route("/api/browse-folder", methods=["POST"])
def api_browse_folder():
    """
    Show the Windows folder picker on the PC running the server and return the
    chosen path ("" when cancelled). The Android app uses its own native picker
    instead. Requiring a JSON body stops other web pages from popping it up.
    """
    if not request.is_json:
        return jsonify({"error": "JSON request required"}), 415
    if os.name != "nt":
        return jsonify({"error": "Browse isn't available here; type the folder path instead."}), 501
    import subprocess
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", _FOLDER_DIALOG_PS],
            capture_output=True, encoding="utf-8", errors="replace", timeout=600,
            stdin=subprocess.DEVNULL,   # otherwise PowerShell can sit waiting for input
            env={**os.environ, "MANGA_DL_BROWSE_START": _STATE["storage_root"]},
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception as e:
        return jsonify({"error": f"couldn't open the folder picker: {e}"}), 500
    if proc.returncode != 0:
        logger.warning("folder picker failed (%s): %s", proc.returncode, proc.stderr.strip()[:500])
        return jsonify({"error": "couldn't open the folder picker"}), 500
    return jsonify({"path": proc.stdout.strip()})


@app.route("/api/settings", methods=["GET"])
def api_settings_get():
    # Not get_downloads_dir(): this page must still load when the saved folder is gone (SD card removed), so it can be changed.
    root = _STATE["storage_root"]
    return jsonify({
        "storage_root": root,
        "default_storage_root": DEFAULT_STORAGE_ROOT,
        "is_default": os.path.normpath(root) == os.path.normpath(DEFAULT_STORAGE_ROOT),
        "locations": _locations_info(),
    })


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _locations_info():
    out = []
    for r in _STATE["storage_roots"]:
        info = {"path": r, "preferred": _same_path(r, _STATE["storage_root"]), "exists": os.path.isdir(r),
                "free_bytes": None, "total_bytes": None, "manga_count": 0, "used_bytes": 0}
        if info["exists"]:
            try:
                du = shutil.disk_usage(r)
                info["free_bytes"], info["total_bytes"] = du.free, du.total
            except OSError:
                pass
            try:
                for _slug, _dir, files in _iter_manga_dirs(r):
                    info["manga_count"] += 1
                    for f in files:
                        try:
                            info["used_bytes"] += os.path.getsize(os.path.join(_dir, f))
                        except OSError:
                            pass
            except OSError:
                pass
        out.append(info)
    out.sort(key=lambda i: not i["preferred"])
    return out


def _check_writable(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".manga_dl_write_test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return None
    except Exception as e:
        return f"can't use that folder: {e}"


@app.route("/api/settings/locations", methods=["POST"])
def api_settings_locations():
    """Manage several storage locations: add / prefer / remove. Only the preferred one receives new
    downloads; every location is read. Removing never deletes files."""
    data = request.get_json(silent=True) or {}
    action = (data.get("action") or "").strip()
    path = os.path.expanduser((data.get("path") or "").strip())
    if not path:
        return jsonify({"error": "path is required"}), 400
    known = next((r for r in _STATE["storage_roots"] if _same_path(r, path)), None)

    if action in ("add", "prefer"):
        if action == "prefer" and not known:
            return jsonify({"error": "that location isn't in the list"}), 404
        will_download_here = action == "prefer" or bool(data.get("prefer"))
        if will_download_here or not os.path.isdir(path):
            # New downloads are written here (or the folder has to be created), so it must be writable.
            err = _check_writable(path)
        else:
            # Only read from: a Kotatsu folder, an SD card or another app's folder can be read-only and that is fine.
            try:
                os.listdir(path)
                err = None
            except OSError as e:
                err = f"can't read that folder: {e}"
        if err:
            return jsonify({"error": err}), 400
        if not known:
            _STATE["storage_roots"].append(path)
            known = path
        if will_download_here:
            _STATE["storage_root"] = known
    elif action == "remove":
        if not known:
            return jsonify({"error": "that location isn't in the list"}), 404
        if _same_path(known, _STATE["storage_root"]):
            return jsonify({"error": "Make another location preferred before removing this one."}), 400
        _STATE["storage_roots"] = [r for r in _STATE["storage_roots"] if not _same_path(r, known)]
    else:
        return jsonify({"error": "unknown action"}), 400
    _save_config()
    return jsonify({"storage_root": _STATE["storage_root"], "locations": _locations_info()})


@app.route("/api/settings", methods=["POST"])
def api_settings_post():
    """
    Change the storage root. Validates the path is actually usable (can be
    created, is writable) BEFORE accepting it -- a rejected path leaves the
    previous setting untouched rather than silently breaking every
    download afterward. Does not move any existing downloads; those stay
    where they are.
    """
    data = request.get_json(silent=True) or {}
    new_root = (data.get("storage_root") or "").strip()
    if not new_root:
        return jsonify({"error": "storage_root is required"}), 400

    new_root = os.path.expanduser(new_root)
    try:
        os.makedirs(new_root, exist_ok=True)
        probe = os.path.join(new_root, ".manga_dl_write_test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except Exception as e:
        return jsonify({"error": f"can't use that folder: {e}"}), 400

    existing = next((r for r in _STATE["storage_roots"] if _same_path(r, new_root)), None)
    if existing:
        new_root = existing
    else:
        _STATE["storage_roots"].append(new_root)
    _STATE["storage_root"] = new_root
    _save_config()
    logger.info("settings: storage_root changed to %s", new_root)
    return jsonify({"storage_root": new_root})


@app.route("/api/open-folder")
def api_open_folder():
    """
    Opens a folder in the OS's file manager -- either a specific manga's
    folder (pass manga_url) or the whole storage root (no params).
    """
    manga_url = request.args.get("manga_url", "").strip()
    slug = request.args.get("slug", "").strip()
    if manga_url:
        guard = _check_allowed(manga_url)
        if guard:
            return guard
        target, _ = _manga_dir_for(manga_url)
    elif slug:
        # Slug-only lookup -- for a folder this app has no manga_url for
        # at all (a Kotatsu import, or anything else copied in by hand).
        # See _resolve_slug_dir.
        target, err = _resolve_slug_dir(slug)
        if err:
            return err
    else:
        target = get_downloads_dir()

    if not os.path.isdir(target):
        return jsonify({"error": "that folder doesn't exist yet -- nothing downloaded here"}), 404

    try:
        _open_in_file_manager(target)
        return jsonify({"opened": target})
    except Exception as e:
        logger.warning("open-folder failed for %s: %s", target, e)
        return jsonify({"error": str(e), "path": target}), 500


@app.route("/api/training/start", methods=["POST"])
def api_training_start():
    """
    Starts a background "training" run (see training.py): one keyword at a
    time, searched across every site, feeding outcomes into site_health.py
    through the never-demote ratchet. Returns immediately; the frontend
    polls /api/training/status.
    """
    data = request.get_json(silent=True) or {}
    raw = data.get("keywords")
    if not isinstance(raw, list):
        return jsonify({"error": "keywords must be a list of strings"}), 400

    # Trim, drop blanks and case-insensitive duplicates, keep pasted order.
    seen = set()
    keywords = []
    for k in raw:
        k = str(k).strip()
        if k and k.lower() not in seen:
            seen.add(k.lower())
            keywords.append(k)

    if not keywords:
        return jsonify({"error": "no usable keywords found -- paste one per line"}), 400

    try:
        training.start(keywords)
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 409

    state = training.get_state()
    logger.info("training: started with %d keyword(s) across %d site(s)",
                state["total_keywords"], state["total_sites"])
    return jsonify(state)


@app.route("/api/training/status")
def api_training_status():
    return jsonify(training.get_state())


@app.route("/api/training/stop", methods=["POST"])
def api_training_stop():
    training.stop()
    return jsonify(training.get_state())


@app.route("/api/toggle-read", methods=["POST"])
def api_toggle_read():
    """
    Flips a chapter's read/unread status ONLY -- never opens the file.
    Split out from the old /api/read-chapter (which conflated "open this
    chapter" with "mark it read", so re-reading an already-read chapter
    meant first un-marking it, opening it, then it silently flipped back
    to read). This is the "Mark read / Mark unread" button; /api/open-
    chapter below is the separate always-available "Read" button.
    """
    data = request.get_json(silent=True) or {}
    manga_url = (data.get("manga_url") or "").strip()
    position = data.get("position")
    if not manga_url or not isinstance(position, int):
        return jsonify({"error": "manga_url and position are required"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard

    manga_dir, _ = _manga_dir_for(manga_url)
    meta = _read_manga_meta(manga_dir)
    read_positions = set(meta.get("read_positions", []))
    if position in read_positions:
        read_positions.discard(position)
        is_read = False
    else:
        read_positions.add(position)
        is_read = True
    _write_manga_meta(manga_dir, read_positions=sorted(read_positions))
    return jsonify({"read": is_read, "read_count": len(read_positions)})


@app.route("/api/open-chapter", methods=["POST"])
def api_open_chapter():
    """
    The "Read" button's endpoint: ALWAYS marks the chapter read (adds it
    to read_positions -- never removes it, so this is safe to call every
    time someone re-reads a chapter without disturbing its read badge)
    and best-effort opens it server-side via _open_chapter (Kotatsu on
    Android/Termux, otherwise the OS default handler -- e.g. Yomikiru on
    Windows). That server-side open only actually reaches a screen when
    the browser making this request is running on the SAME machine as
    this server (the normal desktop case: you run manga_dl on your own
    PC and browse it there). It can't reach a phone that's just browsing
    to a server running elsewhere -- so this also returns `file_url`, a
    direct link to the raw .cbz, which the frontend uses to do its own
    client-side open (an Android `intent://` handoff straight to Kotatsu;
    see openChapterFile() in static/site.js) regardless of where the
    server happens to be running.
    """
    data = request.get_json(silent=True) or {}
    manga_url = (data.get("manga_url") or "").strip()
    position = data.get("position")
    title = (data.get("title") or "").strip()

    if not manga_url or not isinstance(position, int):
        return jsonify({"error": "manga_url and position are required"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard

    manga_dir, _ = _manga_dir_for(manga_url)
    cbz_path = os.path.join(manga_dir, chapter_filename(position, title))
    if not os.path.exists(cbz_path):
        return jsonify({"error": "that chapter hasn't been downloaded yet"}), 404

    meta = _read_manga_meta(manga_dir)
    read_positions = set(meta.get("read_positions", []))
    read_positions.add(position)
    _write_manga_meta(manga_dir, read_positions=sorted(read_positions))

    opened = False
    try:
        _open_chapter(cbz_path)
        opened = True
    except Exception as e:
        logger.warning("open-chapter: couldn't open %s server-side: %s", cbz_path, e)

    file_url = (
        f"/api/chapter-file?manga_url={quote(manga_url, safe='')}"
        f"&position={position}&title={quote(title, safe='')}"
    )
    return jsonify({
        "read": True, "opened": opened, "read_count": len(read_positions),
        "file_url": file_url,
    })


@app.route("/api/chapter-file")
def api_chapter_file():
    """
    Serves a downloaded chapter's raw .cbz bytes directly -- the
    counterpart clients use for a client-side open (see openChapterFile()
    in static/site.js): an Android `intent://` handoff points straight at
    this URL so Kotatsu (or Chrome's own download, as the intent's
    fallback) fetches it directly rather than going through the server's
    own subprocess-based _open_chapter, which only affects whatever
    machine the server itself is running on.
    """
    manga_url = request.args.get("manga_url", "").strip()
    position = request.args.get("position", "")
    title = request.args.get("title", "").strip()
    if not manga_url or not position.isdigit():
        return jsonify({"error": "manga_url and position are required"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard

    manga_dir, _ = _manga_dir_for(manga_url)
    fname = chapter_filename(int(position), title)
    cbz_path = os.path.join(manga_dir, fname)
    if not os.path.exists(cbz_path):
        return jsonify({"error": "that chapter hasn't been downloaded yet"}), 404
    return send_file(
        cbz_path, mimetype="application/vnd.comicbook+zip",
        as_attachment=False, download_name=fname,
    )


# ---------------------------------------------------------------------------
# In-app reader (/reader). Pages come from a downloaded .cbz on disk, or -- for
# a chapter that isn't downloaded -- straight from the source site through a
# small image proxy (many CDNs refuse a request without the chapter page as Referer).
# ---------------------------------------------------------------------------

_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp")
_IMAGE_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
               ".gif": "image/gif", ".avif": "image/avif", ".bmp": "image/bmp"}
_READER_PAGES_CACHE = {}          # cbz path -> (mtime, [entry names]); small, a reader opens one chapter at a time
_READER_REMOTE_MAX = 30 * 1024 * 1024


def _natural_key(text):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


def _reader_cbz_from(args):
    """
    The chapter file a reader request points at. Accepts the same two keys the rest of the app uses: slug+filename for a
    folder this app has no manga_url for, or manga_url+position+title for its own downloads.
    Returns (cbz_path, query_params_to_repeat, None), or (None, None, (response, status)).
    """
    slug = (args.get("slug") or "").strip()
    filename = (args.get("filename") or "").strip()
    if slug or filename:
        manga_dir, err = _resolve_slug_dir(slug)
        if err:
            return None, None, err
        bad = _local_filename_guard(filename)
        if bad:
            return None, None, bad
        path = os.path.join(manga_dir, filename)
        if not os.path.isfile(path):
            return None, None, (jsonify({"error": "that chapter file doesn't exist"}), 404)
        return path, {"slug": slug, "filename": filename}, None

    manga_url = (args.get("manga_url") or "").strip()
    position = str(args.get("position") or "")
    title = (args.get("title") or "").strip()
    if not manga_url or not position.isdigit():
        return None, None, (jsonify({"error": "manga_url and position (or slug and filename) are required"}), 400)
    guard = _check_allowed(manga_url)
    if guard:
        return None, None, guard
    manga_dir, _ = _manga_dir_for(manga_url)
    path = os.path.join(manga_dir, chapter_filename(int(position), title))
    if not os.path.isfile(path):
        return None, None, (jsonify({"error": "that chapter hasn't been downloaded yet"}), 404)
    return path, {"manga_url": manga_url, "position": position, "title": title}, None


def _reader_cbz_pages(path):
    """Image entries of a .cbz in reading order (natural sort, so 2.jpg comes before 10.jpg)."""
    mtime = os.path.getmtime(path)
    cached = _READER_PAGES_CACHE.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    import zipfile
    with zipfile.ZipFile(path) as zf:
        entries = [
            n for n in zf.namelist()
            if not n.endswith("/") and "__MACOSX" not in n and not os.path.basename(n).startswith(".")
        ]
        names = [n for n in entries if os.path.splitext(n)[1].lower() in _IMAGE_EXTS]
        if not names:
            # Archives made by other apps (Kotatsu, ...) can name their pages without an image extension: go by the bytes.
            for n in entries:
                if os.path.splitext(n)[1].lower() in (".json", ".xml", ".txt", ".nfo", ".db", ".html", ".htm"):
                    continue
                try:
                    with zf.open(n) as fh:
                        if _sniff_image_type(fh.read(12)):
                            names.append(n)
                except Exception:
                    continue
    names.sort(key=_natural_key)
    if len(_READER_PAGES_CACHE) > 8:
        _READER_PAGES_CACHE.clear()
    _READER_PAGES_CACHE[path] = (mtime, names)
    return names


def _sniff_image_type(content, ctype=""):
    """Some CDNs label images text/plain or octet-stream: go by the bytes."""
    ctype = (ctype or "").split(";")[0].strip().lower()
    if ctype.startswith("image/"):
        return ctype
    head = content[:12]
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"GIF8":
        return "image/gif"
    if head[4:8] == b"ftyp":
        return "image/avif"
    return ""


@app.route("/reader")
def reader_page():
    """The reader -- static shell; everything it shows comes from /api/reader/* and its own query params."""
    return send_from_directory(app.static_folder, "reader.html")


@app.route("/api/reader/chapter")
def api_reader_chapter():
    """
    The page list of one chapter, as URLs the reader can put straight into <img>.
    Downloaded chapter (slug+filename, or manga_url+position+title with the file on disk) -> pages out of the .cbz.
    Otherwise, with site+chapter_url -> the site's own image list, each page behind /api/reader/remote.
    """
    from urllib.parse import urlencode
    path, repeat, err = _reader_cbz_from(request.args)
    if path:
        try:
            names = _reader_cbz_pages(path)
        except Exception as e:
            logger.warning("reader: couldn't open %s: %s", path, e)
            return jsonify({"error": f"couldn't open this chapter file: {e}"}), 500
        if not names:
            return jsonify({"error": "no images inside this chapter file"}), 404
        pages = [f"/api/reader/page?{urlencode({**repeat, 'i': i})}" for i in range(len(names))]
        return jsonify({"mode": "local", "count": len(pages), "pages": pages})

    site_id = (request.args.get("site") or "").strip()
    chapter_url = (request.args.get("chapter_url") or "").strip()
    site = SITES_BY_ID.get(site_id)
    if not (site and chapter_url):
        return err or (jsonify({"error": "nothing to read: not downloaded, and no site/chapter_url given"}), 400)
    guard = _check_allowed(chapter_url)
    if guard:
        return guard
    try:
        image_urls = site["chapter_images_fn"](chapter_url)
    except Exception as e:
        logger.warning("reader: chapter images failed site=%s url=%s: %s", site_id, chapter_url, e)
        return jsonify({"error": f"couldn't load this chapter from the site: {str(e)[:200]}"}), 502
    if not image_urls:
        return jsonify({"error": "no images found for this chapter"}), 502
    pages = []
    for u in image_urls:
        _remember_image(u)
        pages.append(f"/api/reader/remote?{urlencode({'url': u, 'ref': chapter_url})}")
    return jsonify({"mode": "online", "count": len(pages), "pages": pages})


@app.route("/api/reader/page")
def api_reader_page():
    """One image out of a downloaded chapter: ?i=<index into the natural-sorted image list> plus the chapter's own keys."""
    i = request.args.get("i", "")
    if not i.isdigit():
        return jsonify({"error": "i is required"}), 400
    path, _, err = _reader_cbz_from(request.args)
    if err:
        return err
    try:
        names = _reader_cbz_pages(path)
        idx = int(i)
        if idx >= len(names):
            return jsonify({"error": "no such page"}), 404
        import zipfile
        with zipfile.ZipFile(path) as zf:
            data = zf.read(names[idx])
    except Exception as e:
        return jsonify({"error": str(e)[:200]}), 500
    mime = _IMAGE_MIME.get(os.path.splitext(names[idx])[1].lower()) or _sniff_image_type(data) or "application/octet-stream"
    return Response(data, content_type=mime, headers={"Cache-Control": "private, max-age=3600"})


@app.route("/api/reader/remote")
def api_reader_remote():
    """
    A page of a chapter that isn't downloaded. Only URLs this server itself handed out through /api/reader/chapter
    (or found on site pages) are fetched, with the chapter page as Referer -- so this is not an open proxy.
    """
    url = (request.args.get("url") or "").strip()
    ref = (request.args.get("ref") or "").strip()
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return jsonify({"error": "bad url"}), 400
    if url not in _PROXY_URLS:
        return jsonify({"error": "image not allowed"}), 400
    if ref:
        guard = _check_allowed(ref)
        if guard:
            return guard
    headers = dict(getattr(common, "HEADERS", {}) or {})
    headers["Referer"] = ref or f"{parts.scheme}://{parts.hostname}/"
    try:
        r = requests.get(url, headers=headers, timeout=30)
    except Exception as e:
        return jsonify({"error": str(e)[:120]}), 502
    ctype = _sniff_image_type(r.content, r.headers.get("Content-Type"))
    if r.status_code != 200 or not ctype or len(r.content) > _READER_REMOTE_MAX:
        return jsonify({"error": f"upstream {r.status_code}"}), 502
    return Response(r.content, content_type=ctype, headers={"Cache-Control": "private, max-age=3600"})


@app.route("/api/reader/mark-read", methods=["POST"])
def api_reader_mark_read():
    """Marks a chapter read (never un-marks it -- reaching the last page twice must not flip it back)."""
    data = request.get_json(silent=True) or {}
    slug = (data.get("slug") or "").strip()
    if slug:
        filename = (data.get("filename") or "").strip()
        manga_dir, err = _resolve_slug_dir(slug)
        if err:
            return err
        bad = _local_filename_guard(filename)
        if bad:
            return bad
        meta = _read_manga_meta(manga_dir)
        names = set(meta.get("read_filenames", []))
        names.add(filename)
        _write_manga_meta(manga_dir, read_filenames=sorted(names))
        return jsonify({"read": True, "read_count": len(names)})

    manga_url = (data.get("manga_url") or "").strip()
    position = data.get("position")
    if not manga_url or not isinstance(position, int):
        return jsonify({"error": "manga_url and position are required"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard
    manga_dir, _ = _manga_dir_for(manga_url)
    meta = _read_manga_meta(manga_dir)
    positions = set(meta.get("read_positions", []))
    positions.add(position)
    _write_manga_meta(manga_dir, read_positions=sorted(positions))
    return jsonify({"read": True, "read_count": len(positions)})


@app.route("/api/favorites")
def api_favorites():
    """Full favorites list, newest-starred first -- powers /favorites and
    the manga page's own "is this already favorited" check on load."""
    entries = _read_favorites()
    entries.sort(key=lambda e: e.get("added_at", 0), reverse=True)
    return jsonify({"entries": entries})


@app.route("/api/favorites/toggle", methods=["POST"])
def api_favorites_toggle():
    """
    Adds or removes a manga from the favorites list, keyed by (site,
    manga_url) -- NOT by download state, so a manga can be favorited
    before it's ever downloaded (the whole point vs. the read/downloaded
    tracking above, which only exists once a folder does). title/
    thumbnail are only used the first time a manga is favorited (so the
    list has something to show); an existing entry's saved copies aren't
    overwritten by a later toggle-off/on with stale values.
    """
    data = request.get_json(silent=True) or {}
    site = (data.get("site") or "").strip()
    manga_url = (data.get("manga_url") or "").strip()
    title = (data.get("title") or "").strip()
    thumbnail = (data.get("thumbnail") or "").strip()
    if not manga_url:
        return jsonify({"error": "manga_url is required"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard

    key = _favorite_key(site, manga_url)
    entries = _read_favorites()
    existing_idx = next((i for i, e in enumerate(entries) if _favorite_key(e.get("site", ""), e.get("manga_url", "")) == key), None)

    if existing_idx is not None:
        entries.pop(existing_idx)
        _write_favorites(entries)
        return jsonify({"favorited": False})

    entries.append({
        "site": site, "manga_url": manga_url,
        "title": title or "(untitled)", "thumbnail": thumbnail,
        "added_at": time.time(),
    })
    _write_favorites(entries)
    return jsonify({"favorited": True})


@app.route("/api/favorites/check")
def api_favorites_check():
    """Cheap single-entry lookup for the manga page's initial paint, so it
    doesn't have to fetch and scan the entire favorites list just to draw
    one button's state."""
    site = request.args.get("site", "").strip()
    manga_url = request.args.get("manga_url", "").strip()
    if not manga_url:
        return jsonify({"error": "manga_url is required"}), 400
    key = _favorite_key(site, manga_url)
    favorited = any(
        _favorite_key(e.get("site", ""), e.get("manga_url", "")) == key
        for e in _read_favorites()
    )
    return jsonify({"favorited": favorited})


@app.route("/api/cover")
def api_cover():
    """
    Serves a manga's locally cached cover image (see
    common.cache_cover_image), if one exists on disk. This is what lets
    the Downloads library and manga page show a real thumbnail fully
    offline, instead of depending on the source site's own image URL
    still being reachable.

    404 (not a hard error) when nothing's cached yet -- expected for a
    manga downloaded before this feature existed, until its page has been
    opened once more (see the backfill in /api/chapters), or one whose
    thumbnail never resolved. The frontend treats this the same as any
    other missing-image case: fall back to the remote thumbnail URL, then
    the colored-initial tile, same layered fallback as everywhere else in
    this app.
    """
    manga_url = request.args.get("url", "").strip()
    if not manga_url:
        return jsonify({"error": "missing url param"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard

    manga_dir, _ = _manga_dir_for(manga_url)
    cover_path = find_cached_cover(manga_dir)
    if not cover_path:
        return jsonify({"error": "no cached cover"}), 404
    return send_from_directory(os.path.dirname(cover_path), os.path.basename(cover_path))


@app.route("/api/cover-by-slug")
def api_cover_by_slug():
    """
    Same as /api/cover, but keyed by a manga's folder name (its "slug")
    instead of its source manga_url. This is what makes covers show up
    for manga folders this app never downloaded itself -- e.g. a manga
    folder copied in from a Kotatsu backup (.cbz chapter files sitting
    alongside a cover.jpg, no _meta.json, no known manga_url at all).
    /api/cover can't look those up (it needs a manga_url to derive the
    folder), but the Downloads library already knows every folder's name
    from its own disk scan (/api/downloads' `slug` field), so this route
    lets it fetch the cover for ANY folder on disk, tracked or not.

    Pure disk lookup, no network, no site involved. `slug` is validated
    to be a single, existing folder name directly under the storage root
    -- it can never contain a path separator or "..", so this can't be
    used to read a cover image from anywhere outside the downloads
    folder.
    """
    slug = request.args.get("slug", "").strip()
    manga_dir, err = _resolve_slug_dir(slug)
    if err:
        return err

    cover_path = find_cached_cover(manga_dir) or _local_cover_path(manga_dir)
    if not cover_path:
        return jsonify({"error": "no cached cover"}), 404
    return send_from_directory(os.path.dirname(cover_path), os.path.basename(cover_path))


LOCAL_COVER_CACHE_DIR = os.path.join(CONFIG_DIR, "local_covers")


def _local_cover_path(manga_dir):
    """A cover for a folder that has none: the first page of its first chapter, pulled out of the .cbz once and kept in the app's own
    cache folder (never written into the library, which may be read-only). Returns the cached image path, or None."""
    import hashlib, zipfile
    try:
        cbz = sorted((f for f in os.listdir(manga_dir) if f.lower().endswith(".cbz")), key=_natural_key)
        if not cbz:
            return None
        src = os.path.join(manga_dir, cbz[0])
        stamp = f"{os.path.abspath(manga_dir)}|{cbz[0]}|{int(os.path.getmtime(src))}"
        key = hashlib.sha1(stamp.encode("utf-8", "replace")).hexdigest()[:20]
        os.makedirs(LOCAL_COVER_CACHE_DIR, exist_ok=True)
        for ext in (".jpg", ".png", ".webp", ".gif", ".jpeg"):
            hit = os.path.join(LOCAL_COVER_CACHE_DIR, key + ext)
            if os.path.isfile(hit):
                return hit
        pages = _reader_cbz_pages(src)
        for name in pages[:3]:
            try:
                with zipfile.ZipFile(src) as zf:
                    data = zf.read(name)
            except Exception:
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
                ext = ".jpg"
            out = os.path.join(LOCAL_COVER_CACHE_DIR, key + ext)
            with open(out, "wb") as f:
                f.write(data)
            return out
    except Exception as e:
        logger.warning("local cover for %s failed: %s", manga_dir, e)
    return None


@app.route("/api/manga/local-status")
def api_manga_local_status():
    """
    Pure disk-scan, no network -- returns whatever this app already knows
    about a manga from previous downloads: cover/title, how many chapters
    are on disk, total size, read count, and the LAST KNOWN total chapter
    count (from the most recent time /api/chapters succeeded live).

    This is what powers offline use: the manga page calls this first (it
    always works, online or off) to paint something immediately, then
    separately tries the live /api/chapters call and upgrades the display
    if that succeeds. If it doesn't (no connection), whatever this
    endpoint returned just stays on screen instead of the page going blank
    or erroring.
    """
    manga_url = request.args.get("url", "").strip()
    if not manga_url:
        return jsonify({"error": "missing url param"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard

    manga_dir, _ = _manga_dir_for(manga_url)
    if not os.path.isdir(manga_dir):
        return jsonify({
            "exists": False, "downloaded_count": 0, "total_bytes": 0,
            "last_known_total": 0, "read_count": 0,
        })

    cbz_files = [f for f in os.listdir(manga_dir) if f.endswith(".cbz")]
    total_bytes = 0
    for f in cbz_files:
        try:
            total_bytes += os.path.getsize(os.path.join(manga_dir, f))
        except OSError:
            pass

    meta = _read_manga_meta(manga_dir)
    return jsonify({
        "exists": True,
        "downloaded_count": len(cbz_files),
        "total_bytes": total_bytes,
        "last_known_total": meta.get("last_known_total", 0),
        "read_count": len(meta.get("read_positions", [])),
        "manga_title": meta.get("manga_title", ""),
        "thumbnail": meta.get("thumbnail", ""),
    })


@app.route("/api/downloads")
def api_downloads():
    """
    Disk-only scan of the storage root -- this app has never kept a
    database, so "your library" IS whatever .cbz files currently exist on
    disk, reconstructed at request time. Works fully offline. Deliberately
    does NOT re-fetch each manga's live chapter count here (that would
    mean N site requests on every page load, one per downloaded manga,
    before the page could even render a list) -- it returns the fast,
    disk-only picture instantly, including each manga's LAST KNOWN total so
    the frontend can show a percentage right away even before (or without
    ever) confirming the live count; the frontend follows up per-row with
    /api/chapters to refresh that number when a connection is available.
    """
    _migrate_legacy_folders()

    entries = []
    downloads_dir = get_downloads_dir()
    for scan_root in get_storage_roots():
      if os.path.isdir(scan_root):
        # Every folder that holds .cbz files, however deep (Library/Author/Series/...), not just the root's direct children.
        for name, manga_dir, cbz_files in _iter_manga_dirs(scan_root):
            total_bytes = 0
            last_modified = 0.0
            for f in cbz_files:
                fpath = os.path.join(manga_dir, f)
                try:
                    stat = os.stat(fpath)
                    total_bytes += stat.st_size
                    last_modified = max(last_modified, stat.st_mtime)
                except OSError:
                    continue

            meta = _read_manga_meta(manga_dir)

            entries.append({
                "slug": name,
                "root": scan_root,
                "site": meta.get("site", ""),
                "manga_url": meta.get("manga_url", ""),
                "manga_title": meta.get("manga_title") or _fallback_title(name.rsplit("/", 1)[-1], meta.get("manga_url", "")),
                "thumbnail": meta.get("thumbnail", ""),
                "downloaded_count": len(cbz_files),
                "total_bytes": total_bytes,
                "last_known_total": meta.get("last_known_total", 0),
                "read_count": max(len(meta.get("read_positions", [])), len(meta.get("read_filenames", []) or [])),
                "last_modified": last_modified,
            })

    entries.sort(key=lambda e: e["last_modified"], reverse=True)
    return jsonify({"entries": entries, "storage_root": downloads_dir, "storage_roots": get_storage_roots()})


_CHAPTER_FILENAME_RE = re.compile(r"^(\d+)[_ ](.+)\.cbz$", re.IGNORECASE)


@app.route("/api/local-manga")
def api_local_manga():
    """
    Disk-only chapter list for a manga folder this app has no manga_url
    for -- a Kotatsu import, hand-copied, or anything else that never
    went through /api/download-chapter. Counterpart to /api/chapters, but
    keyed entirely by the folder's `slug` (no site, no network, ever).

    Each chapter's position/title is parsed back out of its filename: a
    "NNNN_title.cbz" file (this app's own convention -- see
    common.chapter_filename) sorts by that number and recovers a spaced-
    out title from it; a plain .cbz with no numeric prefix (as Kotatsu or
    a person might name one) is still listed, just ordered afterward,
    alphabetically, with its filename stem as the title.
    """
    slug = request.args.get("slug", "").strip()
    manga_dir, err = _resolve_slug_dir(slug)
    if err:
        return err
    if not os.path.isdir(manga_dir):
        return jsonify({"error": "no such manga folder"}), 404

    numbered = []
    unnumbered = []
    for fname in os.listdir(manga_dir):
        if not fname.lower().endswith(".cbz"):
            continue
        m = _CHAPTER_FILENAME_RE.match(fname)
        if m:
            title = m.group(2).replace("_", " ").strip()
            numbered.append((int(m.group(1)), title, fname))
        else:
            unnumbered.append((os.path.splitext(fname)[0], fname))

    numbered.sort(key=lambda t: t[0])
    unnumbered.sort(key=lambda t: t[0].lower())

    meta = _read_manga_meta(manga_dir)
    read_filenames = set(meta.get("read_filenames", []))
    # A series this app downloaded itself tracks read state by chapter position (read_positions); one it only found on
    # disk tracks it by file name. Honour both, so chapters read from the online page show as read here too.
    read_positions = set(meta.get("read_positions", []))

    chapters = []
    for position, (number, title, fname) in enumerate(numbered, start=1):
        chapters.append({
            "position": position, "title": title or f"Chapter {position}",
            "filename": fname, "read": fname in read_filenames or number in read_positions,
        })
    for offset, (title, fname) in enumerate(unnumbered, start=1):
        chapters.append({
            "position": len(numbered) + offset, "title": title,
            "filename": fname, "read": fname in read_filenames,
        })

    return jsonify({
        "manga_title": meta.get("manga_title") or _fallback_title(slug.rsplit("/", 1)[-1], ""),
        "chapters": chapters,
        "read_count": sum(1 for c in chapters if c["read"]),
    })


def _local_filename_guard(filename):
    if not filename or os.sep in filename or (os.altsep and os.altsep in filename) or not filename.lower().endswith(".cbz"):
        return jsonify({"error": "invalid filename"}), 400
    return None


@app.route("/api/local-toggle-read", methods=["POST"])
def api_local_toggle_read():
    """Slug-keyed counterpart to /api/toggle-read -- flips read/unread
    only, never opens the file. See that route's docstring for why this
    is split from opening."""
    data = request.get_json(silent=True) or {}
    slug = (data.get("slug") or "").strip()
    filename = (data.get("filename") or "").strip()

    manga_dir, err = _resolve_slug_dir(slug)
    if err:
        return err
    bad = _local_filename_guard(filename)
    if bad:
        return bad
    if not os.path.isfile(os.path.join(manga_dir, filename)):
        return jsonify({"error": "that chapter file doesn't exist"}), 404

    meta = _read_manga_meta(manga_dir)
    read_filenames = set(meta.get("read_filenames", []))
    if filename in read_filenames:
        read_filenames.discard(filename)
        is_read = False
    else:
        read_filenames.add(filename)
        is_read = True
    _write_manga_meta(manga_dir, read_filenames=sorted(read_filenames))
    return jsonify({"read": is_read, "read_count": len(read_filenames)})


@app.route("/api/local-open-chapter", methods=["POST"])
def api_local_open_chapter():
    """Slug-keyed counterpart to /api/open-chapter -- always marks read
    (never un-marks) and returns a file_url for the client's own
    open-handoff, same reasoning as /api/open-chapter's docstring."""
    data = request.get_json(silent=True) or {}
    slug = (data.get("slug") or "").strip()
    filename = (data.get("filename") or "").strip()

    manga_dir, err = _resolve_slug_dir(slug)
    if err:
        return err
    bad = _local_filename_guard(filename)
    if bad:
        return bad

    cbz_path = os.path.join(manga_dir, filename)
    if not os.path.isfile(cbz_path):
        return jsonify({"error": "that chapter file doesn't exist"}), 404

    meta = _read_manga_meta(manga_dir)
    read_filenames = set(meta.get("read_filenames", []))
    read_filenames.add(filename)
    _write_manga_meta(manga_dir, read_filenames=sorted(read_filenames))

    opened = False
    try:
        _open_chapter(cbz_path)
        opened = True
    except Exception as e:
        logger.warning("local-open-chapter: couldn't open %s server-side: %s", cbz_path, e)

    file_url = f"/api/local-chapter-file?slug={quote(slug, safe='')}&filename={quote(filename, safe='')}"
    return jsonify({
        "read": True, "opened": opened, "read_count": len(read_filenames),
        "file_url": file_url,
    })


@app.route("/api/local-chapter-file")
def api_local_chapter_file():
    """Slug-keyed counterpart to /api/chapter-file."""
    slug = request.args.get("slug", "").strip()
    filename = request.args.get("filename", "").strip()
    manga_dir, err = _resolve_slug_dir(slug)
    if err:
        return err
    bad = _local_filename_guard(filename)
    if bad:
        return bad
    cbz_path = os.path.join(manga_dir, filename)
    if not os.path.isfile(cbz_path):
        return jsonify({"error": "that chapter file doesn't exist"}), 404
    return send_file(
        cbz_path, mimetype="application/vnd.comicbook+zip",
        as_attachment=False, download_name=filename,
    )


# --------------------------------------------------------------------------
# Site icons (Explore page tiles) + the app's own favicon
# --------------------------------------------------------------------------
# The Explore page used to point each tile's <img> straight at Google's
# favicon service from the visitor's browser. That meant ~100 third-party
# requests per page load, third-party cookies set by Google, and a pile of
# 404s in the console for sites with no icon. Now the SERVER fetches each
# icon once (no cookies are kept), caches it on disk, and serves it from
# the same origin, so the browser only ever talks to this app.
ICON_CACHE_DIR = os.path.join(CONFIG_DIR, "icons")
ICON_MISS_TTL = 3 * 24 * 3600  # re-try a "no icon" site after 3 days
ICON_CACHE_CONTROL = "public, max-age=604800, immutable"  # 7 days


def _fetch_site_icon(domain):
    """Returns icon bytes, or None if the service has no icon for domain."""
    import requests as _requests  # local: only this route needs it
    try:
        r = _requests.get(
            "https://www.google.com/s2/favicons",
            params={"domain": domain, "sz": 64},
            timeout=6, allow_redirects=True,
        )
    except Exception as e:
        logger.debug("site-icon: fetch failed for %s: %s", domain, e)
        return None
    ctype = r.headers.get("Content-Type", "")
    if r.status_code == 200 and ctype.startswith("image/") and r.content:
        return r.content
    return None


@app.route("/api/site-icon")
def api_site_icon():
    """
    Same-origin, disk-cached favicon for one of OUR known sites.
    `domain` must be in ALLOWED_THUMBNAIL_DOMAINS (our own site catalog,
    never free-form), so this can't be used as an open fetch proxy.
    Returns 204 (not 404) when a site has no icon: the tile's <img> still
    fires onerror and falls back to the colored initial, but the browser
    doesn't log a failed-request error to the console for it.
    """
    domain = (request.args.get("domain") or "").strip().lower()
    if domain not in ALLOWED_THUMBNAIL_DOMAINS:
        return jsonify({"error": "domain not allowed"}), 400

    os.makedirs(ICON_CACHE_DIR, exist_ok=True)
    safe = re.sub(r"[^a-z0-9._-]", "_", domain)
    icon_path = os.path.join(ICON_CACHE_DIR, safe + ".png")
    miss_path = os.path.join(ICON_CACHE_DIR, safe + ".none")

    if os.path.isfile(icon_path):
        resp = send_file(icon_path, mimetype="image/png")
        resp.headers["Cache-Control"] = ICON_CACHE_CONTROL
        return resp

    if os.path.isfile(miss_path) and time.time() - os.path.getmtime(miss_path) < ICON_MISS_TTL:
        resp = app.response_class(status=204)
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    data = _fetch_site_icon(domain)
    try:
        if data:
            with open(icon_path, "wb") as f:
                f.write(data)
            if os.path.isfile(miss_path):
                os.remove(miss_path)
        else:
            with open(miss_path, "w") as f:
                f.write("")
    except OSError as e:
        logger.warning("site-icon: couldn't write cache for %s: %s", domain, e)

    if data:
        resp = app.response_class(data, mimetype="image/png")
        resp.headers["Cache-Control"] = ICON_CACHE_CONTROL
        return resp
    resp = app.response_class(status=204)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/favicon.ico")
def favicon_ico():
    """Browsers request /favicon.ico on their own; answer with the same SVG
    the pages link to (static/favicon.svg) instead of a 404."""
    resp = send_from_directory(app.static_folder, "favicon.svg", mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# Sites that only work for a logged-in visitor. They stay in the list (never deleted); their tile / badge says "Login required".
LOGIN_REQUIRED_SITES = {"huntersscanen"}


@app.route("/api/sites")
def api_sites():
    """
    Ordered list of sites, no search performed yet. The frontend fires
    searches in THIS order. Order = your pinned ranks (site_prefs.py) at their
    fixed slots, with everyone else sorted by persisted site health
    (site_health.py): proven first, never-tried in the middle, known-dead
    last. Hidden / permanently-removed sites are not listed at all.
    "auto" marks the sites a normal search should query right away; the
    frontend holds the rest behind a "search more sites" button. Pinned
    sites are always auto.
    """
    plan = site_prefs.build_plan(SITES, site_health.plan_search)
    return jsonify([
        {"id": s["id"], "name": s["name"], "color": s.get("color", "#4a4460"),
         "domain": s.get("domain"), "auto": auto, "pinned": pin,
         "login_required": s["id"] in LOGIN_REQUIRED_SITES}
        for s, auto, pin in plan
    ])


def _site_brief(s, status=None):
    return {"id": s["id"], "name": s["name"], "color": s.get("color", "#4a4460"),
            "domain": s.get("domain"), "status": status or "untried",
            "login_required": s["id"] in LOGIN_REQUIRED_SITES}


@app.route("/api/site-prefs")
def api_site_prefs():
    """Everything the Settings pages need: the full ranked list (with each
    site's real current rank, pin, and whether it's searched automatically)
    plus the hidden list."""
    statuses = site_health.get_all_statuses()
    plan = site_prefs.build_plan(SITES, site_health.plan_search)
    ranking = []
    for i, (s, auto, pin) in enumerate(plan, start=1):
        b = _site_brief(s, statuses.get(s["id"]))
        b.update({"rank": i, "auto": auto, "pinned": pin is not None})
        ranking.append(b)
    snap = site_prefs.snapshot()
    hidden = [_site_brief(SITES_BY_ID[i], statuses.get(i))
              for i in snap["hidden"] if i in SITES_BY_ID]
    return jsonify({
        "ranking": ranking,
        "hidden": hidden,
        "deleted_count": len(snap["deleted"]),
        "pin_count": sum(1 for r in ranking if r["pinned"]),
    })


@app.route("/api/site-health/reset", methods=["POST"])
def api_site_health_reset():
    """Wipes all stored site health (used by optimize_ranking.py before it re-measures every site)."""
    site_health.reset()
    return jsonify({"ok": True})


def _ids_from_request():
    data = request.get_json(silent=True) or {}
    ids = data.get("ids")
    if not isinstance(ids, list):
        return None
    return [str(i) for i in ids]


@app.route("/api/site-prefs/hide", methods=["POST"])
def api_site_hide():
    ids = _ids_from_request()
    if ids is None:
        return jsonify({"error": "ids (list) is required"}), 400
    n = site_prefs.hide(ids, set(SITES_BY_ID))
    logger.info("site-prefs: hid %d site(s)", n)
    return jsonify({"changed": n})


@app.route("/api/site-prefs/restore", methods=["POST"])
def api_site_restore():
    ids = _ids_from_request()
    if ids is None:
        return jsonify({"error": "ids (list) is required"}), 400
    n = site_prefs.restore(ids)
    logger.info("site-prefs: restored %d site(s)", n)
    return jsonify({"changed": n})


@app.route("/api/site-prefs/delete", methods=["POST"])
def api_site_delete():
    ids = _ids_from_request()
    if ids is None:
        return jsonify({"error": "ids (list) is required"}), 400
    n = site_prefs.delete_forever(ids)
    logger.info("site-prefs: permanently removed %d site(s)", n)
    return jsonify({"changed": n})


@app.route("/api/site-prefs/pin", methods=["POST"])
def api_site_pin():
    data = request.get_json(silent=True) or {}
    site_id = str(data.get("id") or "")
    visible_ids = [s["id"] for s in SITES if s["id"] not in site_prefs.inactive_ids()]
    ok, info = site_prefs.set_pin(site_id, data.get("rank"), set(visible_ids),
                                  replace=bool(data.get("replace")))
    if ok:
        return jsonify(info)
    if "conflict" in info:
        other = SITES_BY_ID.get(info["conflict"], {})
        return jsonify({"conflict": info["conflict"],
                        "conflict_name": other.get("name", info["conflict"])}), 409
    return jsonify(info), 400


@app.route("/api/site-prefs/move", methods=["POST"])
def api_site_move():
    """Drag-and-drop on Explore: pin one site at a new slot, pushing whatever held it down."""
    data = request.get_json(silent=True) or {}
    visible_ids = [s["id"] for s in SITES if s["id"] not in site_prefs.inactive_ids()]
    ok, info = site_prefs.move(str(data.get("id") or ""), data.get("rank"), set(visible_ids))
    return jsonify(info), (200 if ok else 400)


@app.route("/api/site-prefs/unpin", methods=["POST"])
def api_site_unpin():
    data = request.get_json(silent=True) or {}
    keep = data.get("keep", True) is not False
    if data.get("all"):
        return jsonify({"changed": site_prefs.unpin_all(keep=keep)})
    return jsonify({"changed": 1 if site_prefs.unpin(str(data.get("id") or ""), keep=keep) else 0})


@app.route("/settings/rankings")
def rankings_page():
    """Site ranking settings -- static shell."""
    return send_from_directory(app.static_folder, "rankings.html")


@app.route("/settings/removed-sites")
def removed_sites_page():
    """Removed (hidden) sites settings -- static shell."""
    return send_from_directory(app.static_folder, "removed-sites.html")


@app.route("/api/source/<site_id>/home")
def api_source_home(site_id):
    """
    A single source's own "latest" home feed, for the Explore per-source
    browse page. Distinct from /api/search/<site_id>: this has no query,
    it's whatever that site's own homepage/latest-updates listing shows.

    Three possible shapes back:
      - {"supported": false}                 -- home_fn not implemented for
                                                 this site yet (see e.g.
                                                 asurascans.get_home_listing)
      - {"supported": true, "results": [...]} -- success, may be empty
      - {"supported": true, "results": [], "error": "..."} -- fetch failed
    """
    site = SITES_BY_ID.get(site_id)
    if not site:
        return jsonify({"error": f"unknown site_id {site_id!r}"}), 404

    home_fn = site.get("home_fn")
    if not home_fn:
        return jsonify({"supported": False})

    page = request.args.get("page", "1")
    try:
        page = int(page)
    except ValueError:
        page = 1

    try:
        logger.info("home-listing request: site=%s page=%d", site_id, page)
        results = home_fn(page=page)
        for _r in results or []:
            _remember_image(_r.get("thumbnail") if isinstance(_r, dict) else None)
        if results is None:
            # get_home_listing() explicitly signals "not implemented yet"
            # this way for asurascans/hentai20 -- see their docstrings.
            return jsonify({"supported": False})
        body = {"supported": True, "results": results}
        if not results:                          # empty because of a Cloudflare check / connection problem? say so
            st = _net_state(site)
            if st:
                body.update(st)
        return jsonify(body)
    except Exception as e:
        logger.warning("home-listing failed: site=%s page=%d: %s", site_id, page, e)
        st = _net_state(site, e)
        return jsonify({"supported": True, "results": [], "error": str(e), **(st or {})})


def _search_with_policy(site, query, policy):
    """
    Runs one site's search under the title policy the page asked for:
    ?titles=direct|alt|custom (plus &n=<count> for custom) -- see
    search_policy.py. Left out, the policy is 'direct': the title exactly as
    typed, ONE request per site, no title lookup. The old ?alt_titles=1 still
    means 'alt'.

    The policy reaches smart_search() through a context variable
    (search_policy.use), so none of the site scrapers has to change its
    search_fn(query, session=None, promote_alt_titles=False) signature;
    smart_search() writes the titles it really searched into policy.titles,
    which the endpoints below send back to the page.
    """
    with search_policy.use(policy):
        results = site["search_fn"](query, promote_alt_titles=policy.promote)
    return _absolutize_results(site, results)


def _absolutize_results(site, results):
    """Some sites answer a search with /manga/slug (no host). Resolve those against the site's own domain right here, so every later step
    (chapter list, download) gets a full address of the right site."""
    host = _site_host(site)
    if not host or not isinstance(results, list):
        return results
    base = "https://" + host + "/"
    for r in results:
        if not isinstance(r, dict):
            continue
        for key in ("url", "thumbnail"):
            v = r.get(key)
            if isinstance(v, str) and v.startswith("/") and not v.startswith("//"):
                r[key] = base.rstrip("/") + v
    return results


@app.route("/api/source/<site_id>/search")
def api_source_search(site_id):
    """
    Same underlying search_fn as /api/search/<site_id> -- this endpoint
    exists separately so the Explore per-source page has its own stable
    URL shape (and error/empty semantics) independent of the cross-site
    search page, even though today it's the same function underneath.
    """
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "missing q param"}), 400

    site = SITES_BY_ID.get(site_id)
    if not site:
        return jsonify({"error": f"unknown site_id {site_id!r}"}), 404

    # ?titles=direct|alt|custom&n=.. -- how many titles this search tries.
    policy = search_policy.SearchPolicy.from_args(request.args)

    try:
        logger.info("scoped search request: site=%s q=%r titles=%s (%d)", site_id, query, policy.mode, policy.want)
        results = _search_with_policy(site, query, policy)
        for _r in results or []:
            _remember_image(_r.get("thumbnail") if isinstance(_r, dict) else None)
        body = {"site_id": site_id, "results": results, "titles": policy.titles}
        if not results:                          # a swallowed Cloudflare / connection error inside a scraper looks like "empty": say what really happened
            st = _net_state(site)
            if st:
                body.update(st)
        return jsonify(body)
    except Exception as e:
        logger.warning("scoped search failed: site=%s q=%r: %s", site_id, query, e)
        st = _net_state(site, e)
        return jsonify({"site_id": site_id, "results": [], "error": str(e), **(st or {})})


@app.route("/api/search/<site_id>")
def api_search(site_id):
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "missing q param"}), 400

    site = SITES_BY_ID.get(site_id)
    if not site:
        return jsonify({"error": f"unknown site_id {site_id!r}"}), 404

    # ?titles=direct|alt|custom&n=.. -- how many titles this search tries
    # (see _search_with_policy and search_policy.py).
    policy = search_policy.SearchPolicy.from_args(request.args)

    try:
        logger.info("search request: site=%s q=%r titles=%s (%d)", site_id, query, policy.mode, policy.want)
        _t0 = time.monotonic()
        results = _search_with_policy(site, query, policy)
        _search_ms = (time.monotonic() - _t0) * 1000.0
        # Breaking down how many results actually came back WITH a title
        # and/or an inline thumbnail (vs. a bare url) is what makes it
        # possible to tell "this site is fully broken" apart from "this
        # site works but its markup only ever gives us titles, no covers"
        # from the log alone -- see module docstring / handoff notes.
        with_title = sum(1 for r in results if (r.get("title") or "").strip())
        with_thumb = sum(1 for r in results if r.get("thumbnail"))
        for r in results:
            _remember_image(r.get("thumbnail"))
        logger.info(
            "search result: site=%s q=%r -> %d result(s) (%d with title, %d with inline thumbnail)",
            site_id, query, len(results), with_title, with_thumb,
        )
        # Only the hand-verified sites record here; Kotatsu-imported ones
        # record their own precise outcome inside method_resolve (which never
        # raises, so a dead site would look merely "empty" from here).
        if site.get("verified", True):
            site_health.record_outcome(site_id, "ok" if results else "empty")
            if results or not _net_state(site):   # a swallowed captcha/connection error isn't a real speed sample
                site_health.record_search_latency(site_id, _search_ms)
            _st_now = _net_state(site) if not results else None
            site_health.record_net_state(site_id, bool(_st_now and _st_now["state"] in ("captcha", "blocked")) or site_id in LOGIN_REQUIRED_SITES)
        body = {"site_id": site_id, "results": results, "titles": policy.titles}
        if not results:                          # a swallowed Cloudflare / connection error inside a scraper looks like "empty": say what really happened
            st = _net_state(site)
            if st:
                body.update(st)
        return jsonify(body)
    except Exception as e:
        logger.warning("search failed: site=%s q=%r: %s", site_id, query, e)
        st = _net_state(site, e)
        # A site that only needs a captcha solved is not a broken site: do not let it sink in the rankings.
        if site.get("verified", True) and not (st and st["state"] in ("captcha", "blocked")):
            site_health.record_outcome(site_id, "broken")
        elif site.get("verified", True):
            site_health.record_net_state(site_id, True)
        # A single site failing (site down, markup changed, etc.) shouldn't
        # be a 500 the frontend has to guess about -- report it as an empty,
        # explicitly-errored result so that site's row can show "unavailable"
        # instead of hanging or throwing in the UI.
        return jsonify({"site_id": site_id, "results": [], "error": str(e), **(st or {})})


def _site_host(site):
    return netguard.host_of(site.get("domain") or site.get("base") or site.get("url") or "")


def _plain_origin(url, site):
    """The page to open for a Cloudflare check is the site's plain domain (https://host/), never the endpoint that failed
    (e.g. /wp-admin/admin-ajax.php, which just shows "0" in a browser)."""
    from urllib.parse import urlsplit
    sp = urlsplit(url or "")
    if sp.scheme in ("http", "https") and sp.netloc:
        return f"{sp.scheme}://{sp.netloc}/"
    return "https://" + _site_host(site) + "/"


def _solve_url(url, site):
    """The page the solve window opens. Normally the plain domain, but some Cloudflare setups challenge only certain paths (manhwa-raw:
    the home page and search pass with a cookie, the /manga/<series>/ pages still ask for a check). Then the window must open the page that
    was actually challenged, or the cookie it earns never covers it. A failed ajax/ or wp-admin endpoint is mapped back to its series page."""
    from urllib.parse import urlsplit
    sp = urlsplit(url or "")
    if sp.scheme not in ("http", "https") or not sp.netloc:
        return _plain_origin(url, site)
    path = sp.path or "/"
    if "wp-admin" in path or "wp-json" in path:
        return _plain_origin(url, site)
    if "/ajax/" in path:
        path = path.split("/ajax/")[0] + "/"
    return f"{sp.scheme}://{sp.netloc}{path}"


def _net_state(site, exc=None):
    """{"state": "captcha"|"blocked"|"unreachable", "solve": bool, "url": ...} when the site's last request ran into Cloudflare or could
    not be reached, else None. exc is the exception being reported, if any."""
    state = getattr(exc, "state", None) if isinstance(exc, netguard.SiteError) else None
    url = getattr(exc, "url", None)
    if not state:
        h = _site_host(site)
        cur = netguard.state_of(h) if h else None
        if not cur or cur["state"] == netguard.OK:
            return None
        state, url = cur["state"], cur.get("url")
    if isinstance(exc, requests.ConnectionError) and not state:
        state = netguard.UNREACHABLE
    return {"state": state, "solve": state == netguard.CAPTCHA, "solve_url": _plain_origin(url, site)}


@app.route("/api/site_states")
def api_site_states():
    """Per-site network state, for the tiles: {site_id: {"state", "solve", "t"}} for every site that last failed on Cloudflare / connection."""
    by_host = netguard.states()
    out = {}
    for sid, site in SITES_BY_ID.items():
        cur = by_host.get(_site_host(site))
        if cur and cur["state"] != netguard.OK:
            out[sid] = {"state": cur["state"], "solve": cur["state"] == netguard.CAPTCHA, "t": cur["t"]}
    return jsonify(out)


_SOLVE_STAGE = {}      # site_id -> "silent" | "window" while /api/solve/<site_id> runs (polled by the UI through /api/solve/<site_id>/status)


@app.route("/api/solve/<site_id>", methods=["POST"])
def api_solve(site_id):
    """Open the in-app solve window on a site, wait for its Cloudflare cookie, keep it (netguard) and report. Blocks until done (<= ~4 min)."""
    site = SITES_BY_ID.get(site_id)
    if not site:
        return jsonify({"ok": False, "message": f"unknown site_id {site_id!r}"}), 404
    host = _site_host(site)
    cur = netguard.state_of(host) or {}
    url = _solve_url(cur.get("url"), site)
    if "MangaDLApp" in request.headers.get("User-Agent", ""):
        # Android app: its native screen opens the page, earns the cookie and reports to /api/solve_result.
        return jsonify({"ok": False, "native": True, "open_url": url})
    if _is_phone_request() or request.remote_addr not in ("127.0.0.1", "::1"):
        # The in-app solve window opens on the machine the server runs on, which is useless to someone holding a phone.
        # Hand the page back instead: the phone opens it, the person ticks the check there, then taps Verify to re-test the site.
        return jsonify({
            "ok": False, "phone": True, "open_url": url,
            "message": "Open the site, tick the check there, then come back and tap Verify.",
        })
    import tempfile
    here = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(here, "solve_window.py")
    if getattr(sys, "frozen", False) or not os.path.exists(script):
        import webbrowser
        webbrowser.open(url)
        return jsonify({"ok": False, "message": "The in-app window isn't available in this build; the site opened in your browser instead."})
    fd, result = tempfile.mkstemp(suffix=".json", prefix="solve_")
    os.close(fd)
    os.remove(result)
    try:
        def run(*mode):
            if os.path.exists(result):
                os.remove(result)
            p = subprocess.run([sys.executable, script, url, result, *mode], timeout=300, capture_output=True, text=True)
            d = {}
            if os.path.exists(result):
                with open(result, encoding="utf-8") as f:
                    d = json.load(f)
            return p, d
        want_window = (request.args.get("mode") or "") == "window"   # "Open window" button: skip the hidden attempt
        data = {}
        if not want_window:
            _SOLVE_STAGE[site_id] = "silent"
            proc, data = run("silent")             # like Kotatsu: first try to pass the check in a hidden browser (~25 s) ...
        if not data.get("ok"):
            _SOLVE_STAGE[site_id] = "window"       # ... and only then show the window so the person can tick the box
            proc, data = run()
        if data.get("ok") and netguard.save_clearance(url, data.get("cookies") or [], data.get("ua") or ""):
            logger.info("solve: kept clearance for %s (%d cookies)", host, len(data.get("cookies") or []))
            return jsonify({"ok": True, "silent": _SOLVE_STAGE.get(site_id) == "silent"})
        return jsonify({"ok": False, "message": data.get("message") or (proc.stderr or "")[-200:] or "The check wasn't solved."})
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "message": "The check wasn't solved in time."})
    finally:
        _SOLVE_STAGE.pop(site_id, None)
        try:
            os.remove(result)
        except OSError:
            pass


@app.route("/api/solve_result", methods=["POST"])
def api_solve_result():
    """Android app only: the native solve screen posts the cookies it earned (+ its User-Agent). Loopback callers only."""
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify({"ok": False}), 403
    d = request.get_json(silent=True) or {}
    ok = netguard.save_clearance(d.get("url") or "", d.get("cookies") or [], d.get("ua") or "")
    return jsonify({"ok": bool(ok)}), (200 if ok else 400)


@app.route("/api/solve/<site_id>/status")
def api_solve_status(site_id):
    """Where a running solve is: "silent" (hidden background attempt, no window yet), "window" (the window is open, waiting for the person) or "" (not running)."""
    return jsonify({"stage": _SOLVE_STAGE.get(site_id, "")})


def _is_phone_request():
    """True when the request comes from a phone browser (Android / iOS user agent) -- whether the server is on the PC or on the phone itself."""
    ua = request.headers.get("User-Agent", "")
    return bool(re.search(r"Android|iPhone|iPad|iPod|Mobile", ua, re.I))


@app.route("/verify")
def verify_page():
    """Site check page: every source with a one-tap "Verify" (works on a phone) -- static shell."""
    return send_from_directory(app.static_folder, "verify.html")


def _verify_probe(site_id, query):
    """
    Probe one site end to end: a search, then the chapter list of the first result. Nothing is downloaded or saved.
    Returns {"ok", "status", "search": {count, ms}, "chapters": {count, ms}, "message", "solve_url"}.
    status: ok | search_empty | no_chapters | captcha | blocked | unreachable | error
    """
    site = SITES_BY_ID.get(site_id)
    if not site:
        return {"ok": False, "site_id": site_id, "status": "error", "message": f"unknown site_id {site_id!r}"}
    out = {"ok": False, "site_id": site_id, "status": "error", "search": None, "chapters": None, "message": ""}

    def net_fail(exc=None):
        st = _net_state(site, exc)
        if not st:
            return False
        out["status"] = st["state"]
        out["solve_url"] = st.get("solve_url")
        out["message"] = {
            "captcha": "The site wants a Cloudflare check solved.",
            "blocked": "The site refused the request.",
            "unreachable": "The site couldn't be reached.",
        }.get(st["state"], "Network problem.")
        return True

    try:
        t0 = time.time()
        policy = search_policy.SearchPolicy.from_args({"titles": "direct"})
        results = _search_with_policy(site, query, policy)
        if not results and query == "love":          # a single try can miss: many sites also refuse short words ("Search term is too short")
            results = _search_with_policy(site, "girl", policy)
        out["search"] = {"count": len(results), "ms": int((time.time() - t0) * 1000)}
    except Exception as e:
        if not net_fail(e):
            out["message"] = str(e)[:200]
        return out
    if not results:
        if not net_fail():
            out["status"] = "search_empty"
            out["message"] = "Search returned nothing for this word."
        return out

    candidates = [r for r in results if r.get("url")][:8]
    if not candidates:
        out["status"] = "search_empty"
        out["message"] = "Search results had no links."
        return out
    chapters, first = [], candidates[0]
    # A site's first hit can be a dead or locked series: try up to three before calling the chapter list empty.
    for cand in candidates:
        try:
            t1 = time.time()
            chapters = site["chapter_list_fn"](cand["url"]) or []
            out["chapters"] = {"count": len(chapters), "ms": int((time.time() - t1) * 1000), "sample": cand.get("title", "")}
        except Exception as e:
            if not net_fail(e):
                out["status"] = "error"
                out["message"] = str(e)[:200]
            return out
        if chapters:
            break
    if not chapters:
        if not net_fail():
            out["status"] = "no_chapters"
            out["message"] = "Search works but the chapter list came back empty."
        return out
    out["ok"] = True
    out["status"] = "ok"
    out["message"] = "Search and chapter list work."
    return out


_VERIFY_TIMEOUT_S = 240       # patient: sites behind slow pages / Cloudflare delays need time before being called failed


@app.route("/api/verify/<site_id>")
def api_verify(site_id):
    """Run _verify_probe but never hold a phone waiting forever: a site stuck behind a check can hang for minutes."""
    import concurrent.futures
    query = (request.args.get("q") or "love").strip() or "love"
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    fut = pool.submit(_verify_probe, site_id, query)
    try:
        out = fut.result(timeout=_VERIFY_TIMEOUT_S)
    except concurrent.futures.TimeoutError:
        out = {"ok": False, "site_id": site_id, "status": "error", "search": None, "chapters": None,
               "message": "Took too long. It may be waiting for a Cloudflare check; open the site, tick it, then test again."}
        st = _net_state(SITES_BY_ID[site_id]) if site_id in SITES_BY_ID else None
        if st:
            out["solve_url"] = st.get("solve_url")
    finally:
        pool.shutdown(wait=False)
    code = 404 if out.get("message", "").startswith("unknown site_id") else 200
    return jsonify(out), code


def _cache_cover_with_fallback(manga_dir, manga_url, thumbnail):
    """
    Cache a manga's cover image, resolving it server-side via og:image when
    the caller didn't supply one (or supplied one from a disallowed domain).

    This exists because the client-side thumbnail used to be populated by a
    lazy async fetch that had to resolve BEFORE the user tapped download --
    on a slow/mobile connection that race was frequently lost, so the cover
    silently never got cached. Resolving it here removes the dependency on
    client-side timing entirely: whatever the client sends is used if valid,
    otherwise we look the cover up ourselves the same way /api/thumbnail
    does, using manga_url (which is already validated by the caller).
    """
    thumb = thumbnail if thumbnail and _check_allowed(thumbnail) is None else None
    if not thumb and manga_url:
        try:
            thumb = common.get_og_image(manga_url)
        except Exception as e:
            logger.debug("cover fallback lookup failed for %s: %s", manga_url, e)
            thumb = None
    if thumb:
        cache_cover_image(manga_dir, thumb)
    else:
        logger.debug("no usable thumbnail (client or fallback) for manga_url=%s", manga_url)


# Cover images the server itself found on site pages (og:image / search-result thumbnails). /api/img only serves these or images on one of
# our own site domains, so it is not an open "fetch any URL" proxy.
_PROXY_URLS = set()
_PROXY_URLS_MAX = 20000


def _remember_image(url):
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        if len(_PROXY_URLS) >= _PROXY_URLS_MAX:
            _PROXY_URLS.clear()
        _PROXY_URLS.add(url)


@app.route("/api/img")
def api_img():
    """
    Server-side cover fetch for sites whose images the browser cannot load itself (Cloudflare-protected image hosts, hotlink checks): the
    browser asks us, and we fetch with the site's saved clearance (netguard) and its own Referer. The frontend only uses this after a
    direct load failed, see the delegated 'error' listener in app.js / source.js.
    """
    url = request.args.get("url", "").strip()
    parts = urlparse(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host:
        return jsonify({"error": "bad url"}), 400
    own = host in ALLOWED_THUMBNAIL_DOMAINS or any(host.endswith("." + d) for d in ALLOWED_THUMBNAIL_DOMAINS)
    if url not in _PROXY_URLS and not own:
        return jsonify({"error": f"image not allowed: {host!r}"}), 400
    try:
        r = requests.get(url, headers={"Referer": f"{parts.scheme}://{host}/"}, timeout=25)
    except Exception as e:
        return jsonify({"error": str(e)[:120]}), 502
    ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if not ctype.startswith("image/"):                       # some CDNs label images text/plain or octet-stream: go by the bytes
        head = r.content[:12]
        if head[:3] == b"\xff\xd8\xff":
            ctype = "image/jpeg"
        elif head[:8] == b"\x89PNG\r\n\x1a\n":
            ctype = "image/png"
        elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            ctype = "image/webp"
        elif head[:4] == b"GIF8":
            ctype = "image/gif"
    if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) > 15 * 1024 * 1024:
        return jsonify({"error": f"upstream {r.status_code} {ctype}"}), 502
    return Response(r.content, content_type=ctype, headers={"Cache-Control": "private, max-age=86400"})


@app.route("/api/thumbnail")
def api_thumbnail():
    """
    Lazy, per-result thumbnail fallback: fetches one manga page and returns
    its og:image. Called by the frontend only for a card that's actually
    been rendered into the DOM (i.e. as the horizontal batch-reveal happens),
    and only when the search response didn't already supply a thumbnail --
    never pre-fetched for the whole uncapped result list up front.

    `url` is restricted to our own known site domains (ALLOWED_THUMBNAIL_
    DOMAINS) -- without that check this would be an open "fetch any URL and
    return content from it" endpoint, since `url` is otherwise fully
    caller-supplied.
    """
    url = request.args.get("url", "").strip()
    if not url:
        return jsonify({"error": "missing url param"}), 400

    guard = _check_allowed(url)
    if guard:
        return guard

    try:
        t0 = time.monotonic()
        thumbnail = common.get_og_image(url)
        elapsed_ms = (time.monotonic() - t0) * 1000
        if thumbnail:
            _remember_image(thumbnail)
            logger.info("thumbnail fallback: found for %s (%.0fms)", url, elapsed_ms)
            # Speed tie-breaker for site_health; only on a successful fetch.
            _tid = _site_id_for_host(urlparse(url).hostname or "")
            if _tid:
                site_health.record_thumbnail_latency(_tid, elapsed_ms)
        else:
            logger.info("thumbnail fallback: no og:image found for %s", url)
        return jsonify({"url": url, "thumbnail": thumbnail})
    except Exception as e:
        logger.warning("thumbnail fetch failed for %r: %s", url, e)
        return jsonify({"url": url, "thumbnail": None, "error": str(e)})


@app.route("/api/chapters")
def api_chapters():
    """
    Chapter list for one manga, oldest -> newest (whatever the site
    module's chapter_list_fn returns), each annotated with its 1-based
    `position` in that list and whether it's already downloaded (checked
    by position, not title -- see common.chapter_filename). `url` is
    caller-supplied, so it goes through the same domain allowlist as
    /api/thumbnail.

    On success this also refreshes the manga's cached `last_known_total`
    (used by the offline-friendly /api/manga/local-status and
    /api/downloads endpoints) -- title/thumbnail are optional here and,
    when supplied, keep the sidecar meta fresh the same way the download
    endpoints do.
    """
    site_id = request.args.get("site", "")
    manga_url = request.args.get("url", "").strip()
    manga_title = request.args.get("title", "").strip()
    thumbnail = request.args.get("thumbnail", "").strip()

    site = SITES_BY_ID.get(site_id)
    if not site:
        return _chapters_failure(manga_url, f"unknown site_id {site_id!r}", 404)
    if not manga_url:
        return jsonify({"error": "missing url param"}), 400

    guard = _check_allowed(manga_url)
    if guard:
        # The source isn't one this build can fetch from -- but chapters already on disk can still be read.
        if _local_slug_if_downloaded(manga_url):
            return _chapters_failure(manga_url, "this source isn't available here")
        return guard

    try:
        logger.info("chapters request: site=%s url=%s", site_id, manga_url)
        chapters = site["chapter_list_fn"](manga_url)
        manga_dir, _ = _manga_dir_for(manga_url, manga_title)
        chapters, downloaded_count, total_bytes = _annotate_chapters(manga_dir, chapters)

        # Per-chapter `read` flag -- persisted separately from the disk-based
        # `downloaded` flag above (read_positions lives in _meta.json, set by
        # /api/read-chapter), so the manga page's "Continue reading" button
        # can pick up where a PREVIOUS session left off, not just track reads
        # made in the current page load.
        read_positions = set(_read_manga_meta(manga_dir).get("read_positions", []))
        for ch in chapters:
            ch["read"] = ch["position"] in read_positions

        if chapters or manga_title or thumbnail:
            _write_manga_meta(
                manga_dir, site=site_id, manga_url=manga_url,
                manga_title=manga_title, thumbnail=thumbnail,
                last_known_total=len(chapters),
            )
        # Backfill: a manga downloaded before cover-caching existed (or
        # whose cached cover got deleted) never gets one written by
        # /api/download-chapter again on its own -- catch it here instead,
        # since visiting its page (this endpoint) is the other place a
        # thumbnail URL is already on hand. Only for manga actually
        # downloaded (downloaded_count > 0), not merely browsed, so this
        # doesn't create cover files for titles never kept.
        if downloaded_count:
            _cache_cover_with_fallback(manga_dir, manga_url, thumbnail)

        logger.info("chapters result: site=%s url=%s -> %d chapter(s), %d downloaded",
                     site_id, manga_url, len(chapters), downloaded_count)
        # Content signal: a site whose results have a real chapter listing is
        # a stronger find than one that merely returns search hits. Positive
        # only -- one empty manga isn't evidence the SITE is bad.
        site_health.record_content_outcome(site_id, len(chapters) > 0)
        if not chapters:
            # The site answered but listed nothing (blocked page, layout change): fall back to what's on disk.
            local_slug = _local_slug_if_downloaded(manga_url)
            if local_slug:
                return jsonify({"chapters": [], "error": "the source returned no chapters", "local_slug": local_slug})
        return jsonify({
            "chapters": chapters,
            "downloaded_count": downloaded_count,
            "total_bytes": total_bytes,
        })
    except Exception as e:
        logger.warning("chapters failed: site=%s url=%s: %s", site_id, manga_url, e)
        return _chapters_failure(manga_url, str(e))


@app.route("/api/manga/details")
def api_manga_details():
    """Description, genres/tags, author, status and rating for the manga page (best effort; every field optional)."""
    manga_url = request.args.get("url", "").strip()
    if not manga_url:
        return jsonify({"error": "missing url param"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard
    try:
        import details
        return jsonify(details.fetch(manga_url))
    except Exception as e:
        logger.warning("details failed for %s: %s", manga_url, e)
        return jsonify({"description": "", "genres": [], "author": "", "status": "", "rating": None, "error": str(e)})


@app.route("/api/manga/refresh-downloaded", methods=["POST"])
def api_manga_refresh_downloaded():
    """
    Disk-only re-check of which chapters (from a chapter list the
    frontend already has in memory, from a prior /api/chapters call)
    are downloaded right now -- lets the manga page re-verify download
    status on a timer or when the tab regains focus WITHOUT re-fetching
    the live chapter list from the source site every time (that would
    mean hammering the manga site itself on every poll). This exists
    because files can change on disk from outside this app -- deleted
    by hand, added by moving a .cbz in from somewhere else, synced from
    another device -- and the app should notice without needing a full
    live reload.

    Body: {"manga_url": ..., "chapters": [{"title": ...}, ...]} -- the
    same oldest->newest list /api/chapters returned, in the same order
    (position is implied by array index, exactly like _annotate_chapters
    assigns it originally).
    """
    data = request.get_json(silent=True) or {}
    manga_url = (data.get("manga_url") or "").strip()
    chapters = data.get("chapters")

    if not manga_url:
        return jsonify({"error": "missing manga_url"}), 400
    if not isinstance(chapters, list):
        return jsonify({"error": "chapters must be a list"}), 400
    guard = _check_allowed(manga_url)
    if guard:
        return guard

    manga_dir, _ = _manga_dir_for(manga_url)
    normalized = [{"title": (c or {}).get("title", "")} for c in chapters]
    annotated, downloaded_count, total_bytes = _annotate_chapters(manga_dir, normalized)
    return jsonify({
        "downloaded": [c["downloaded"] for c in annotated],
        "downloaded_count": downloaded_count,
        "total_bytes": total_bytes,
    })


@app.route("/api/download-chapter", methods=["POST"])
def api_download_chapter():
    """
    Downloads one chapter's images and saves it as a .cbz directly inside
    that manga's folder under the configured storage root -- never zipped
    together with anything else, and never sent back through the browser's
    download mechanism (no Save-As prompt: the file is already exactly
    where it belongs on disk once this returns). If it's already cached
    (same position+title -> same filename) this is a fast no-op that just
    confirms it's there.

    `position` (1-based, in the oldest->newest chapter list) is required:
    it's what makes the on-disk filename collision-proof, see
    common.chapter_filename.
    """
    payload, status = _download_chapter_core(request.get_json(silent=True) or {})
    return jsonify(payload), status


def _download_chapter_core(data):
    """The work behind /api/download-chapter and the download queue: returns (payload dict, http status).
    Needs an app context (the queue worker wraps it in one), but no request."""
    site_id = (data.get("site") or "").strip()
    manga_url = (data.get("manga_url") or "").strip()
    chapter_url = (data.get("chapter_url") or "").strip()
    chapter_title = (data.get("chapter_title") or "").strip()
    manga_title = (data.get("manga_title") or "").strip()
    thumbnail = (data.get("thumbnail") or "").strip()
    position = data.get("position")

    site = SITES_BY_ID.get(site_id)
    if not site:
        return {"error": f"unknown site_id {site_id!r}"}, 404
    if not manga_url or not chapter_url:
        return {"error": "missing manga_url or chapter_url"}, 400
    if not isinstance(position, int) or position < 1:
        return {"error": "missing or invalid position"}, 400

    for url in (manga_url, chapter_url):
        guard = _check_allowed(url)
        if guard:
            return guard[0].get_json(), guard[1]

    manga_dir, manga_slug = _manga_dir_for(manga_url, manga_title)
    fname = chapter_filename(position, chapter_title or chapter_url)
    cbz_path = os.path.join(manga_dir, fname)

    if os.path.exists(cbz_path):
        logger.info("download-chapter: cache hit site=%s pos=%d chapter=%r -> %s",
                     site_id, position, chapter_title, cbz_path)
        _write_manga_meta(manga_dir, site=site_id, manga_url=manga_url,
                           manga_title=manga_title, thumbnail=thumbnail)
        _cache_cover_with_fallback(manga_dir, manga_url, thumbnail)
        return {"status": "cached", "path": cbz_path}, 200

    try:
        logger.info("download-chapter: fetching images site=%s chapter_url=%s",
                     site_id, chapter_url)
        image_urls = site["chapter_images_fn"](chapter_url)
        if not image_urls:
            logger.warning("download-chapter: no images found site=%s chapter_url=%s",
                            site_id, chapter_url)
            return {"error": "no images found for this chapter"}, 502

        os.makedirs(manga_dir, exist_ok=True)
        tmp_dir = os.path.join(get_downloads_dir(), "_tmp", manga_slug, f"{position:04d}")
        common.download_chapter_images(image_urls, tmp_dir, referer=chapter_url)
        common.make_cbz(tmp_dir, cbz_path)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        _write_manga_meta(manga_dir, site=site_id, manga_url=manga_url,
                           manga_title=manga_title, thumbnail=thumbnail)
        _cache_cover_with_fallback(manga_dir, manga_url, thumbnail)

        logger.info("download-chapter: done site=%s chapter=%r -> %s (%d page(s))",
                     site_id, chapter_title, cbz_path, len(image_urls))
        return {"status": "downloaded", "path": cbz_path, "pages": len(image_urls)}, 200
    except Exception as e:
        logger.warning("download-chapter failed site=%s chapter_url=%s: %s",
                        site_id, chapter_url, e)
        return {"error": str(e)}, 500


# ---------------------------------------------------------------------------
# Download queue: server-side jobs (one per manga) worked through by one background thread,
# so the Downloads page can show progress, per-chapter state, pause and cancel.
# ---------------------------------------------------------------------------
import threading
import uuid

_JOBS = []                      # job dicts, oldest first
_JOBS_LOCK = threading.Lock()
_WORKER = {"thread": None}
_JOBS_KEEP_DONE = 200
_JOBS_PATH = os.path.join(CONFIG_DIR, "queue.json")


def _save_jobs():
    """Call with _JOBS_LOCK held. Finished jobs stay in the queue (all chapters ticked) until cleared."""
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(_JOBS_PATH, "w", encoding="utf-8") as f:
            json.dump(_JOBS, f)
    except OSError as e:
        logger.warning("couldn't persist queue.json: %s", e)


def _load_jobs():
    try:
        with open(_JOBS_PATH, encoding="utf-8") as f:
            jobs = json.load(f)
    except (OSError, ValueError):
        return
    for j in jobs if isinstance(jobs, list) else []:
        if not isinstance(j, dict) or "chapters" not in j:
            continue
        if j.get("state") == "running":
            j["state"] = "paused"          # nothing is working after a restart: let the user resume
        for c in j["chapters"]:
            if c.get("status") == "downloading":
                c["status"] = "queued"
        _JOBS.append(j)


_load_jobs()


def _job_view(j):
    chs = j["chapters"]
    done = sum(1 for c in chs if c["status"] == "done")
    return {
        "id": j["id"], "manga_title": j["manga_title"], "thumbnail": j["thumbnail"],
        "slug": j.get("slug"), "state": j["state"],
        "total": len(chs), "done": done, "failed": sum(1 for c in chs if c["status"] == "failed"),
        "chapters": [{"position": c["position"], "title": c["title"], "status": c["status"]} for c in chs],
    }


def queue_idle():
    """True when no download job is running (used by the updater before it restarts the app)."""
    with _JOBS_LOCK:
        return not any(j["state"] == "running" for j in _JOBS)


def _queue_worker():
    while True:
        job = None
        with _JOBS_LOCK:
            for j in _JOBS:
                if j["state"] == "running":
                    job = j
                    break
            if job is None:
                _WORKER["thread"] = None
                return
            ch = next((c for c in job["chapters"] if c["status"] == "queued"), None)
            if ch is None:
                job["state"] = "done"
                _save_jobs()
                continue
            ch["status"] = "downloading"
        with app.app_context():
            payload, status = _download_chapter_core({
                "site": job["site"], "manga_url": job["manga_url"], "manga_title": job["manga_title"],
                "thumbnail": job["thumbnail"], "chapter_url": ch["url"],
                "chapter_title": ch["title"], "position": ch["position"],
            })
        with _JOBS_LOCK:
            if job["state"] == "cancelled":
                continue
            ch["status"] = "done" if status == 200 else "failed"
            ch["error"] = None if status == 200 else payload.get("error")
            if all(c["status"] in ("done", "failed") for c in job["chapters"]):
                job["state"] = "done"
            _save_jobs()


def _ensure_worker():
    with _JOBS_LOCK:
        if _WORKER["thread"] is None or not _WORKER["thread"].is_alive():
            t = threading.Thread(target=_queue_worker, daemon=True)
            _WORKER["thread"] = t
            t.start()


@app.route("/api/queue/add", methods=["POST"])
def api_queue_add():
    d = request.get_json(silent=True) or {}
    chapters = [c for c in (d.get("chapters") or []) if isinstance(c, dict)
                and isinstance(c.get("position"), int) and c.get("url")]
    if not (d.get("site") and d.get("manga_url") and chapters):
        return jsonify({"error": "need site, manga_url and chapters"}), 400
    guard = _check_allowed(d["manga_url"])
    if guard:
        return guard
    try:
        _, slug = _manga_dir_for(d["manga_url"], d.get("manga_title") or "")
    except Exception:
        slug = None
    with _JOBS_LOCK:
        job = next((j for j in _JOBS if j["manga_url"] == d["manga_url"]
                    and j["state"] != "cancelled"), None)
        if job is None:
            job = {"id": uuid.uuid4().hex[:10], "site": d["site"], "manga_url": d["manga_url"],
                   "manga_title": d.get("manga_title") or "", "thumbnail": d.get("thumbnail") or "",
                   "slug": slug, "state": "running", "chapters": []}
            _JOBS.append(job)
        by_pos = {c["position"]: c for c in job["chapters"]}
        for c in chapters:
            old = by_pos.get(c["position"])
            if old is None:
                job["chapters"].append({"position": c["position"], "title": c.get("title") or "",
                                        "url": c["url"], "status": "queued"})
            elif old["status"] in ("failed", "cancelled"):
                old["status"] = "queued"
        job["chapters"].sort(key=lambda c: c["position"])
        if job["state"] in ("done", "paused") and any(c["status"] == "queued" for c in job["chapters"]):
            job["state"] = "running"
        _save_jobs()
        jid = job["id"]
    _ensure_worker()
    return jsonify({"id": jid})


@app.route("/api/queue")
def api_queue():
    with _JOBS_LOCK:
        jobs = [_job_view(j) for j in _JOBS]
    return jsonify({"jobs": jobs, "active": [j for j in jobs if j["state"] in ("running", "paused")]})


@app.route("/api/queue/<job_id>/<action>", methods=["POST"])
def api_queue_action(job_id, action):
    if action not in ("pause", "resume", "cancel", "clear"):
        return jsonify({"error": "unknown action"}), 400
    with _JOBS_LOCK:
        targets = _JOBS if job_id == "all" else [j for j in _JOBS if j["id"] == job_id]
        if not targets:
            return jsonify({"error": "no such job"}), 404
        for j in list(targets):
            if action == "pause" and j["state"] == "running":
                j["state"] = "paused"
            elif action == "resume" and j["state"] == "paused":
                j["state"] = "running"
            elif action == "cancel" and j["state"] in ("running", "paused"):
                j["state"] = "cancelled"
                for c in j["chapters"]:
                    if c["status"] == "queued":
                        c["status"] = "cancelled"
            elif action == "clear" and j["state"] in ("done", "cancelled"):
                _JOBS.remove(j)
        _save_jobs()
    if action == "resume":
        _ensure_worker()
    return jsonify({"ok": True})


if __name__ == "__main__":
    # threaded=True keeps /api/training/status and real searches responsive
    # while a background training run is going.
    app.run(debug=True, threaded=True)
