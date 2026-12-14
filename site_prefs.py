"""
Per-user site preferences: which sites are hidden, which are permanently
removed, and which are pinned to a fixed rank. Persisted to
data/site_prefs.json (next to site_health.json, so it travels with the
project folder).

Nothing here ever edits sites.py or deletes a site module. "Hidden" and
"permanently removed" are just id lists that the listing layer filters out,
so by-id lookups (downloads, favorites, reading, chapter fetches) keep
working for a site that's no longer shown.

How pins combine with the automatic (health-based) ranking -- see
build_plan():
  1. Hidden / permanently-removed sites are dropped.
  2. Pinned sites are taken OUT of the pool; site_health.plan_search() ranks
     everyone else exactly as it always did (tiers, hit rate, latency, and
     its own cap on how many sites are searched automatically).
  3. Each pinned site is inserted at its fixed rank. Pinned sites are always
     searched automatically, even if the automatic cap would have pushed
     them behind "Search more sites" -- a pin that silently wasn't searched
     would defeat the point of pinning.
So automatic ranking keeps working untouched for everything you haven't
pinned, and health data keeps updating either way.
"""
import json
import os
import threading
import time

from common import get_logger

logger = get_logger("site_prefs")

# New on every launch of the app. A site you unpin keeps its slot ("held") only
# for the session it was unpinned in; the next launch lets health ranking
# place it again.
SESSION = str(int(time.time() * 1000))

