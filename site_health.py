"""
Per-site search health, persisted across runs, used to decide WHICH ORDER
sites get searched in (see ordered_by_health() / server.py's /api/sites) --
not just how they're displayed after the fact.

Every real call to /api/search/<site_id> (server.py) reports its outcome
here via record_outcome(). That's the same "trial system" that already logs
"search result: site=X ... -> N result(s)" / probe failures in
method_resolve.py -- this module just remembers the outcome instead of
letting it disappear back into the log file.

Two more signals feed in beyond plain search-result presence, both hooked
in from server.py at the point they're already naturally observed:
  - Whether a manga actually had chapters/downloadable content when its
    page was opened (/api/chapters) -- a site can show up in search with a
    matching title yet have an empty or broken listing page, which search
    alone can't tell apart from a genuinely good result.
  - How fast a site's thumbnail loads (/api/thumbnail) -- doesn't change
    which of the tiers below a site is in, but breaks ties WITHIN a tier so
    two equally "ok" sites don't sit in arbitrary order.

Status tiers per site (see _RANK for the exact ranking):
  "ok_content" -- proven not just to return search hits, but to have an
                  actual chapter/content listing on at least one of its
                  results. The strongest signal there is.
  "ok"         -- last search actually returned >= 1 result, content not
                  (yet) separately confirmed.
  "empty"      -- last search completed with no error, just 0 matches (the
                  site works, this particular query just wasn't in its
                  catalog -- NOT the same as broken).
  "broken"     -- last search raised (dead domain, SSL failure, blocked,
                  wrong engine, etc. -- see method_resolve.py's probe
                  failures).
A site with no entry yet is "untried".
"""
import json
import os
import threading

from common import get_logger

logger = get_logger("site_health")

