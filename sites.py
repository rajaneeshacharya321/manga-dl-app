"""
Central registry of searchable sites, in the vertical (top-to-bottom) order
the UI shows them in. Adding a new site module = adding one entry here --
nothing else in server.py needs to change.

Each entry's `search_fn(query)` must return a list of dicts shaped like:
    {"title": str, "url": str, "thumbnail": str | None}

`thumbnail` is deliberately always present (even if None) so the frontend
never has to special-case a missing key -- thumbnail *fetching* is a later
feature, but the field shape is already final.
"""
import asurascans
import hentai20
import madara
import method_resolve
import mangathemesia
import aquamanga
from common import get_logger
from kotatsu_sources import EXTRA_SOURCES

logger = get_logger("sites")

# Confirmed working Madara base URLs. Add more Madara-theme sites here as
# they're confirmed -- each just needs its base_url, everything else (AJAX
# endpoint, parsing) is shared code.
MANHWATOP_URL = "https://manhwatop.com"

# Confirmed via real saved HTML (HOME_MANGATOP...html): same AJAX search JS
# as ManhwaTop -- POSTs to manga.ajax_url with action='wp-manga-search-manga',
# title=<query> -- so madara.search()/smart_search() work unmodified here.
MANGATOP_URL = "https://mangatop.org"


def _madara_search(base_url, query, session=None, promote_alt_titles=False):
    results = madara.smart_search(base_url, query, session=session,
                                   promote_alt_titles=promote_alt_titles)  # uncapped

    # The AJAX endpoint search() uses has no thumbnail field at all
    # (confirmed via --search-raw). But the site's own WordPress search page
    # (?s=<query>&post_type=wp-manga) DOES include real cover images --
    # confirmed via a saved mangatop.org page. We use it purely to backfill
    # thumbnails onto results smart_search() already found, matched by URL --
    # a result only found via an alt-title fan-out and not also present on
    # this page just keeps thumbnail=None, which every caller already
    # handles.
    thumbs = madara.get_search_page_thumbnails(base_url, query, session=session)
    for r in results:
        r["thumbnail"] = thumbs.get(r["url"])
    return results


def _unverified_search(site_id, base_url, query, session=None, promote_alt_titles=False):
    """
    Best-effort search for a site imported from Kotatsu's catalog. Delegates
    to method_resolve, which tries this site's cached known-working method
    first (see method_resolve.py) and only tries other registered methods
    if that one has actually stopped working -- rather than blindly trying
    every implemented method on every single search the way this used to.
    """
    return method_resolve.resolve_search(site_id, base_url, query, session=session,
                                          promote_alt_titles=promote_alt_titles)


def _unverified_chapter_list(site_id, manga_url, session=None):
    return method_resolve.resolve_chapter_list(site_id, manga_url, session=session)


def _unverified_chapter_images(site_id, chapter_url, session=None):
    return method_resolve.resolve_chapter_images(site_id, chapter_url, session=session)


def _unverified_home(site_id, base_url, page=1, session=None):
    return method_resolve.resolve_home(site_id, base_url, page=page, session=session)


