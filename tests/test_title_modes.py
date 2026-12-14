"""
Offline checks for the "Titles" search modes (direct / alt / custom).

    python tests/test_title_modes.py

Nothing here touches the network or a real site: the four title services and
the site's own search function are replaced by fakes. Covers
search_policy.py, title_lookup.py, smart_search.py and the two search
endpoints in server.py (/api/search/<id> and /api/source/<id>/search).
"""
import os
import re
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import requests

import search_policy
import smart_search
import title_lookup

KOREAN = "\uc804\uc9c0\uc801 \ub3c5\uc790 \uc2dc\uc810"     # the native (Hangul) title

# What AniList / MangaDex might answer for "omniscient reader": one series, a
# list of (title, kind) -- kind is en / ro (native title in English letters)
# / alt (synonym) / native (original script).
ORV = [[
    ("Omniscient Reader's Viewpoint", "en"),
    ("Jeonjijeok Dokja Sijeom", "ro"),
    (KOREAN, "native"),
    ("Omniscient Reader", "alt"),          # the same as what was typed -> must not come back as an "extra"
    ("ORV", "alt"),
]]
UNRELATED = [[("Totally Different Story", "en")]]


class SearchPolicyTests(unittest.TestCase):
    def test_default_is_direct(self):
        p = search_policy.SearchPolicy.from_args({})
        self.assertEqual((p.mode, p.want, p.promote), ("direct", 1, False))

    def test_alt_is_three_titles(self):
        p = search_policy.SearchPolicy.from_args({"titles": "alt"})
        self.assertEqual((p.mode, p.want, p.promote), ("alt", 3, True))

    def test_custom_count_is_clamped(self):
        make = lambda n: search_policy.SearchPolicy.from_args({"titles": "custom", "n": n}).want
        self.assertEqual(make("7"), 7)
        self.assertEqual(make("99"), 12)
        self.assertEqual(make("1"), 2)
        self.assertEqual(make("x"), 5)
        self.assertEqual(search_policy.SearchPolicy.from_args({"titles": "custom"}).want, 5)

    def test_old_alt_titles_flag_still_means_alt(self):
        self.assertEqual(search_policy.SearchPolicy.from_args({"alt_titles": "1"}).mode, "alt")
        self.assertEqual(search_policy.SearchPolicy.from_args({"alt_titles": "on"}).mode, "alt")
        self.assertEqual(search_policy.SearchPolicy.from_args({"titles": "bogus", "alt_titles": "1"}).mode, "alt")
        self.assertEqual(search_policy.SearchPolicy.from_args({"titles": "bogus"}).mode, "direct")
        # an explicit choice beats the old flag
        self.assertEqual(search_policy.SearchPolicy.from_args({"titles": "direct", "alt_titles": "1"}).mode, "direct")

    def test_nothing_set_means_direct(self):
        self.assertEqual(search_policy.current().mode, "direct")
        with search_policy.use(search_policy.SearchPolicy.make("alt")):
            self.assertEqual(search_policy.current().mode, "alt")
        self.assertEqual(search_policy.current().mode, "direct")