# Lives INSIDE the project directory (next to logs/), not in ~/.manga_dl
# like method_resolve.py's site_methods.json does. That's deliberate: this
# file needs to survive the project being reinstalled/redeployed/handed off
# for edits and returned, and a project's own directory is what actually
# survives that; a user home directory outside the project does not
# necessarily come along for the ride.
# MANGA_DL_DATA is set by launcher.py / the Android app (a writable folder); unset when running server.py directly.
_DATA_DIR = os.environ.get("MANGA_DL_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_CACHE_PATH = os.path.join(_DATA_DIR, "site_health.json")
CACHE_PATH = _CACHE_PATH  # public alias -- server.py checks this at startup

# Where this file used to live, back when it followed method_resolve.py's
# ~/.manga_dl convention. One-time migration only (see _migrate_legacy()).
_LEGACY_CACHE_PATH = os.path.join(os.path.expanduser("~"), ".manga_dl", "site_health.json")

_lock = threading.Lock()

# Sort rank: lower sorts first. Missing/unknown status falls back to
# "untried"'s rank via _RANK.get(status, _RANK["untried"]).
_RANK = {"ok_content": 0, "ok": 1, "untried": 2, "empty": 3, "broken": 4}

# How much weight a fresh thumbnail-latency sample carries against the
# running average -- low, so one slow/fast fetch doesn't swing a ranking.
_LATENCY_EMA_ALPHA = 0.3
_SEARCH_EMA_ALPHA = 0.4
# A working site that found nothing for its query is ranked as if it were this
# much slower than it really was, so "fast with results" beats "fast but empty".
_EMPTY_PENALTY = 1.5

# A site that has already returned results is only demoted to "broken" after
# this many CONSECUTIVE hard failures (connection errors etc.) -- one blip, or
# any number of "no matches for this query" results, never costs it its spot.
_FAILURES_TO_DEMOTE = 3

# How many sites a normal search queries automatically (see plan_search()).
# Everything else is held back behind a "search more sites" button, which is
# what cuts the number of requests per search and the pile of blank rows.
MAX_PROVEN_AUTO = 36     # best proven sites (ok_content first, then ok)
UNTRIED_PER_SEARCH = 6   # fresh sites tried per search so new ones still get proven


def _migrate_legacy():
    """
    One-time carry-over: if the project-local path has nothing yet but real
    data exists at the old ~/.manga_dl location, copy it over instead of
    starting from zero. No-op once the new path exists.
    """
    if os.path.exists(_CACHE_PATH):
        return
    if not os.path.exists(_LEGACY_CACHE_PATH):
        return
    try:
        with open(_LEGACY_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data:
            os.makedirs(_DATA_DIR, exist_ok=True)
            with open(_CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=True)
            logger.info(
                "site_health: migrated %d site(s) from legacy path %s to project-local %s",
                len(data), _LEGACY_CACHE_PATH, _CACHE_PATH,
            )
    except Exception as e:
        logger.warning("site_health: couldn't migrate legacy data from %s: %s", _LEGACY_CACHE_PATH, e)


_migrate_legacy()


def _blank():
    return {"status": "untried", "latency_ms": None, "failures": 0, "searches": 0, "hits": 0}


def _normalize_entry(raw):
    """
    Every entry is {"status", "latency_ms", "failures", "searches", "hits"}.
    Older data stored a bare status string, or only status + latency --
    accepted transparently so existing history isn't lost.
    """
    e = _blank()
    if isinstance(raw, str):
        e["status"] = raw
    elif isinstance(raw, dict):
        e["status"] = raw.get("status", "untried")
        e["latency_ms"] = raw.get("latency_ms")
        e["search_ms"] = raw.get("search_ms")
        e["failures"] = int(raw.get("failures", 0) or 0)
        e["searches"] = int(raw.get("searches", 0) or 0)
        e["hits"] = int(raw.get("hits", 0) or 0)
        e["captcha"] = bool(raw.get("captcha", False))   # needs a captcha / is blocked / needs login: ranked after the sites that just work
    return e


def reset():
    """Wipe ALL stored health (status, speed, hit counts) so the ranking is measured from scratch."""
    with _lock:
        _write_cache({})
    logger.info("site_health: all data reset")


def record_net_state(site_id, needs_human):
    """Remember whether this site currently needs a human step (captcha, block, login). Never changes the status tier,
    only pushes the site behind the ones that work untouched (see ordered_by_health)."""
    with _lock:
        data = _read_cache()
        e = data.get(site_id) or _blank()
        if bool(e.get("captcha")) == bool(needs_human):
            return
        e["captcha"] = bool(needs_human)
        data[site_id] = e
        _write_cache(data)


def _read_cache():
    if os.path.exists(_CACHE_PATH):
        try:
            with open(_CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {site_id: _normalize_entry(v) for site_id, v in data.items()}
        except Exception as e:
            logger.warning("couldn't read site_health.json, treating as empty: %s", e)
    return {}


def _write_cache(data):
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
    except Exception as e:
        logger.warning("couldn't persist site_health.json: %s", e)


def record_outcome(site_id, status):
    """
    Record one live search trial. status: "ok" (returned results), "empty"
    (worked, no matches for THIS query) or "broken" (hard failure).

    Deliberately NOT "last outcome wins" -- that made a good site that simply
    lacked one title drop below untried sites, so the order tracked the last
    query instead of site quality:
      - results  -> site is "ok" (stays "ok_content" if it already was).
      - empty    -> proves the site is reachable, so a broken/untried site
                    becomes "empty"; a site that already has results KEEPS
                    its tier.
      - failure  -> never-proven sites go straight to "broken"; a proven site
                    is only demoted after _FAILURES_TO_DEMOTE consecutive
                    failures. Any non-failure resets that streak.
    Hit/search counters are kept too and used as a ranking tie-breaker.
    """
    if status not in _RANK:
        logger.warning("site_health: ignoring unknown status %r for site=%s", status, site_id)
        return
    with _lock:
        data = _read_cache()
        e = data.get(site_id) or _blank()
        cur = e["status"]
        if status == "broken":
            e["failures"] = e.get("failures", 0) + 1
            if cur in ("ok", "ok_content"):
                if e["failures"] >= _FAILURES_TO_DEMOTE:
                    e["status"] = "broken"
            else:
                e["status"] = "broken"
        else:
            e["failures"] = 0
            e["searches"] = e.get("searches", 0) + 1
            if status in ("ok", "ok_content"):
                e["hits"] = e.get("hits", 0) + 1
                if cur != "ok_content":
                    e["status"] = status
            elif cur in ("untried", "broken"):
                e["status"] = "empty"
        data[site_id] = e
        _write_cache(data)


def record_outcome_ratchet(site_id, status):
    """
    Same as record_outcome(), but NEVER moves a site to a worse rank -- only
    applies the new status if it's a strict improvement (or the site has no
    recorded status yet). Used by training and by the content signal so a
    site that's already proven itself can't be knocked down by queries its
    catalog simply doesn't have.
    """
    if status not in _RANK:
        logger.warning("site_health: ignoring unknown status %r for site=%s", status, site_id)
        return
    with _lock:
        data = _read_cache()
        entry = data.get(site_id, {"status": "untried", "latency_ms": None})
        current_rank = _RANK.get(entry["status"], _RANK["untried"])
        new_rank = _RANK[status]
        if entry["status"] == "untried" or new_rank < current_rank:
            entry["status"] = status
            data[site_id] = entry
            _write_cache(data)


def record_content_outcome(site_id, has_content):
    """
    Called from /api/chapters once a manga's chapter list has been fetched.
    Only acts on a POSITIVE signal (promotes to "ok_content" via the
    never-demote ratchet) -- one manga with no chapters isn't evidence the
    SITE is bad, so a negative result is ignored.
    """
    if has_content:
        record_outcome_ratchet(site_id, "ok_content")


def record_thumbnail_latency(site_id, latency_ms):
    """
    Called from /api/thumbnail after a successful og:image fetch. A pure
    tie-breaker: never changes a site's status tier, only ordering within
    a tier. Exponential moving average so one outlier doesn't swing it.
    """
    if latency_ms is None or latency_ms < 0:
        return
    with _lock:
        data = _read_cache()
        entry = data.get(site_id, {"status": "untried", "latency_ms": None})
        prev = entry.get("latency_ms")
        entry["latency_ms"] = (
            latency_ms if prev is None
            else (_LATENCY_EMA_ALPHA * latency_ms + (1 - _LATENCY_EMA_ALPHA) * prev)
        )
        data[site_id] = entry
        _write_cache(data)


def record_search_latency(site_id, search_ms):
    """
    Called from /api/search/<site_id> with how long the whole search took.
    Main speed signal for ranking: fast sites sit near the top (even when a
    query found nothing), slow ones sink. Moving average smooths outliers.
    """
    if search_ms is None or search_ms < 0:
        return
    with _lock:
        data = _read_cache()
        entry = data.get(site_id) or _blank()
        prev = entry.get("search_ms")
        entry["search_ms"] = (
            float(search_ms) if prev is None
            else (_SEARCH_EMA_ALPHA * search_ms + (1 - _SEARCH_EMA_ALPHA) * prev)
        )
        data[site_id] = entry
        _write_cache(data)


def get_status(site_id):
    with _lock:
        return _read_cache().get(site_id, {"status": "untried"})["status"]


def get_all_statuses():
    """{site_id: status} in one cache read -- for listing many sites at once."""
    with _lock:
        return {k: v["status"] for k, v in _read_cache().items()}


def is_proven(site_id):
    """True if this site is already "ok" or better ("ok_content") -- used by training.py to skip re-testing sites that can't be improved further."""
    return get_status(site_id) in ("ok", "ok_content")


def get_entry(site_id):
    """Full record for one site: {"status": ..., "latency_ms": float|None}."""
    with _lock:
        return _read_cache().get(site_id, {"status": "untried", "latency_ms": None})


def ordered_by_health(site_dicts):
    """
    Returns `site_dicts` re-sorted so the best sites come first:
      tier:  ok_content > ok > untried > empty > broken
      then:  higher hit rate (hits / searches) first
      then:  faster thumbnail latency first (no sample sorts last)
    Remaining ties keep the original relative order (stable sort).
    """
    with _lock:
        health = _read_cache()

    def sort_key(site):
        e = health.get(site["id"]) or _blank()
        st = e["status"]
        group = 0 if st in ("ok_content", "ok", "empty") else (2 if st == "broken" else 1)
        if e.get("captcha") and group == 0:
            group = 1                      # needs a captcha / login: after every site that works untouched, before dead ones
        searches = e.get("searches", 0)
        hit_rate = (e.get("hits", 0) / searches) if searches else 0.0
        speed = e.get("search_ms")
        if speed is None:
            speed = e.get("latency_ms")
        if speed is None:
            speed = float("inf")
        elif st == "empty":
            speed *= _EMPTY_PENALTY
        # fastest sites that actually returned results first; fast-but-never-found-anything after them
        return (group, 0 if hit_rate > 0 else 1, speed, -hit_rate, _RANK.get(st, _RANK["untried"]))

    return sorted(site_dicts, key=sort_key)


def plan_search(site_dicts):
    """
    Returns [(site, auto)] in best-first order. `auto` is True for the sites a
    normal search should query right away: the top MAX_PROVEN_AUTO proven
    sites plus UNTRIED_PER_SEARCH never-tried ones (so new sites keep getting
    proven). Everything else -- sites that only ever came back empty or
    failed, and proven sites past the cap -- is held back for an on-demand
    "search more sites" action instead of being hit on every query.
    """
    ordered = ordered_by_health(site_dicts)
    with _lock:
        health = _read_cache()
    proven_left = MAX_PROVEN_AUTO
    untried_left = UNTRIED_PER_SEARCH
    plan = []
    for s in ordered:
        st = (health.get(s["id"]) or _blank())["status"]
        auto = False
        if st in ("ok", "ok_content", "empty"):
            if proven_left > 0:
                proven_left -= 1
                auto = True
        elif st == "untried":
            if untried_left > 0:
                untried_left -= 1
                auto = True
        plan.append((s, auto))
    return plan


def seed_from_log_if_empty(log_path):
    """
    Same as seed_from_log(), but a no-op if the health cache already has ANY
    data -- a one-time bootstrap at server startup, never a re-seed that
    could stomp fresher real data with a stale log snapshot.
    """
    if _read_cache():
        return None
    if not os.path.exists(log_path):
        logger.info("site_health: no existing data and no log at %s to seed from -- starting fresh", log_path)
        return None
    return seed_from_log(log_path)


def seed_from_log(log_path):
    """
    Reads a manga_dl.log and records an initial ok/empty/broken outcome for
    every site it sees a final search result or probe-failure line for.
    """
    import re

    result_re = re.compile(r"search result: site=(\S+) q='.*?' -> (\d+) result\(s\)")
    probe_fail_re = re.compile(r"no working method identified yet -- all \d+ method\(s\) failed")
    probe_fail_site_re = re.compile(r"site=(\S+):")

    outcomes = {}  # site_id -> status, last line for that site wins
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = result_re.search(line)
            if m:
                site_id, count = m.group(1), int(m.group(2))
                if count > 0:
                    outcomes[site_id] = "ok"
                elif outcomes.get(site_id) != "broken":
                    # A 0-result line right after a probe failure is the dead
                    # connection, not a genuinely empty catalog -- keep "broken".
                    outcomes[site_id] = "empty"
                continue
            if probe_fail_re.search(line):
                m2 = probe_fail_site_re.search(line)
                if m2:
                    outcomes[m2.group(1)] = "broken"

    for site_id, status in outcomes.items():
        record_outcome(site_id, status)

    logger.info(
        "site_health: seeded %d site(s) from %s (%d ok, %d empty, %d broken)",
        len(outcomes), log_path,
        sum(1 for v in outcomes.values() if v == "ok"),
        sum(1 for v in outcomes.values() if v == "empty"),
        sum(1 for v in outcomes.values() if v == "broken"),
    )
    return outcomes
