"""WebDexScans: Next.js site whose data lives in a separate PostgREST host (apidb.webdexscans.com).
Built from the site's own code and live API answers (2026-12-08). Tables: series(id,title,slug,cover_url,status,updated_at,view_count),
chapters(id,series_id,chapter_number,title,slug,is_premium,free_at), pages(chapter_id,page_number,image_url). image_url is a path on
https://webdexscans.com. The API key is the public read-only "anon" key the site sends to every visitor; if it is ever rotated the plugin
reads the new one from the site's own scripts. Chapters that are still locked (premium with no unlock date yet) are not listed."""
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

BASE = "https://webdexscans.com"
API = "https://apidb.webdexscans.com/rest/v1/"
_KEY = {"v": ""}   # filled on first use from the site's own page (see _refresh_key)
_KEY_RE = re.compile(r'"https://apidb\.webdexscans\.com"\s*,\s*[A-Za-z_$][\w$]*="(eyJ[\w\-\.]+)"')


def _refresh_key(session):
    """Read the current public key out of the site's own JavaScript (only when the stored one stops working)."""
    from common import HEADERS
    home = session.get(BASE + "/", headers=HEADERS, timeout=40).text
    for path in sorted(set(re.findall(r'(/_next/static/chunks/[^"\\]+\.js)', home))):
        try:
            js = session.get(BASE + path, headers=HEADERS, timeout=40).text
        except Exception:
            continue
        m = _KEY_RE.search(js)
        if m:
            _KEY["v"] = m.group(1)
            return True
        time.sleep(0.2)
    return False


def _api(table, params, session):
    import requests
    s = session or requests.Session()
    for attempt in range(2):
        h = {"apikey": _KEY["v"], "Authorization": "Bearer " + _KEY["v"]}
        r = s.get(API + table, params=params, headers=h, timeout=40)
        if r.status_code in (401, 403) and attempt == 0 and _refresh_key(s):
            continue
        r.raise_for_status()
        return r.json()
    return []


def _slug_of(url):
    m = re.search(r"/series/([^/?#]+)", url or "")
    return m.group(1) if m else None


def _card(row):
    e = {"title": row.get("title") or "", "url": "%s/series/%s" % (BASE, row["slug"])}
    if row.get("cover_url"):
        e["thumbnail"] = row["cover_url"]
    return e


def _search(query, session=None):
    q = re.sub(r"([\\%_])", r"\\\1", (query or "").strip())
    if not q:
        return []
    rows = _api("series", {"select": "title,slug,cover_url", "title": "ilike.*%s*" % q, "status": "neq.draft",
                           "order": "view_count.desc", "limit": "40"}, session)
    return [_card(r) for r in rows if r.get("slug") and r.get("title")]


def search(query, session=None, promote_alt_titles=False):
    from smart_search import smart_search as _generic
    return _generic(_search, query, session=session, promote_alt_titles=promote_alt_titles)


def _num(n):
    try:
        f = float(n)
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return str(n)


def chapter_list(url, session=None, *args, **kwargs):
    slug = _slug_of(url)
    if not slug:
        return []
    ser = _api("series", {"select": "id", "slug": "eq." + slug, "limit": "1"}, session)
    if not ser:
        return []
    rows = _api("chapters", {"select": "title,slug,chapter_number,is_premium,free_at", "series_id": "eq." + ser[0]["id"],
                             "order": "chapter_number.asc", "limit": "2000"}, session)
    now = datetime.now(timezone.utc)
    out = []
    for c in rows:
        if c.get("is_premium"):
            fa = c.get("free_at")
            try:
                unlocked = bool(fa) and datetime.fromisoformat(fa.replace("Z", "+00:00")) <= now
            except ValueError:
                unlocked = False
            if not unlocked:
                continue                                   # still paid-only: not listed
        out.append({"title": c.get("title") or ("Chapter %s" % _num(c.get("chapter_number"))),
                    "url": "%s/series/%s/%s" % (BASE, slug, c["slug"])})
    return out


def chapter_images(chapter_url, session=None):
    m = re.search(r"/series/([^/?#]+)/([^/?#]+)", chapter_url or "")
    if not m:
        return []
    sslug, cslug = m.group(1), m.group(2)
    ser = _api("series", {"select": "id", "slug": "eq." + sslug, "limit": "1"}, session)
    if not ser:
        return []
    ch = _api("chapters", {"select": "id", "series_id": "eq." + ser[0]["id"], "slug": "eq." + cslug, "limit": "1"}, session)
    if not ch:
        return []
    rows = _api("pages", {"select": "page_number,image_url", "chapter_id": "eq." + ch[0]["id"],
                          "order": "page_number.asc", "limit": "1000"}, session)
    return [(BASE + r["image_url"]) if str(r["image_url"]).startswith("/") else r["image_url"] for r in rows if r.get("image_url")]


def home(page=1, session=None):
    size = 24
    rows = _api("series", {"select": "title,slug,cover_url", "status": "neq.draft", "order": "updated_at.desc",
                           "limit": str(size), "offset": str((max(int(page), 1) - 1) * size)}, session)
    return [_card(r) for r in rows if r.get("slug") and r.get("title")]


SITE = {
    "id": "webdexscans",
    "name": "WebDexScans",
    "domain": "webdexscans.com",
    "color": "#5fbf7a",
    "search_fn": search,
    "chapter_list_fn": chapter_list,
    "chapter_images_fn": chapter_images,
    "home_fn": home,
}
