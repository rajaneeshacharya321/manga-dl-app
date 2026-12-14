"""
Method resolution for unverified (Kotatsu-imported) sites.

Right now there is exactly one scraping "method" implemented -- Madara's
AJAX search -- so every unverified site is wired to try it. That's about to
stop being true: as more engines get added (WPManga, MangaThemesia, a
generic HTML fallback, etc.), trying every implemented method against every
one of the ~270 unverified sites on every single search would multiply
badly (N methods x that many sites x smart_search's own word/alt-title
fan-out, every time someone types a query).

This module is the fix: once a site's working method is discovered, it's
persisted to disk (site_methods.json, next to config.json/favorites.json in
~/.manga_dl) and reused directly on every later call -- no re-trying the
other methods unless the cached one actually stops working. A site with no
cached method yet still tries every registered method, in METHOD_ORDER,
stopping at the first one that works.

Adding a new method later = one new entry in METHODS + one append to
METHOD_ORDER below. Nothing else in this file, or in sites.py's call sites,
needs to change.
"""
import json
import os
import threading

import madara
import site_health
from common import get_logger

logger = get_logger("method_resolve")

# Same directory server.py's config.json/favorites.json already live in --
# not the downloads storage root (which is user-configurable and shouldn't
# gain unrelated app-state files), and not inside the repo (so it survives
# updates/reinstalls the same way those two files do).
_CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".manga_dl")
_CACHE_PATH = os.path.join(_CONFIG_DIR, "site_methods.json")

_lock = threading.Lock()