# MANGA_DL_DATA is set by launcher.py / the Android app (a writable folder); unset when running server.py directly.
_DATA_DIR = os.environ.get("MANGA_DL_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_PATH = os.path.join(_DATA_DIR, "site_prefs.json")
_lock = threading.RLock()


def _blank():
    return {"hidden": [], "deleted": [], "pins": {}, "held": {}, "held_session": SESSION}


def _ranks(raw):
    out = {}
    for k, v in (raw or {}).items():
        try:
            if int(v) >= 1:
                out[str(k)] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def _read():
    if os.path.exists(_PATH):
        try:
            with open(_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                # "held" = unpinned this session: still kept in place until the app restarts.
                held = _ranks(raw.get("held")) if raw.get("held_session") == SESSION else {}
                return {
                    "hidden": [str(x) for x in raw.get("hidden", [])],
                    "deleted": [str(x) for x in raw.get("deleted", [])],
                    "pins": _ranks(raw.get("pins")),
                    "held": held,
                    "held_session": SESSION,
                }
        except Exception as e:
            logger.warning("couldn't read site_prefs.json, treating as empty: %s", e)
    return _blank()


def _write(data):
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        tmp = _PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
        os.replace(tmp, _PATH)  # atomic: a crash can't leave half a file
    except Exception as e:
        logger.warning("couldn't persist site_prefs.json: %s", e)


def snapshot():
    with _lock:
        return _read()


def hide(ids, valid_ids):
    """Hide sites (reversible). Returns how many were newly hidden. A hidden
    site loses its pin -- rank slots only mean something for shown sites."""
    with _lock:
        d = _read()
        n = 0
        for i in ids:
            if i in valid_ids and i not in d["hidden"] and i not in d["deleted"]:
                d["hidden"].append(i)
                d["pins"].pop(i, None)
                d["held"].pop(i, None)
                n += 1
        _write(d)
        return n


def restore(ids):
    with _lock:
        d = _read()
        before = len(d["hidden"])
        d["hidden"] = [i for i in d["hidden"] if i not in set(ids)]
        _write(d)
        return before - len(d["hidden"])


def delete_forever(ids):
    """Permanently remove. Only acts on sites that are ALREADY hidden, so a
    permanent removal always goes through the reversible step first."""
    with _lock:
        d = _read()
        n = 0
        for i in ids:
            if i in d["hidden"]:
                d["hidden"].remove(i)
                if i not in d["deleted"]:
                    d["deleted"].append(i)
                n += 1
        _write(d)
        return n


def set_pin(site_id, rank, visible_ids, replace=False):
    """
    Pin `site_id` to `rank` (1-based). Returns (ok, info):
      (True,  {"rank": n})                    -- pinned
      (False, {"error": "..."})              -- invalid
      (False, {"conflict": other_site_id})   -- slot taken and replace=False
    Ranks are clamped to the number of shown sites.
    """
    with _lock:
        if site_id not in visible_ids:
            return False, {"error": "that site isn't in your active list"}
        try:
            rank = int(rank)
        except (TypeError, ValueError):
            return False, {"error": "rank must be a whole number"}
        if rank < 1:
            return False, {"error": "rank must be 1 or higher"}
        rank = min(rank, len(visible_ids))
        d = _read()
        for other, r in d["pins"].items():
            if r == rank and other != site_id and other in visible_ids:
                if not replace:
                    return False, {"conflict": other}
                del d["pins"][other]
                break
        d["pins"][site_id] = rank
        d["held"].pop(site_id, None)
        _write(d)
        return True, {"rank": rank}


def move(site_id, rank, visible_ids):
    """
    Drag-and-drop: put `site_id` at `rank` (1-based) and pin it there. Anything
    already holding that slot (a pin, or a site held in place after an unpin)
    is pushed down one, like icons on a phone home screen. Returns (ok, info).
    """
    with _lock:
        if site_id not in visible_ids:
            return False, {"error": "that site isn't in your active list"}
        try:
            rank = int(rank)
        except (TypeError, ValueError):
            return False, {"error": "rank must be a whole number"}
        n = len(visible_ids)
        rank = max(1, min(rank, n))
        d = _read()
        d["pins"].pop(site_id, None)
        d["held"].pop(site_id, None)
        slots = [(r, "pins", i) for i, r in d["pins"].items() if i in visible_ids]
        slots += [(r, "held", i) for i, r in d["held"].items() if i in visible_ids]
        slots.sort(key=lambda t: (t[0], t[1] != "pins", t[2]))
        cur = rank
        for r, kind, i in slots:
            if r < rank:
                continue
            if r > cur:
                break
            cur += 1
            d[kind][i] = min(cur, n)
        d["pins"][site_id] = rank
        _write(d)
        return True, {"rank": rank}


def unpin(site_id, keep=True):
    """Unpin. With keep=True (default) the site stays in its slot for the rest of
    this session; the next launch ranks it by health again."""
    with _lock:
        d = _read()
        rank = d["pins"].pop(site_id, None)
        if rank is not None and keep:
            d["held"][site_id] = rank
        _write(d)
        return rank is not None


def unpin_all(keep=True):
    with _lock:
        d = _read()
        n = len(d["pins"])
        if keep:
            d["held"].update(d["pins"])
        d["pins"] = {}
        _write(d)
        return n


def inactive_ids():
    """Ids that must never be searched or listed (hidden + permanently removed)."""
    d = snapshot()
    return set(d["hidden"]) | set(d["deleted"])


def build_plan(all_sites, plan_search_fn):
    """
    Final ordered plan: a list of (site, auto, pinned_rank_or_None).
    See the module docstring for the exact rules.
    """
    d = snapshot()
    gone = set(d["hidden"]) | set(d["deleted"])
    visible = [s for s in all_sites if s["id"] not in gone]
    visible_ids = {s["id"] for s in visible}

    # Pins whose site is gone, or that sit beyond the list, are ignored
    # (not deleted from disk -- a later list change may make them valid).
    # Held sites (unpinned this session) keep their slot but are not "pinned".
    by_id = {s["id"]: s for s in visible}
    placed = {i: (min(r, len(visible)), False) for i, r in d["held"].items() if i in visible_ids}
    placed.update({i: (min(r, len(visible)), True) for i, r in d["pins"].items() if i in visible_ids})

    rest = [s for s in visible if s["id"] not in placed]
    plan = [(s, auto, None) for s, auto in plan_search_fn(rest)]

    for site_id, (rank, is_pin) in sorted(placed.items(), key=lambda kv: (kv[1][0], not kv[1][1], kv[0])):
        plan.insert(min(rank - 1, len(plan)), (by_id[site_id], True, rank if is_pin else None))
    return plan