SITES = [
    {
        "id": "manhwatop",
        "name": "ManhwaTop",
        # "color" is purely cosmetic -- the Explore page's source tile
        # background when a site has no logo image of its own.
        "color": "#e0553f",
        "domain": "manhwatop.com",
        "search_fn": lambda query, session=None, promote_alt_titles=False: _madara_search(
            MANHWATOP_URL, query, session, promote_alt_titles=promote_alt_titles),
        # Madara's chapter-list/chapter-image functions take a full manga/
        # chapter URL (not base_url) as their first arg, so they're usable
        # directly here regardless of which Madara site the URL points at.
        "chapter_list_fn": madara.get_chapter_list,
        "chapter_images_fn": madara.get_chapter_image_urls,
        # Explore page's per-source browse feed. See madara.get_home_listing's
        # docstring: selector is a standard-Madara-markup best guess, not yet
        # confirmed against this specific site's real HTML.
        "home_fn": lambda page=1, session=None: madara.get_home_listing(MANHWATOP_URL, page=page, session=session),
    },
    {
        "id": "mangatop",
        "name": "MangaTop",
        "color": "#4f7ce0",
        "domain": "mangatop.org",
        "search_fn": lambda query, session=None, promote_alt_titles=False: _madara_search(
            MANGATOP_URL, query, session, promote_alt_titles=promote_alt_titles),
        "chapter_list_fn": madara.get_chapter_list,
        # Same function as ManhwaTop -- includes the theme-asset image
        # filter fix for MangaTop's confirmed branding/"to be continued"
        # bug, since that filter is host-based and harmless for ManhwaTop.
        "chapter_images_fn": madara.get_chapter_image_urls,
        "home_fn": lambda page=1, session=None: madara.get_home_listing(MANGATOP_URL, page=page, session=session),
    },
    {
        "id": "asurascans",
        "name": "AsuraScans",
        "color": "#3fa7e0",
        "domain": "asurascans.com",
        # smart_search (word fan-out + alt-title fan-out via
        # AniList/Jikan/MangaDex/MangaUpdates, merged + re-ranked) --
        # previously this called search() directly with no fan-out at all,
        # so a query only matching an AsuraScans title under an alternate/
        # native name would be missed. AsuraScans' own thumbnails still
        # carry through the merge untouched.
        "search_fn": lambda query, session=None, promote_alt_titles=False: asurascans.smart_search(
            query, session=session, promote_alt_titles=promote_alt_titles),
        "chapter_list_fn": asurascans.get_chapter_list,
        "chapter_images_fn": asurascans.get_chapter_image_urls,
        # Parses the "Latest Updates" Astro island's embedded JSON -- see
        # asurascans.get_home_listing's docstring. Confirmed page 1; page>1
        # is best-effort since that site's pagination is client-side.
        "home_fn": lambda page=1, session=None: asurascans.get_home_listing(page=page, session=session),
    },
    {
        "id": "hentai20",
        "name": "hentai20",
        "color": "#c04fe0",
        "domain": "hentai20.io",
        # Same smart_search upgrade as AsuraScans above.
        "search_fn": lambda query, session=None, promote_alt_titles=False: hentai20.smart_search(
            query, session=session, promote_alt_titles=promote_alt_titles),
        # NOTE: hentai20.get_chapter_list() is still an unverified guess
        # (see its own docstring) -- never confirmed against a real
        # hentai20 manga page. Wired in so the feature exists end-to-end,
        # but if chapters come back empty for a real hentai20 series, that
        # guess is the first thing to check -- save the manga page HTML
        # and send it over to fix the selector against real markup.
        "chapter_list_fn": hentai20.get_chapter_list,
        "chapter_images_fn": hentai20.get_chapter_image_urls,
        "home_fn": lambda page=1, session=None: hentai20.get_home_listing(page=page, session=session),
    },
]

# --- Extra sources imported from Kotatsu's catalog (see kotatsu_sources.py) ---
# Appended after the 4 hand-verified sites above. None of these have been
# confirmed against real markup yet -- they're wired to the generic
# "try Madara, else empty" path so they show up in the site list as
# requested, with the honest expectation most won't return results until
# someone captures real HTML for that specific site and (if it's not
# actually Madara) writes it a proper parser module, same as asurascans.py
# and hentai20.py were.
_EXTRA_COLOR_PALETTE = [
    "#e0553f", "#4f7ce0", "#3fa7e0", "#c04fe0", "#5fbf7a",
    "#e0a03f", "#8a6fe0", "#e0507a", "#4fc0b0", "#c0954f",
]

# SITES_BY_ID (built below) is a plain dict keyed by "id" -- if two entries
# ever shared an id, the later one silently wins and the earlier one becomes
# unreachable by id (still visible in SITES for listing, but every by-id
# lookup -- search, chapter list, chapter images, home, downloads -- goes to
# the wrong entry). That already happened once here: an earlier version of
# this loop appended every EXTRA_SOURCES entry unconditionally, and Kotatsu's
# catalog happens to contain both an unrelated site published under the id
# "mangatop" (a totally different domain than our real, hand-verified
# mangatop.org) and a second, untested copy of manhwatop.com under the id
# "manhwatop" -- both clobbered the hand-verified entries above. So: skip
# (never even append) any Kotatsu entry whose id OR domain already belongs
# to a site already in SITES, and do the same for duplicates within
# EXTRA_SOURCES itself (its own catalog repeats several domains under
# different ids). Anything skipped is logged once at import time so it's
# easy to see what got excluded and why, instead of failing silently again.
_existing_ids = {s["id"] for s in SITES}
_existing_domains = {s["domain"] for s in SITES}
_skipped_extra_sources = []
_kept_count = 0

