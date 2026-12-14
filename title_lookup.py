"""
Alternate titles of a manga / manhwa / manhua, from AniList, MangaDex, Jikan (MyAnimeList) and
MangaUpdates. Only the "alt titles" and "custom" search modes use this (see search_policy.py);
the default mode never calls it.

    lookup_titles(query, want) -> [query, <an English title>, <the native title in English letters>, ...]
    at most `want` titles, the typed one ALWAYS first, fewer when the services know fewer.

Why it is built like this (measured on the user's PC, 2026-12-06: one lookup took 60-90 s):
  * The four services used to be asked one after the other, 15 s each. Jikan is unreachable from
    there (it answered nothing for 61 s) and MangaUpdates is blocked. Now all four are asked at the
    same time with a 3.5 s connect limit; the lookup stops when two services have answered (plus a
    short grace for the rest) or after DEADLINE seconds, and a service that failed is skipped for a
    while (circuit breaker), so only the first lookup after it went down can pay for it.
  * The page searches several sites at once for the same text: ONE lookup serves all of them
    (single flight) and its answer is cached in memory.
  * Only the titles of the series that matches the typed text are used (the best hit of each
    service), not those of all its search hits. Before, a wrong hit's names polluted the list.

Order of the extra titles: 1) an English title that is not the typed one, 2) the native title in
English letters (Wo Shi Xie Shen, Na Honjaman Level-Up ...), 3) the rest of the Latin-script titles,
most popular first (listed by most services), 4) titles in the native script (Chinese, Korean ...),
which rarely help on English sites.
"""
import difflib
import re
import threading
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import requests

from common import get_logger

logger = get_logger("title_lookup")

HEADERS = {"User-Agent": "manga_dl/1.0"}
CONNECT_TIMEOUT = 3.5     # seconds to open a connection to a service
READ_TIMEOUT = 8.0        # seconds to wait for its answer
DEADLINE = 8.0            # hard limit of one lookup, all services together
GRACE = 1.2               # once two services have answered, wait this much longer for the others
MIN_MATCH = 0.55          # a service's best hit must look at least this much like the typed text
DOWN_CONNECT = 600        # seconds a service is skipped after it could not be reached
DOWN_OTHER = 120          # ... after any other failure (HTTP error, bad answer, slow answer)
CACHE_TTL = 24 * 3600
EMPTY_TTL = 300           # a lookup that found nothing is retried after 5 minutes
CACHE_MAX = 256
MAX_WANT = 12
MAX_TITLES_PER_SERIES = 60

# What kind of title it is: en = English, ro = native title in English letters (romanized),
# alt = a synonym of unknown language, xx = another language, native = the native script.
KIND_RANK = {"en": 0, "ro": 1, "alt": 2, "xx": 3, "native": 4}


# --------------------------------------------------------------------------- text helpers

def _norm(text):
    """Comparison key: lower case, accents and punctuation dropped, spaces collapsed ('Level-Up!' == 'level up')."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[\W_]+", " ", text.lower())
    return " ".join(text.split())


def _is_latin(text):
    """True for titles written in English letters (pinyin tone marks and Vietnamese count as Latin)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return True
    latin = sum(1 for c in letters if ord(c) < 0x250 or 0x1E00 <= ord(c) <= 0x1EFF)
    return latin / len(letters) >= 0.8


def _score(q_key, t_key):
    """0..1: how much a title looks like what was typed (both already normalised)."""
    if not q_key or not t_key:
        return 0.0
    if q_key == t_key:
        return 1.0
    ratio = difflib.SequenceMatcher(None, q_key, t_key).ratio()
    q_words = set(q_key.split())
    covered = len(q_words & set(t_key.split())) / len(q_words) if q_words else 0.0
    return max(ratio, 0.9 * covered)


def _clean(series):
    """[[(title, kind), ...], ...] without empty / repeated titles and without absurdly long alias lists."""
    out = []
    for titles in series or []:
        seen, kept = set(), []
        for text, kind in titles:
            text = text.strip() if isinstance(text, str) else ""
            key = (_norm(text), kind)
            if key[0] and key not in seen:
                seen.add(key)
                kept.append((text, kind))
        if kept:
            out.append(kept[:MAX_TITLES_PER_SERIES])
    return out


# --------------------------------------------------------------------------- the four services
# Each takes the typed text and returns a list of series; a series is a list of (title, kind).

def _request(method, url, **kwargs):
    r = requests.request(method, url, headers=HEADERS, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), **kwargs)
    r.raise_for_status()
    return r.json()


