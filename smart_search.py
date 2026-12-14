"""
Generic, site-agnostic "smart search" wrapper.

Any site module's plain search(query, session=None) -> [{"title", "url",
"thumbnail"}, ...] can be handed to smart_search() here to get, uniformly
across every site:

  1. the title as typed, run once -- ALWAYS. This is all the default
     ("direct") mode does: one request per site, no title lookup, no word
     splitting. It trusts the site's own search, which makes it the fastest.
  2. alt-title fan-out -- only in the "alt" and "custom" modes (see
     search_policy.py, chosen in the UI). title_lookup.lookup_titles() returns
     the typed title plus up to N-1 other titles of the same series (an English
     one, the native one in English letters, ...) and every extra title is
     searched on its own, all at the same time. Catches a series that a site
     only indexes under another name.
  3. merge by url, first-seen wins -- so a result that already carries a
     thumbnail from its own site's native search response is never
     silently overwritten by a later, thumbnail-less duplicate of the same
     url turning up from a different query variant.
  4. re-rank everything by text similarity to the titles that were searched,
     so the actual best match rises to the top regardless of which query
     variant or which site's own ranking happened to surface it. A result is
     placed by its best match against ANY searched title (_rank_key_any), so
     the series' exact title wins whichever title it matched, and the filler
     that a site's fuzzy search pads an alt query with sinks instead of
     climbing past it.

The word-by-word fan-out that used to run on every search (each word of the
query searched on its own, which made one search 10-20 requests per site) is
gone from the defaults; word_fan_out=True still exists but nothing passes it.

Deliberately uncapped: every distinct result found across every query
variant tried is kept and returned. Nothing is discarded here -- capping
or windowing what's actually rendered is the frontend's job (see
static/app.js's batch-reveal), not something a scraper-layer function
should silently do.

This logic used to live duplicated inside madara.smart_search() only.
Every site module -- Madara-based or not -- now gets the same behavior
by calling smart_search() here with its own plain search function.
"""
import difflib
from concurrent.futures import ThreadPoolExecutor

import search_policy
import title_lookup
from common import get_logger

logger = get_logger("smart_search")

# Caps how many extra queries (alt titles, or words when word_fan_out is on)
# run at once per site. These are independent network round-trips with no
# ordering dependency on each other, so running them concurrently is a pure
# win; a small pool keeps one site from being hit by a dozen simultaneous
# requests (rate-limit risk).
MAX_FANOUT_WORKERS = 6

# How the ranking treats the alt titles (see _rank_key_any). A match on an alt
# title ranks ALT_TITLE_STEP of a tier behind the same match on the typed one.
# An alt title shorter than ALT_TITLE_MIN_LEN characters (an acronym such as
# "ORV") only counts when a result is exactly that: as a plain substring it
# would match unrelated titles.
ALT_TITLE_STEP = 0.5
ALT_TITLE_MIN_LEN = 4

# The title lookup (alt / custom modes) runs here while the typed title is
# being searched, so its few network calls overlap instead of adding up.
_LOOKUP_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="smart-search")


def _extra_titles(query, want):
    """[query, extra title, ...]; just [query] when the lookup fails -- it must never break a search."""
    try:
        return title_lookup.lookup_titles(query, want=want)
    except Exception as e:
        logger.warning("smart_search: alternate-title lookup failed for %r: %s", query, e)
        return [query]


def smart_search(search_fn, query, session=None, word_fan_out=False, max_results=None,
                  promote_alt_titles=False, policy=None):
    """
    search_fn: a site module's plain search(query, session=None) ->
        [{"title": str, "url": str, "thumbnail": str | None}, ...]
        For a site module whose search() takes extra args (e.g. Madara's
        search(base_url, query, session=None)), pass a small wrapper/
        partial that closes over those, e.g.:
            smart_search(lambda q, session=None: madara.search(base_url, q, session=session), query)

    policy: which titles to search (search_policy.SearchPolicy). Left out, the
        policy of the request being served is used (server.py sets it from the
        page's ?titles=direct|alt|custom&n=..), and 'direct' when there is none.
        The titles really searched are written to policy.titles.

    promote_alt_titles: when True, the ranking counts every title that was
        searched: a result is placed by its best match against ANY of them (a
        match on an alt title ranks just behind the same match on the typed
        title), so a series the site only knows under another name still comes
        out on top. Off, only the typed title counts. Switched on automatically
        in the alt and custom modes; with one title (the default mode) it
        changes nothing. A result is never promoted merely because an alt query
        returned it -- that is how the site's own fuzzy filler used to climb
        above the exact match.

    Returns the same result shape, merged/deduped by url and ranked by
    similarity to what was searched. Uncapped unless max_results is given.
    """
    policy = policy or search_policy.current()
    promote_alt_titles = promote_alt_titles or policy.promote

    seen = {}

    def add_results(results):
        for r in results or []:
            url = r.get("url")
            if url and url not in seen:
                seen[url] = r

    def _safe_call(q):
        # One query variant failing (site rate-limits us, a single request
        # times out, etc.) should never take down the other variants of the
        # same search -- log it and move on.
        try:
            return search_fn(q, session=session)
        except Exception as e:
            logger.warning("smart_search: search_fn failed for %r: %s", q, e)
            return []

    fn_name = getattr(search_fn, "__module__", None) or getattr(search_fn, "__name__", "search_fn")
    logger.info("smart_search start: query=%r fn=%s titles=%s", query, fn_name, policy.mode)

    lookup = _LOOKUP_POOL.submit(_extra_titles, query, policy.want) if policy.want > 1 else None

    # The typed title always runs first, alone -- it's the single most
    # important variant (most likely to be an exact or near-exact match), and
    # running it first means if an extra title later finds the same url, the
    # typed one's copy (often richer -- e.g. carries the site's own thumbnail)
    # is what's kept by "first-seen wins".
    add_results(_safe_call(query))

    # The extra queries besides the typed one: the words (legacy -- nothing
    # passes word_fan_out any more) and the alt titles.
    fanout_queries = []
    if word_fan_out:
        words = [w for w in query.split() if len(w) > 2]
        logger.debug("smart_search word fan-out for %r: %s", query, words)
        fanout_queries.extend(words)

    titles = [query]
    if lookup is not None:
        titles = lookup.result() or [query]
        logger.info("smart_search titles for %r: %s", query, titles)
        fanout_queries.extend(titles[1:])
    policy.titles = titles

    # Run every extra query concurrently rather than one-by-one. executor.map
    # preserves submission order in the results it yields (even though the
    # underlying requests may finish in any order), so the merge below stays
    # deterministic.
    if fanout_queries:
        with ThreadPoolExecutor(max_workers=min(MAX_FANOUT_WORKERS, len(fanout_queries))) as executor:
            for results in executor.map(_safe_call, fanout_queries):
                add_results(results)

    # The titles a result is compared with: every one that was searched when
    # the alt titles count, otherwise just the typed one.
    rank_titles = titles if promote_alt_titles else [query]

    def _key(r):
        return _rank_key_any(rank_titles, r["title"])

    ranked = sorted(seen.values(), key=_key)
    logger.info(
        "smart_search(%r) -> %d unique result(s) after merge; top 5: %s",
        query, len(ranked), [(r["title"], _key(r)) for r in ranked[:5]]
    )
    return ranked if max_results is None else ranked[:max_results]