class TitleLookupTests(unittest.TestCase):
    def setUp(self):
        title_lookup._cache.clear()
        title_lookup._down_until.clear()
        self.calls = []

    def service(self, name, answer=None, error=None, delay=0.0):
        def fn(query):
            self.calls.append(name)
            if delay:
                time.sleep(delay)
            if error:
                raise error
            return answer or []
        return (name, fn)

    def lookup(self, services, query="omniscient reader", want=3):
        with mock.patch.object(title_lookup, "SERVICES", services):
            return title_lookup.lookup_titles(query, want=want)

    def test_typed_title_first_then_english_then_native_in_english_letters(self):
        got = self.lookup([self.service("anilist", ORV), self.service("mangadex", ORV)], want=3)
        self.assertEqual(got, ["omniscient reader", "Omniscient Reader's Viewpoint", "Jeonjijeok Dokja Sijeom"])

    def test_custom_count_and_native_script_last(self):
        got = self.lookup([self.service("anilist", ORV)], want=12)
        self.assertEqual(got[0], "omniscient reader")
        self.assertEqual(got[1], "Omniscient Reader's Viewpoint")
        self.assertEqual(got[2], "Jeonjijeok Dokja Sijeom")
        self.assertEqual(got[-1], KOREAN)                 # not much use on English sites -> last
        self.assertNotIn("Omniscient Reader", got)         # that is the typed title again
        self.assertEqual(len(got), len(set(t.lower() for t in got)))

    def test_want_limits_the_list(self):
        for want in (2, 3, 4):
            got = self.lookup([self.service("anilist", ORV)], query="omniscient reader", want=want)
            self.assertEqual(len(got), want)
            title_lookup._cache.clear()

    def test_want_one_never_asks_a_service(self):
        got = self.lookup([self.service("anilist", ORV)], want=1)
        self.assertEqual(got, ["omniscient reader"])
        self.assertEqual(self.calls, [])

    def test_unrelated_series_is_ignored(self):
        got = self.lookup([self.service("anilist", UNRELATED)], want=5)
        self.assertEqual(got, ["omniscient reader"])

    def test_all_services_failing_gives_just_the_typed_title(self):
        err = requests.ConnectionError("unreachable")
        got = self.lookup([self.service("anilist", error=err), self.service("jikan", error=err)], want=5)
        self.assertEqual(got, ["omniscient reader"])

    def test_failed_service_is_skipped_next_time(self):
        good = self.service("anilist", ORV)
        dead = self.service("jikan", error=requests.ConnectionError("unreachable"))
        self.lookup([good, dead], query="omniscient reader")
        self.assertIn("jikan", title_lookup.service_status())
        self.calls.clear()
        self.lookup([good, dead], query="another series entirely")
        self.assertNotIn("jikan", self.calls)

    def test_slow_service_does_not_hold_the_lookup(self):
        services = [self.service("anilist", ORV), self.service("mangadex", ORV),
                    self.service("jikan", ORV, delay=2.0)]
        with mock.patch.object(title_lookup, "GRACE", 0.2):
            started = time.monotonic()
            got = self.lookup(services, want=3)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.5, "waited for the slow service")
        self.assertEqual(len(got), 3)

    def test_one_lookup_serves_every_caller(self):
        services = [self.service("anilist", ORV, delay=0.3)]
        results = []

        def worker():
            results.append(title_lookup.lookup_titles("omniscient reader", want=3))

        with mock.patch.object(title_lookup, "SERVICES", services):
            threads = [threading.Thread(target=worker) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(self.calls.count("anilist"), 1)
        self.assertEqual(len(results), 6)
        self.assertTrue(all(r == results[0] for r in results))

    def test_second_lookup_comes_from_the_cache(self):
        services = [self.service("anilist", ORV)]
        self.lookup(services)
        self.lookup(services, want=5)           # a different size is served from the same lookup
        self.assertEqual(self.calls.count("anilist"), 1)

    def test_old_api_still_works(self):
        with mock.patch.object(title_lookup, "SERVICES", [self.service("anilist", ORV)]):
            extras = title_lookup.get_alternate_titles("omniscient reader", max_titles=2)
        self.assertEqual(extras, ["Omniscient Reader's Viewpoint", "Jeonjijeok Dokja Sijeom"])


class FakeSite:
    """A site whose own search only knows a few queries, so we can see which ones were really sent."""

    def __init__(self):
        self.queries = []
        self.catalog = {
            "omniscient reader": [{"title": "The Reader", "url": "https://x/reader", "thumbnail": None}],
            "Omniscient Reader's Viewpoint": [
                {"title": "ORV", "url": "https://x/orv", "thumbnail": None},
                {"title": "Another Thing", "url": "https://x/other", "thumbnail": None},
            ],
            "Jeonjijeok Dokja Sijeom": [{"title": "ORV", "url": "https://x/orv", "thumbnail": None}],
        }

    def search(self, query, session=None):
        self.queries.append(query)
        return [dict(r) for r in self.catalog.get(query, [])]


TITLES3 = ["omniscient reader", "Omniscient Reader's Viewpoint", "Jeonjijeok Dokja Sijeom"]


class SmartSearchTests(unittest.TestCase):
    def setUp(self):
        self.site = FakeSite()

    def run_search(self, policy, query="omniscient reader", titles=TITLES3):
        with mock.patch.object(title_lookup, "lookup_titles", return_value=list(titles)) as lookup:
            results = smart_search.smart_search(self.site.search, query, policy=policy)
        return results, lookup

    def test_direct_sends_one_request_and_no_lookup(self):
        policy = search_policy.SearchPolicy.make("direct")
        results, lookup = self.run_search(policy)
        lookup.assert_not_called()
        self.assertEqual(self.site.queries, ["omniscient reader"])
        self.assertEqual(policy.titles, ["omniscient reader"])
        self.assertEqual([r["title"] for r in results], ["The Reader"])

    def test_alt_searches_three_titles(self):
        policy = search_policy.SearchPolicy.make("alt")
        results, lookup = self.run_search(policy)
        lookup.assert_called_once_with("omniscient reader", want=3)
        self.assertEqual(self.site.queries[0], "omniscient reader")          # the typed one goes first
        self.assertCountEqual(self.site.queries, TITLES3)
        self.assertEqual(policy.titles, TITLES3)
        self.assertEqual(len(results), 3)                                    # the url found twice is kept once
        self.assertEqual(len({r["url"] for r in results}), 3)

    def test_custom_asks_for_its_count(self):
        policy = search_policy.SearchPolicy.make("custom", 4)
        _results, lookup = self.run_search(policy)
        lookup.assert_called_once_with("omniscient reader", want=4)

    def test_alt_only_results_that_look_like_no_searched_title_are_not_promoted(self):
        alt, _ = self.run_search(search_policy.SearchPolicy.make("alt"))
        self.assertEqual(alt[0]["title"], "The Reader")                      # the typed title's own (loose) match stays first
        self.assertCountEqual([r["title"] for r in alt[1:]], ["ORV", "Another Thing"])
        self.site = FakeSite()
        direct, _ = self.run_search(search_policy.SearchPolicy.make("direct"))
        self.assertEqual([r["title"] for r in direct], ["The Reader"])

    def test_failed_lookup_falls_back_to_the_typed_title(self):
        policy = search_policy.SearchPolicy.make("alt")
        with mock.patch.object(title_lookup, "lookup_titles", side_effect=RuntimeError("boom")):
            results = smart_search.smart_search(self.site.search, "omniscient reader", policy=policy)
        self.assertEqual(self.site.queries, ["omniscient reader"])
        self.assertEqual(policy.titles, ["omniscient reader"])
        self.assertEqual([r["title"] for r in results], ["The Reader"])

    def test_policy_travels_in_the_context(self):
        policy = search_policy.SearchPolicy.make("alt")
        with mock.patch.object(title_lookup, "lookup_titles", return_value=list(TITLES3)) as lookup:
            with search_policy.use(policy):
                smart_search.smart_search(self.site.search, "omniscient reader")
            lookup.assert_called_once_with("omniscient reader", want=3)
            lookup.reset_mock()
            smart_search.smart_search(self.site.search, "omniscient reader")  # outside use(): direct again
            lookup.assert_not_called()
        self.assertEqual(policy.titles, TITLES3)

    def test_rank_key_is_the_one_the_site_already_relied_on(self):
        key = smart_search._rank_key
        self.assertEqual(key("a b", "A  B"), (0, 0.0, 0.0))
        self.assertEqual(key("a b", "x a b y")[0], 1)
        self.assertEqual(key("a b", "b x a")[0], 2)
        self.assertEqual(key("a b", "x a")[0], 3)
        self.assertEqual(key("a b", "zzz")[0], 4)


class AltTitleRankingTests(unittest.TestCase):
    """What comes first when more than one title was searched.

    A site's own search pads every query with unrelated titles, so a result that an alt query
    merely RETURNED proves nothing; one that LOOKS like a searched title does.
    """

    TYPED = "na honjaman level up"            # the native name in English letters; the site lists the English title

    @staticmethod
    def ranked(titles, catalog, mode="custom"):
        def search(query, session=None):
            return [{"title": t, "url": "https://x/" + t.lower().replace(" ", "-"), "thumbnail": None}
                    for t in catalog.get(query, [])]

        policy = search_policy.SearchPolicy.make(mode, len(titles))
        with mock.patch.object(title_lookup, "lookup_titles", return_value=list(titles)):
            results = smart_search.smart_search(search, titles[0], policy=policy)
        return [r["title"] for r in results]

    def test_the_exact_title_an_alt_query_found_beats_the_filler_it_came_with(self):
        # Real data from ManhwaTop: the exact "Solo Leveling" used to land 4th, below the filler.
        titles = [self.TYPED, "Solo Leveling", "Ore dake Level Up na Ken"]
        catalog = {
            self.TYPED: ["Solo Leveling: Ragnarok", "Solo Leveling: Side Story", "Solo Leveling"],
            "Solo Leveling": ["Solo Leveling: Arise", "Solo Leveling: Ragnarok", "Solo Leveling: Side Story",
                              "Solo Leveling", "My Insanely Competent Underlings", "Heavenly Inquisition Sword"],
            "Ore dake Level Up na Ken": ["Solo Leveling"],
        }
        ranked = self.ranked(titles, catalog, mode="alt")
        self.assertEqual(ranked[:4], ["Solo Leveling", "Solo Leveling: Arise",
                                      "Solo Leveling: Ragnarok", "Solo Leveling: Side Story"])
        self.assertCountEqual(ranked[4:], ["My Insanely Competent Underlings", "Heavenly Inquisition Sword"])

    def test_more_titles_do_not_bury_it_either(self):
        # Custom mode used to put it 14th to 17th, below every "Level Up ..." the site had.
        titles = [self.TYPED, "Solo Leveling", "I Level Up Alone", "Only I Level Up"]
        catalog = {
            self.TYPED: ["Solo Leveling"],
            "Solo Leveling": ["Solo Leveling: Arise", "Solo Leveling", "Heavenly Inquisition Sword"],
            "I Level Up Alone": ["Level Up Alone", "Level Up with Skills", "Solo Leveling"],
            "Only I Level Up": ["Leveling Up, By Only Eating!", "Solo Leveling: Arise", "Appraiser Levels Up With Views"],
        }
        ranked = self.ranked(titles, catalog)
        self.assertEqual(ranked[0], "Solo Leveling")
        self.assertEqual(ranked[1], "Solo Leveling: Arise")
        self.assertEqual(ranked[-1], "Heavenly Inquisition Sword")        # the only one that looks like nothing

    def test_typed_exact_match_beats_an_alt_exact_match(self):
        titles = ["solo leveling", "Only I Level Up"]
        catalog = {
            "solo leveling": ["Solo Leveling: Ragnarok", "Solo Leveling"],
            "Only I Level Up": ["Only I Level Up", "Solo Leveling"],
        }
        self.assertEqual(self.ranked(titles, catalog),
                         ["Solo Leveling", "Only I Level Up", "Solo Leveling: Ragnarok"])

    def test_a_series_the_site_only_knows_by_an_alt_title_beats_loose_matches(self):
        titles = ["omniscient reader", "Jeonjijeok Dokja Sijeom"]
        catalog = {
            "omniscient reader": ["The Reader"],
            "Jeonjijeok Dokja Sijeom": ["Jeonjijeok Dokja Sijeom"],
        }
        self.assertEqual(self.ranked(titles, catalog), ["Jeonjijeok Dokja Sijeom", "The Reader"])

    def test_what_an_alt_query_merely_returned_is_not_promoted(self):
        titles = ["omniscient reader", "Omniscient Reader's Viewpoint"]
        catalog = {
            "omniscient reader": ["The Reader"],
            "Omniscient Reader's Viewpoint": ["Another Thing"],
        }
        self.assertEqual(self.ranked(titles, catalog), ["The Reader", "Another Thing"])

    def test_an_acronym_alt_title_only_counts_as_an_exact_match(self):
        titles = ["omniscient reader", "ORV"]
        catalog = {
            "omniscient reader": ["The Reader"],
            "ORV": ["Sorvino Chronicles", "ORV"],        # "orv" is inside "sorvino", which means nothing
        }
        self.assertEqual(self.ranked(titles, catalog), ["ORV", "The Reader", "Sorvino Chronicles"])

    def test_with_one_title_it_is_the_plain_rank_key(self):
        for title in ("A  B", "x a b y", "b x a", "x a", "zzz"):
            self.assertEqual(smart_search._rank_key_any(["a b"], title), smart_search._rank_key("a b", title))


class EndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server
        cls.server = server
        cls.client = server.app.test_client()

    def setUp(self):
        self.site = FakeSite()

        def search_fn(query, session=None, promote_alt_titles=False):
            return smart_search.smart_search(self.site.search, query, session=session,
                                             promote_alt_titles=promote_alt_titles)

        def plain_fn(query, session=None, promote_alt_titles=False):      # a scraper that never uses smart_search
            return [{"title": "Plain", "url": "https://x/plain", "thumbnail": None}]

        # verified=False keeps these fakes out of site_health's real data
        sites = {
            "fake": {"id": "fake", "name": "Fake", "verified": False, "search_fn": search_fn},
            "plain": {"id": "plain", "name": "Plain", "verified": False, "search_fn": plain_fn},
        }
        patcher = mock.patch.dict(self.server.SITES_BY_ID, sites)
        patcher.start()
        self.addCleanup(patcher.stop)
        lookup = mock.patch.object(title_lookup, "lookup_titles", return_value=list(TITLES3))
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def get(self, url):
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        return res.get_json()

    def test_default_is_direct(self):
        for base in ("/api/search/fake", "/api/source/fake/search"):
            self.site.queries.clear()
            data = self.get(f"{base}?q=omniscient+reader")
            self.assertEqual(data["titles"], ["omniscient reader"], base)
            self.assertEqual(self.site.queries, ["omniscient reader"], base)
            self.assertEqual([r["title"] for r in data["results"]], ["The Reader"], base)
        self.lookup.assert_not_called()

    def test_alt(self):
        for base in ("/api/search/fake", "/api/source/fake/search"):
            self.site.queries.clear()
            data = self.get(f"{base}?q=omniscient+reader&titles=alt")
            self.assertEqual(data["titles"], TITLES3, base)
            self.assertCountEqual(self.site.queries, TITLES3, base)
            self.assertEqual(data["results"][0]["title"], "The Reader", base)
        self.lookup.assert_called_with("omniscient reader", want=3)

    def test_custom_count_reaches_the_lookup(self):
        self.get("/api/search/fake?q=omniscient+reader&titles=custom&n=4")
        self.lookup.assert_called_with("omniscient reader", want=4)
        self.get("/api/source/fake/search?q=omniscient+reader&titles=custom&n=50")
        self.lookup.assert_called_with("omniscient reader", want=12)

    def test_old_flag_is_alt(self):
        data = self.get("/api/search/fake?q=omniscient+reader&alt_titles=1")
        self.assertEqual(data["titles"], TITLES3)

    def test_site_without_smart_search_reports_no_titles(self):
        data = self.get("/api/search/plain?q=whatever&titles=alt")
        self.assertEqual(data["titles"], [])
        self.assertEqual(len(data["results"]), 1)

    def test_missing_q_is_a_400(self):
        self.assertEqual(self.client.get("/api/search/fake?titles=alt").status_code, 400)
        self.assertEqual(self.client.get("/api/source/fake/search?titles=alt").status_code, 400)


class PageWiringTests(unittest.TestCase):
    """The selector's pieces have to line up: titles.js, the two pages and the scripts that use it."""

    def read(self, name):
        with open(os.path.join(ROOT, "static", name), encoding="utf-8") as f:
            return f.read()

    def script_order(self, page):
        return re.findall(r'<script src="([^"]+)"', self.read(page))

    def test_titles_js_comes_first(self):
        for page, user in (("index.html", "app.js"), ("source.html", "source.js")):
            order = self.script_order(page)
            self.assertIn("titles.js", order, page)
            self.assertLess(order.index("titles.js"), order.index(user), page)

    def test_mount_points_exist(self):
        for page in ("index.html", "source.html"):
            html = self.read(page)
            self.assertIn('id="title-mode"', html, page)
            self.assertIn('id="title-mode-note"', html, page)

    def test_every_titlemode_call_is_exported(self):
        block = re.search(r"window\.TitleMode\s*=\s*\{(.*?)\}", self.read("titles.js"), re.S).group(1)
        exported = set(re.findall(r"\w+", block))
        for script in ("app.js", "source.js"):
            used = set(re.findall(r"TitleMode\.(\w+)", self.read(script)))
            self.assertTrue(used, script)
            self.assertEqual(used - exported, set(), f"{script} calls TitleMode functions that titles.js doesn't export")

    def test_old_toggle_is_gone(self):
        for name in ("index.html", "app.js", "source.js", "style.css"):
            text = self.read(name)
            for old in ("altTitlesOn", "altTitlesToggle", "alt-titles-toggle"):
                self.assertNotIn(old, text, f"{name} still uses {old}")
        for name in ("app.js", "source.js"):          # the server still understands ?alt_titles=1; the pages must not send it
            self.assertNotIn("alt_titles", self.read(name), name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