_ANILIST_QUERY = """
query ($search: String) {
  Page(perPage: 8) {
    media(search: $search, type: MANGA) { title { romaji english native } synonyms }
  }
}
"""


def _anilist(query):
    body = _request("POST", "https://graphql.anilist.co",
                    json={"query": _ANILIST_QUERY, "variables": {"search": query}})
    series = []
    for media in ((body.get("data") or {}).get("Page") or {}).get("media") or []:
        t = media.get("title") or {}
        titles = [(t.get("english"), "en"), (t.get("romaji"), "ro"), (t.get("native"), "native")]
        titles += [(s, "alt") for s in media.get("synonyms") or []]
        series.append(titles)
    return series


_NATIVE_LANGS = {"ja", "ko", "zh", "zh-hk", "zh-cn", "zh-tw"}


def _mangadex_kind(lang):
    lang = (lang or "").lower()
    if lang == "en":
        return "en"
    if lang.endswith("-ro"):          # ja-ro, ko-ro, zh-ro: the native title in English letters
        return "ro"
    if lang in _NATIVE_LANGS:
        return "native"
    return "xx"


def _mangadex(query):
    body = _request("GET", "https://api.mangadex.org/manga", params={"title": query, "limit": 8})
    series = []
    for item in body.get("data") or []:
        attrs = item.get("attributes") or {}
        titles = []
        for names in [attrs.get("title") or {}] + list(attrs.get("altTitles") or []):
            for lang, name in names.items():
                titles.append((name, _mangadex_kind(lang)))
        series.append(titles)
    return series


_JIKAN_KINDS = {"english": "en", "japanese": "native", "synonym": "alt", "default": "alt"}


def _jikan(query):
    body = _request("GET", "https://api.jikan.moe/v4/manga", params={"q": query, "limit": 8})
    series = []
    for item in body.get("data") or []:
        titles = [(t.get("title"), _JIKAN_KINDS.get((t.get("type") or "").lower(), "xx"))
                  for t in item.get("titles") or []]
        if not titles:
            titles = [(item.get("title_english"), "en"), (item.get("title"), "alt")]
        series.append(titles)
    return series


def _mangaupdates(query):
    body = _request("POST", "https://api.mangaupdates.com/v1/series/search",
                    json={"search": query, "perpage": 8})
    series = []
    for item in body.get("results") or []:
        record = item.get("record") or {}
        titles = [(record.get("title"), "alt")]
        titles += [(t.get("title"), "alt") for t in record.get("associated") or []]
        series.append(titles)
    return series


# The order is the services' own priority when titles tie. Tests replace this list.
SERVICES = [("anilist", _anilist), ("mangadex", _mangadex), ("jikan", _jikan), ("mangaupdates", _mangaupdates)]


# --------------------------------------------------------------------------- circuit breaker + asking

_state = threading.Lock()
_down_until = {}     # service name -> time.monotonic() until which it is skipped
_cache = {}          # normalised query -> (expires at, entries)
_inflight = {}       # normalised query -> Event set when the running lookup is finished
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="title-lookup")


def _is_down(name):
    with _state:
        return _down_until.get(name, 0.0) > time.monotonic()


def _mark_down(name, err):
    seconds = DOWN_CONNECT if isinstance(err, requests.ConnectionError) else DOWN_OTHER
    with _state:
        _down_until[name] = time.monotonic() + seconds
    logger.warning("title lookup: %s failed (%s: %s) -- skipped for %d s",
                   name, type(err).__name__, str(err)[:120], seconds)


def _mark_up(name):
    with _state:
        _down_until.pop(name, None)


def service_status():
    """{service: seconds it is still skipped} for the services that are currently down (diagnostics)."""
    now = time.monotonic()
    with _state:
        return {n: round(t - now) for n, t in _down_until.items() if t > now}


def _ask(name, func, query):
    """Ask one service. Returns (name, series) or (name, None) when it was skipped or failed. Never raises."""
    if _is_down(name):
        return name, None
    started = time.monotonic()
    try:
        series = _clean(func(query))
    except Exception as e:                      # network, HTTP, bad JSON ... all the same to us
        _mark_down(name, e)
        return name, None
    _mark_up(name)
    logger.info("title lookup: %s answered in %.1f s with %d series", name, time.monotonic() - started, len(series))
    return name, series