def _rank_key(query, title):
    """
    Tiered relevance ranking of one result title against one searched title,
    most to least relevant:

      Tier 0 -- exact match: title equals the query exactly (case/
                whitespace-insensitive). The perfect match.
      Tier 1 -- contains the full query as one contiguous phrase (e.g.
                query "omniscient reader" inside title "Omniscient
                Reader's Viewpoint"). Within this tier, a title that's
                *mostly* the query (less extra text around it) ranks
                above a title where the query is a small fragment of a
                much longer title.
      Tier 2 -- every word in the query appears somewhere in the title,
                just not as one unbroken phrase (e.g. query "omniscient
                reader" vs title "The Omniscient Undercover Reader").
      Tier 3 -- some but not all query words appear in the title. Ranked
                by how many words matched -- more matched words wins.
      Tier 4 -- no word overlap with the query at all. Ranked last by
                leftover text similarity, since there's no word overlap
                left to compare.

    Returns a tuple sortable ascending (lower = more relevant), so
    `sorted(results, key=lambda r: _rank_key(query, r["title"]))` puts the
    best match first. smart_search() compares a result with every title it
    searched through _rank_key_any(), which adds half a tier to a match on an
    alt title, so the tier slot can be a float as well as an int -- tuple
    comparison in Python works fine across the two.
    """
    q_norm = " ".join(query.lower().split())
    t_norm = " ".join(title.lower().split())

    if q_norm == t_norm:
        return (0, 0.0, 0.0)

    if q_norm and q_norm in t_norm:
        # Prefer a tighter match: query makes up more of the title.
        tightness = len(q_norm) / len(t_norm) if t_norm else 0.0
        return (1, -tightness, 0.0)

    q_words = set(q_norm.split())
    t_words = set(t_norm.split())
    matched = q_words & t_words

    if q_words and matched == q_words:
        coverage = len(matched) / len(t_words) if t_words else 0.0
        return (2, -coverage, 0.0)

    if matched:
        return (3, -len(matched), 0.0)

    # No word overlap at all -- fall back to text similarity purely to
    # keep this tier's own internal ordering stable/sensible.
    similarity = difflib.SequenceMatcher(None, q_norm, t_norm).ratio()
    return (4, -similarity, 0.0)


def _rank_key_any(titles, title):
    """
    Sort key of a result called `title` when `titles` were searched (the typed
    one first): its best _rank_key against any of them.

    A match on an alt title ranks ALT_TITLE_STEP of a tier behind the same
    match on the typed title, so the typed title wins a tie, yet the exact
    title of the series (tier 0.5) still beats a phrase match on the typed one
    (tier 1) and a loose word match (tier 3). The third slot says which title
    matched (0 = typed), which only breaks ties. An alt title shorter than
    ALT_TITLE_MIN_LEN only counts when the result is exactly that.

    Where the typed title is not the one the site uses (the user typed the
    romanised native name, the site lists the English one), the exact title
    that an alt query found comes first. What an alt query merely returned,
    without looking like any searched title, is NOT lifted: it is judged by
    the same overlap rules as everything else, so a site's unrelated filler
    cannot climb past the real match. With one title this is exactly _rank_key.
    """
    best = None
    for i, searched in enumerate(titles):
        key = _rank_key(searched, title)
        if i:
            if key[0] and len(" ".join(searched.split())) < ALT_TITLE_MIN_LEN:
                continue
            key = (key[0] + ALT_TITLE_STEP, key[1], float(i))
        if best is None or key < best:
            best = key
    return best
