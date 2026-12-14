"""
How many titles one search tries. The user picks it in the UI (the "Titles" selector next to the
search box), the page sends it as ?titles=direct|alt|custom&n=<count>, and server.py hands it to
smart_search() through a context variable, so none of the site scrapers has to change its
search_fn(query, session=None, promote_alt_titles=False) signature.

  direct   the title exactly as typed, ONE request per site, no title lookup at all. This is the
           default: it is the fastest and it trusts the site's own search.
  alt      the typed title + one English alternative + the native title in English letters (3).
  custom   the typed title + the most popular other titles, <count> in total (2..12). Slowest.

smart_search() writes the titles it really searched into policy.titles, so the server can send
them back to the page (shown as a tooltip on each site row).
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

MODES = ("direct", "alt", "custom")
ALT_COUNT = 3
CUSTOM_MIN = 2
CUSTOM_MAX = 12
CUSTOM_DEFAULT = 5


@dataclass
class SearchPolicy:
    mode: str = "direct"
    count: int = 1                                   # titles to search, the typed one included
    titles: list = field(default_factory=list)       # filled in by smart_search(): what it searched

    @property
    def want(self):
        return 1 if self.mode == "direct" else self.count

    @property
    def promote(self):
        """The alternative titles count in the ranking: a result is placed by its best match against any title that was searched."""
        return self.mode != "direct"

    @classmethod
    def make(cls, mode="direct", count=None):
        if mode == "alt":
            return cls("alt", ALT_COUNT)
        if mode == "custom":
            try:
                n = int(count)
            except (TypeError, ValueError):
                n = CUSTOM_DEFAULT
            return cls("custom", max(CUSTOM_MIN, min(CUSTOM_MAX, n)))
        return cls("direct", 1)

    @classmethod
    def from_args(cls, args):
        """args: flask's request.args (anything with .get). The old ?alt_titles=1 still means 'alt'."""
        mode = (args.get("titles") or "").strip().lower()
        if mode not in MODES:
            legacy = (args.get("alt_titles") or "").strip().lower() in ("1", "true", "on")
            mode = "alt" if legacy else "direct"
        return cls.make(mode, args.get("n"))


_current = ContextVar("manga_dl_search_policy", default=None)


def current():
    """The policy of the search being served; a fresh 'direct' one when nobody set any (training.py, CLIs)."""
    return _current.get() or SearchPolicy()


@contextmanager
def use(policy):
    token = _current.set(policy)
    try:
        yield policy
    finally:
        _current.reset(token)