def _gather(query, deadline=DEADLINE):
    """Ask every service at the same time. {name: series} of those that had something in time."""
    pending = {_pool.submit(_ask, name, func, query) for name, func in SERVICES}
    answers = {}
    end = time.monotonic() + deadline
    grace_end = None
    while pending:
        stop = end if grace_end is None else min(end, grace_end)
        left = stop - time.monotonic()
        if left <= 0:
            break
        done, pending = wait(pending, timeout=left, return_when=FIRST_COMPLETED)
        for future in done:
            try:
                name, series = future.result()
            except Exception:
                continue
            if series:
                answers[name] = series
        if grace_end is None and len(answers) >= 2:
            grace_end = time.monotonic() + GRACE
    if pending:
        logger.info("title lookup: stopped waiting for %d service(s)", len(pending))
    return answers


# --------------------------------------------------------------------------- choosing the titles

def _merge(query, answers):
    """The titles of the series each service matched to the typed text -> {normalised title: entry}."""
    q_key = _norm(query)
    entries = {}
    for rank, (name, _func) in enumerate(SERVICES):
        series = answers.get(name)
        if not series:
            continue
        top, best = max(((max(_score(q_key, _norm(t)) for t, _k in s), s) for s in series), key=lambda x: x[0])
        if top < MIN_MATCH:
            logger.info("title lookup: %s has no series that looks like %r (best %.2f)", name, query, top)
            continue
        for text, kind in best:
            key = _norm(text)
            entry = entries.get(key)
            if entry is None:
                entry = entries[key] = {"title": text, "kinds": set(), "services": set(),
                                        "rank": rank, "order": len(entries)}
            entry["kinds"].add(kind)
            entry["services"].add(name)
    return entries


def _select(query, entries, want):
    q_key = _norm(query)

    def popular(entry):   # listed by the most services first, then the kind of title, then service order
        return (-len(entry["services"]), min(KIND_RANK[k] for k in entry["kinds"]), entry["rank"], entry["order"])

    others = [e for key, e in entries.items() if key != q_key]
    latin = sorted((e for e in others if _is_latin(e["title"])), key=popular)
    native = sorted((e for e in others if not _is_latin(e["title"])), key=popular)

    picked = []

    def take(kind):
        for e in latin:
            if kind in e["kinds"] and not any(e is p for p in picked):
                picked.append(e)
                return

    take("en")      # 1st extra: an English title that is not the typed one
    take("ro")      # 2nd extra: the native title in English letters
    picked += [e for e in latin if not any(e is p for p in picked)]
    picked += native
    return [query] + [e["title"] for e in picked[:max(0, want - 1)]]


def _entries_for(query, deadline):
    """The merged titles for this text: from the cache, or by one lookup that every caller shares."""
    key = _norm(query)
    while True:
        with _state:
            hit = _cache.get(key)
            if hit and hit[0] > time.monotonic():
                return hit[1]
            event = _inflight.get(key)
            leader = event is None
            if leader:
                event = _inflight[key] = threading.Event()
        if leader:
            break
        event.wait(deadline + 3)          # somebody else is already asking: wait for their answer
    try:
        entries = _merge(query, _gather(query, deadline))
        with _state:
            _cache[key] = (time.monotonic() + (CACHE_TTL if entries else EMPTY_TTL), entries)
            while len(_cache) > CACHE_MAX:
                _cache.pop(next(iter(_cache)))
        return entries
    finally:
        with _state:
            _inflight.pop(key, None)
        event.set()


def lookup_titles(query, want=3, deadline=DEADLINE):
    """[query, extra title, ...]: at most `want` titles, the typed one first. Just [query] when want <= 1."""
    query = (query or "").strip()
    if not query:
        return []
    want = max(1, min(int(want), MAX_WANT))
    if want == 1:
        return [query]
    titles = _select(query, _entries_for(query, deadline), want)
    logger.info("title lookup %r (want %d) -> %s", query, want, titles)
    return titles


def get_alternate_titles(query, timeout=None, max_titles=MAX_WANT - 1):
    """Older API: every alternate title except the typed one (at most max_titles)."""
    return lookup_titles(query, want=min(max_titles, MAX_WANT - 1) + 1)[1:]


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python title_lookup.py <title> [how many titles, default 3]")
        sys.exit(1)
    started = time.monotonic()
    found = lookup_titles(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3)
    print(f"{len(found)} title(s) in {time.monotonic() - started:.1f} s:")
    for t in found:
        print("  ", t)
    down = service_status()
    if down:
        print("services skipped from now on (seconds):", down)
