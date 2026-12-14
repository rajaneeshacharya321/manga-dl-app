"""
"Training" the site search order: run a big list of common keywords across
every site, one keyword at a time, one site at a time -- using the same real
search_fn each site's normal search uses -- purely to generate trial data
for site_health.py to learn from.

Runs on a background thread (see start()); static/training.js polls
get_state() for progress.

Ranking guarantee: a site that already has real evidence it works ("ok" or
"ok_content") can NEVER be knocked down by a training run -- only sites that
were untried/empty/broken and actually return something get promoted. That's
why record_outcome_ratchet() is used instead of plain record_outcome().
"""
import threading
import time

import site_health
from common import get_logger

logger = get_logger("training")

_lock = threading.Lock()
_thread = None

_state = {
    "running": False,
    "keywords": [],
    "total_keywords": 0,
    "total_sites": 0,
    "keyword_index": 0,
    "site_index": 0,
    "current_keyword": None,
    "current_site_id": None,
    "started_at": None,
    "finished_at": None,
    "stop_requested": False,
    "stopped_early": False,
    "tally": {"ok": 0, "empty": 0, "broken": 0},
    "skipped_already_ok": 0,
    "promoted": [],
    "error": None,
}


def get_state():
    with _lock:
        snapshot = dict(_state)
        snapshot["tally"] = dict(_state["tally"])
        snapshot["promoted"] = list(_state["promoted"])
        return snapshot


def is_running():
    with _lock:
        return _state["running"]


def start(keywords):
    """
    keywords: list of strings, already stripped/deduped by the caller.
    Raises RuntimeError if a run is already in progress.
    """
    global _thread
    with _lock:
        if _state["running"]:
            raise RuntimeError("a training run is already in progress")
        from sites import SITES  # deferred import: avoids a circular import at load time
        import site_prefs
        _gone = site_prefs.inactive_ids()
        SITES = [x for x in SITES if x["id"] not in _gone]  # hidden sites aren't trained

        _state.update({
            "running": True,
            "keywords": list(keywords),
            "total_keywords": len(keywords),
            "total_sites": len(SITES),
            "keyword_index": 0,
            "site_index": 0,
            "current_keyword": keywords[0] if keywords else None,
            "current_site_id": None,
            "started_at": time.time(),
            "finished_at": None,
            "stop_requested": False,
            "stopped_early": False,
            "tally": {"ok": 0, "empty": 0, "broken": 0},
            "skipped_already_ok": 0,
            "promoted": [],
            "error": None,
        })

    _thread = threading.Thread(target=_run, args=(list(keywords),), daemon=True)
    _thread.start()


def stop():
    """Stops after the in-flight site finishes; everything already recorded stays recorded."""
    with _lock:
        if _state["running"]:
            _state["stop_requested"] = True


def _run(keywords):
    from sites import SITES
    import site_prefs
    _gone = site_prefs.inactive_ids()
    SITES = [x for x in SITES if x["id"] not in _gone]  # hidden sites aren't trained

    try:
        for k_idx, keyword in enumerate(keywords):
            with _lock:
                if _state["stop_requested"]:
                    _state["stopped_early"] = True
                    break
                _state["keyword_index"] = k_idx
                _state["current_keyword"] = keyword
                _state["site_index"] = 0

            for s_idx, site in enumerate(SITES):
                with _lock:
                    if _state["stop_requested"]:
                        _state["stopped_early"] = True
                        break
                    _state["site_index"] = s_idx
                    _state["current_site_id"] = site["id"]

                # A site already proven "ok" (or better) can't be improved by
                # the ratchet, so re-testing it only burns a network round
                # trip (up to the 20s timeout). Skipping these is the biggest
                # lever for keeping a big run short.
                if site_health.is_proven(site["id"]):
                    with _lock:
                        _state["skipped_already_ok"] += 1
                    continue

                status = _search_one(site, keyword)

                before = site_health.get_status(site["id"])
                site_health.record_outcome_ratchet(site["id"], status)
                after = site_health.get_status(site["id"])

                with _lock:
                    _state["tally"][status] += 1
                    if before != after:
                        _state["promoted"].append({
                            "site_id": site["id"],
                            "from": before,
                            "to": after,
                            "keyword": keyword,
                        })

            with _lock:
                if _state["stopped_early"]:
                    break
    except Exception as e:
        logger.warning("training: run crashed: %s", e)
        with _lock:
            _state["error"] = str(e)
    finally:
        with _lock:
            _state["running"] = False
            _state["finished_at"] = time.time()
        logger.info(
            "training: finished (stopped_early=%s) -- tally=%s, %d skipped (already ok), %d site(s) promoted",
            _state["stopped_early"], _state["tally"], _state["skipped_already_ok"], len(_state["promoted"]),
        )


def _search_one(site, keyword):
    """Runs one site's real search_fn -- returns 'ok'/'empty'/'broken'."""
    try:
        results = site["search_fn"](keyword)
        return "ok" if results else "empty"
    except Exception as e:
        logger.debug("training: site=%s keyword=%r failed: %s", site["id"], keyword, e)
        return "broken"