def _read_cache():
    if os.path.exists(_CACHE_PATH):
        try:
            with open(_CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.warning("couldn't read site_methods.json, treating as empty: %s", e)
    return {}


def _write_cache(data):
    try:
        os.makedirs(_CONFIG_DIR, exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
    except Exception as e:
        logger.warning("couldn't persist site_methods.json: %s", e)


def get_cached_method(site_id):
    with _lock:
        return _read_cache().get(site_id)


def set_cached_method(site_id, method):
    with _lock:
        data = _read_cache()
        if data.get(site_id) != method:
            data[site_id] = method
            _write_cache(data)


# ---------------------------------------------------------------------------
# Method registry. Each method needs:
#   - "probe":  ONE cheap, raw (non-fanned-out) request that either raises
#               (this method genuinely can't talk to/parse this site: wrong
#               engine, dead domain, blocked, etc.) or returns normally
#               (even with zero matches -- a real "no results for this
#               query" is not a probe failure). This is what tells apart
#               "wrong method" from "right method, nothing found".
#   - "search", "chapter_list", "chapter_images", "home": the real,
#               full-featured calls used once a method is confirmed.
# ---------------------------------------------------------------------------
METHODS = {
    "madara": {
        "probe": lambda base_url, query, session=None: madara.search(base_url, query, session=session),
        "search": lambda base_url, query, session=None, promote_alt_titles=False: madara.smart_search(
            base_url, query, session=session, promote_alt_titles=promote_alt_titles),
        "chapter_list": lambda url, session=None: madara.get_chapter_list(url, session=session),
        "chapter_images": lambda url, session=None: madara.get_chapter_image_urls(url, session=session),
        "home": lambda base_url, page=1, session=None: madara.get_home_listing(base_url, page=page, session=session),
    },
    # Next engine goes here, e.g.:
    # "mangathemesia": {"probe": ..., "search": ..., "chapter_list": ..., "chapter_images": ..., "home": ...},
}

# Order unresolved sites try methods in. New methods get appended here (or
# inserted wherever makes sense priority-wise) -- METHODS.keys() alone
# wouldn't guarantee a stable/deliberate trial order.
METHOD_ORDER = ["madara"]


def _candidate_order(site_id):
    known = get_cached_method(site_id)
    if known and known in METHODS:
        # Known method goes first; the rest stay available as a fallback
        # if the known one has genuinely stopped working (site changed
        # engines, went down and came back different, etc.) -- never a
        # permanent dead end just because the cache is stale.
        return [known] + [m for m in METHOD_ORDER if m != known]
    return list(METHOD_ORDER)


def resolve_search(site_id, base_url, query, session=None, promote_alt_titles=False):
    """
    Returns the same shape as any site module's smart_search(): a merged,
    ranked list of results. Never raises -- if every candidate method's
    probe fails, this returns [] (same graceful-degrade behavior as
    before), but logs clearly whether that's "known method broke" or
    "still nothing found among any known method" so the two are
    distinguishable in logs/manga_dl.log.
    """
    order = _candidate_order(site_id)
    known = get_cached_method(site_id)
    last_exc = None

    for method in order:
        probe = METHODS[method]["probe"]
        try:
            probe(base_url, query, session=session)
        except Exception as exc:
            last_exc = exc
            if method == known:
                logger.info(
                    "site=%s: cached method %r failed its probe (%s) -- trying other method(s)",
                    site_id, method, exc,
                )
            else:
                logger.debug("site=%s: method %r probe failed: %s", site_id, method, exc)
            continue

        # Probe succeeded -- this method can actually talk to/parse this
        # site right now. Persist it (only writes to disk if it changed)
        # and run the real, fanned-out search through it.
        if method != known:
            logger.info("site=%s: resolved working method -> %r", site_id, method)
        set_cached_method(site_id, method)
        try:
            results = METHODS[method]["search"](base_url, query, session=session,
                                                 promote_alt_titles=promote_alt_titles)
            # Record the real outcome here, at the exact point it's known.
            site_health.record_outcome(site_id, "ok" if results else "empty")
            return results
        except Exception as exc:
            # Probe succeeded but the full fan-out call itself blew up
            # (e.g. rate-limited between the two calls) -- don't treat
            # this as "method is wrong", just report no results for this
            # one search the same way every other site's failure path does.
            logger.warning("site=%s: method %r probe ok but full search failed: %s", site_id, method, exc)
            site_health.record_outcome(site_id, "broken")
            return []

    if known:
        logger.warning(
            "site=%s: previously-working method %r (and every other known method) failed: %s",
            site_id, known, last_exc,
        )
    else:
        logger.info(
            "site=%s: no working method identified yet -- all %d method(s) failed: %s",
            site_id, len(order), last_exc,
        )
    site_health.record_outcome(site_id, "broken")
    return []


def _resolve_simple(kind, site_id, *args, **kwargs):
    """
    Shared by chapter_list/chapter_images/home -- these are only ever
    called for a site whose search already succeeded (a manga/chapter url
    from that site's own results), so there's no separate cheap "probe"
    step here: the cached method (or, if unknown, each method in order) is
    called for real, and the first one that doesn't raise wins.
    """
    order = _candidate_order(site_id)
    known = get_cached_method(site_id)
    last_exc = None

    for method in order:
        fn = METHODS[method][kind]
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:
            last_exc = exc
            logger.debug("site=%s: method %r failed for kind=%s: %s", site_id, method, kind, exc)
            continue
        if method != known:
            logger.info("site=%s: resolved working method -> %r (via kind=%s)", site_id, method, kind)
        set_cached_method(site_id, method)
        return result

    logger.debug("site=%s: no method succeeded for kind=%s: %s", site_id, kind, last_exc)
    return [] if kind in ("chapter_list", "chapter_images") else None


def resolve_chapter_list(site_id, manga_url, session=None):
    return _resolve_simple("chapter_list", site_id, manga_url, session=session)


def resolve_chapter_images(site_id, chapter_url, session=None):
    return _resolve_simple("chapter_images", site_id, chapter_url, session=session)


def resolve_home(site_id, base_url, page=1, session=None):
    return _resolve_simple("home", site_id, base_url, page=page, session=session)