for _src in EXTRA_SOURCES:
    if _src["id"] in _existing_ids or _src["domain"] in _existing_domains:
        _skipped_extra_sources.append(_src)
        continue
    _existing_ids.add(_src["id"])
    _existing_domains.add(_src["domain"])
    _base_url = _src["base_url"]
    SITES.append({
        "id": _src["id"],
        "name": _src["name"],
        "color": _EXTRA_COLOR_PALETTE[_kept_count % len(_EXTRA_COLOR_PALETTE)],
        "domain": _src["domain"],
        "adult": _src["adult"],
        "verified": False,  # imported from Kotatsu's catalog, not hand-tested
        "search_fn": (lambda query, session=None, promote_alt_titles=False, _id=_src["id"], _u=_base_url:
                      _unverified_search(_id, _u, query, session=session,
                                         promote_alt_titles=promote_alt_titles)),
        "chapter_list_fn": (lambda manga_url, session=None, _id=_src["id"]:
                            _unverified_chapter_list(_id, manga_url, session=session)),
        "chapter_images_fn": (lambda chapter_url, session=None, _id=_src["id"]:
                              _unverified_chapter_images(_id, chapter_url, session=session)),
        "home_fn": (lambda page=1, session=None, _id=_src["id"], _u=_base_url:
                    _unverified_home(_id, _u, page=page, session=session)),
    })
    _kept_count += 1

if _skipped_extra_sources:
    logger.info(
        "sites: skipped %d Kotatsu-imported source(s) with an id/domain "
        "already used by a hand-verified or earlier-listed site: %s",
        len(_skipped_extra_sources),
        ", ".join(f"{s['id']!r} ({s['domain']})" for s in _skipped_extra_sources),
    )

SITES_BY_ID = {s["id"]: s for s in SITES}

# --- Per-site overrides for imported sources whose real markup turned out
# to NOT be Madara, confirmed against actual saved HTML (see mangathemesia.py
# and aquamanga.py's own docstrings for exactly what was confirmed and what
# wasn't). This only replaces these two entries' home_fn (and arenascans'
# search_fn, since that one's home/search share the same confirmed card
# markup) -- everything else about them (id, name, color, domain, adult
# flag, chapter_list_fn/chapter_images_fn) stays whatever the generic
# Kotatsu-import loop above already set up, since those still aren't
# confirmed for either site.
if "arenascans" in SITES_BY_ID:
    SITES_BY_ID["arenascans"]["search_fn"] = (
        lambda query, session=None, promote_alt_titles=False:
        mangathemesia.smart_search("https://arenascan.com", query, session=session,
                                    promote_alt_titles=promote_alt_titles))
    SITES_BY_ID["arenascans"]["home_fn"] = (
        lambda page=1, session=None:
        mangathemesia.get_home_listing("https://arenascan.com", page=page, session=session))

if "aquamanga" in SITES_BY_ID:
    SITES_BY_ID["aquamanga"]["home_fn"] = (
        lambda page=1, session=None:
        aquamanga.get_home_listing("https://aquamanga.io", page=page, session=session))
    # search_fn intentionally left as the generic unverified path --
    # aquamanga.search() isn't implemented yet (see its docstring).

# Domains a manga result's `url` is allowed to point at. Used to validate
# /api/thumbnail requests in server.py -- without this, an endpoint that
# fetches an arbitrary user-supplied URL and returns its og:image would be
# an open fetch-any-URL proxy. Every domain here is one of our own site
# modules' confirmed real domains, nothing user-suppliable.
ALLOWED_THUMBNAIL_DOMAINS = {
    "manhwatop.com",
    "mangatop.org",
    "asurascans.com",
    "cdn.asurascans.com",  # AsuraScans serves cover images from this CDN
    # subdomain, not asurascans.com itself -- confirmed via DevTools
    # (img src="https://cdn.asurascans.com/asura-images/covers/...webp").
    # Without this, every AsuraScans cover fetch was silently blocked by
    # this same allowlist, independent of the lazy-thumbnail href bug.
    "hentai20.io",
}

# All the imported-from-Kotatsu sources' own domains are safe to allow too --
# each domain here still only comes from our own site catalog (kotatsu_sources.py),
# never from user input, so this preserves the same guarantee as above. Pulled
# from the final SITES list (not raw EXTRA_SOURCES) so a skipped/colliding
# entry can't add a domain that no actual site entry uses.
ALLOWED_THUMBNAIL_DOMAINS.update(s["domain"] for s in SITES)

# Arenascans serves some cover images from this CDN subdomain instead of
# arenascan.com itself -- confirmed via real saved HTML (img
# src="https://cdn.arenascan.com/arena-bucket/images/...webp"). Same
# reasoning as the cdn.asurascans.com entry above: without this, those
# covers would be silently blocked by this allowlist.
ALLOWED_THUMBNAIL_DOMAINS.add("cdn.arenascan.com")
