"""Cloudflare / "couldn't be reached" handling for every site request, modelled on Kotatsu.

Kotatsu (Android) does four things, and this module does the first three for manga_dl:
  1. every response is checked for a Cloudflare challenge; the result is a typed error tagged with the site
     (CloudFlareProtected = "a captcha / check must be solved", CloudFlareBlocked = "the server refuses you");
  2. the cookies the user earned by solving the check (cf_clearance ...) are kept per site, together with the
     User-Agent they were earned with (the cookie only works with that exact User-Agent), and sent on every later request;
  3. the state of each site (ok / captcha / blocked / unreachable) is remembered so the UI can show "Couldn't be reached"
     or a "Solve" button on its tile;
  4. (separate piece, not here) the solve window that opens the site and calls save_clearance().

It works by wrapping requests.Session.request once (install()), so the ~100 places in server.py, madara.py, the plugins ...
that call session.get() need no change. The errors subclass requests.RequestException, so every existing
`except requests.RequestException` keeps treating them as an ordinary failed request.
"""
import json
import os
import re
import threading
import time
from urllib.parse import urlsplit

import requests

COOKIE_FILE = os.path.join(os.environ.get("MANGA_DL_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"), "site_cookies.json")

OK, CAPTCHA, BLOCKED, UNREACHABLE = "ok", "captcha", "blocked", "unreachable"


class SiteError(requests.RequestException):
    """A request to a site failed in a way the UI can explain. .site is the host, .url the address, .state one of the constants."""
    state = UNREACHABLE

    def __init__(self, url, message=None, response=None):
        self.url = url
        self.site = host_of(url)
        super().__init__(message or f"{self.site}: {self.state}", response=response)


class CloudFlareProtected(SiteError):
    state = CAPTCHA

    def __init__(self, url, response=None):
        super().__init__(url, f"{host_of(url)} needs a Cloudflare check to be solved", response)


class CloudFlareBlocked(SiteError):
    state = BLOCKED

    def __init__(self, url, response=None):
        super().__init__(url, f"{host_of(url)} refused the request (blocked by the server)", response)


class SiteUnreachable(SiteError):
    state = UNREACHABLE

    def __init__(self, url, reason=""):
        super().__init__(url, f"{host_of(url)} could not be reached" + (f" ({reason})" if reason else ""))


def host_of(url):
    url = url or ""
    if "://" not in url:
        url = "//" + url.strip().lstrip("/")             # a bare 'example.com' or 'example.com/path'
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


# ---- recognising a challenge ---------------------------------------------------------------------------------------------------
_CHALLENGE_BODY = re.compile(r"Just a moment\.\.\.|__cf_chl|cf-browser-verification|challenge-platform|Checking your browser|Verifying you are human", re.I)
_BLOCKED_BODY = re.compile(r"Error 1020|Access denied|Sorry, you have been blocked|Error 1006|Error 1015", re.I)


def classify(response):
    """CAPTCHA, BLOCKED or None for a requests.Response."""
    status = response.status_code
    headers = response.headers
    cf = "cloudflare" in (headers.get("server", "") or "").lower() or "cf-ray" in headers
    if (headers.get("cf-mitigated", "") or "").lower() == "challenge":
        return CAPTCHA
    if status not in (403, 429, 503) and not (status == 200 and cf):
        return None
    head = ""
    try:
        head = response.content[:30000].decode("utf-8", "ignore")
    except Exception:
        pass
    if _BLOCKED_BODY.search(head) and cf:
        return BLOCKED
    if _CHALLENGE_BODY.search(head) and (cf or status in (403, 503)):
        # a real page never has this at the top; a 200 page that merely mentions it somewhere low is not a challenge
        if status == 200 and not re.search(r"<title>\s*Just a moment|__cf_chl|Checking your browser", head, re.I):
            return None
        return CAPTCHA
    return None


# ---- remembered cookies (per site) ---------------------------------------------------------------------------------------------
_lock = threading.RLock()
_store = None            # {host: {"ua": str, "saved": float, "cookies": [{"name","value","domain","path","secure","expires"}]}}
_state = {}              # {host: {"state": str, "url": str, "t": float, "error": str}}


_store_mtime = None      # mtime of COOKIE_FILE when _store was read, so a clearance saved by another process (solve window, a script) is picked up


def _file_mtime():
    try:
        return os.path.getmtime(COOKIE_FILE)
    except OSError:
        return None


def _load():
    global _store, _store_mtime
    if _store is None or _file_mtime() != _store_mtime:
        _store_mtime = _file_mtime()
        try:
            with open(COOKIE_FILE, encoding="utf-8") as f:
                _store = json.load(f)
        except (OSError, ValueError):
            _store = {}
    return _store


def _save():
    os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
    tmp = COOKIE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_store, f, indent=1)
    os.replace(tmp, COOKIE_FILE)
    global _store_mtime
    _store_mtime = _file_mtime()


def save_clearance(url, cookies, user_agent):
    """Keep what a solve window earned. cookies = list of dicts with name, value and optionally domain/path/secure/expires."""
    h = host_of(url)
    if not h or not cookies or not (user_agent or "").strip():
        return False                                     # a cookie without the identity it was earned under is useless: Cloudflare refuses the mismatch
    with _lock:
        _load()[h] = {"ua": user_agent.strip(), "saved": time.time(), "cookies": [dict(c) for c in cookies if c.get("name")]}
        _save()
        _state[h] = {"state": OK, "url": url, "t": time.time(), "error": ""}
    return True


def forget(url_or_host):
    h = host_of(url_or_host) or url_or_host
    with _lock:
        _load().pop(h, None)
        _save()
        _state.pop(h, None)


def stored(host):
    with _lock:
        return _load().get(host_of(host) or host)


def clearance_user_agent(url):
    s = stored(host_of(url))
    return (s or {}).get("ua") or None


def state_of(url_or_host):
    """The last known state of a site: {"state", "url", "t", "error"} or None when nothing has gone wrong or right yet."""
    with _lock:
        return dict(_state.get(host_of(url_or_host) or url_or_host) or {}) or None


def states():
    with _lock:
        return {h: dict(v) for h, v in _state.items()}


def _note(url, state, error=""):
    with _lock:
        _state[host_of(url)] = {"state": state, "url": url, "t": time.time(), "error": error}


# ---- the wrapper around Session.request ---------------------------------------------------------------------------------------
_orig_request = None


def _apply_stored(session, method, url, kwargs):
    entry = stored(host_of(url))
    if not entry:
        return
    now = time.time()
    for c in entry["cookies"]:
        exp = c.get("expires")
        if exp and exp < now:
            continue
        session.cookies.set(c["name"], c["value"], domain=c.get("domain") or host_of(url), path=c.get("path") or "/")
    ua = entry.get("ua")
    if ua:                                           # the clearance cookie is tied to this exact User-Agent: always send it for this site
        headers = {k: v for k, v in dict(kwargs.get("headers") or {}).items() if k.lower() != "user-agent"}
        headers["User-Agent"] = ua
        kwargs["headers"] = headers


# ---- Chrome-like connection for sites we hold a clearance for ----------------------------------------------------------------
# Cloudflare also looks at HOW the client connects (TLS / HTTP2 fingerprint). Plain `requests` is refused even with a valid
# cf_clearance cookie + User-Agent, so for a site with a saved clearance the request goes through curl_cffi, which connects like Chrome 124
# (the solve window's User-Agent says Chrome/124). Falls back to plain requests when curl_cffi is not installed.
IMPERSONATE = "chrome124"
_CHROME_TARGETS = [99, 100, 101, 104, 107, 110, 116, 119, 120, 123, 124, 131, 136, 142, 145, 146, 150, 151, 152]


def impersonation_for(user_agent):
    """The newest curl_cffi Chrome profile that is not newer than the Chrome/Edge major version in this User-Agent."""
    m = re.search(r"Chrome/(\d+)", user_agent or "")
    if not m:
        return IMPERSONATE
    major = int(m.group(1))
    best = max([t for t in _CHROME_TARGETS if t <= major] or [124])
    return "chrome%d" % best


def _curl_available():
    try:
        import curl_cffi  # noqa: F401
        return True
    except ImportError:
        return False


def _curl_request(session, method, url, kwargs, entry):
    from curl_cffi import requests as cr
    now = time.time()
    cookies = {}
    for c in session.cookies:
        cookies[c.name] = c.value
    for c in entry["cookies"]:
        if c.get("expires") and c["expires"] < now:
            continue
        cookies[c["name"]] = c["value"]
    headers = {k: v for k, v in dict(kwargs.get("headers") or {}).items() if k.lower() not in ("accept-encoding", "connection", "content-length")}
    timeout = kwargs.get("timeout") or 30
    if isinstance(timeout, tuple):
        timeout = max(timeout)
    try:
        r = cr.request(method, url, headers=headers, params=kwargs.get("params"), data=kwargs.get("data"), json=kwargs.get("json"),
                       cookies=cookies, timeout=timeout, allow_redirects=kwargs.get("allow_redirects", True),
                       impersonate=impersonation_for(entry.get("ua")), verify=kwargs.get("verify", True))
    except Exception as e:                                    # curl errors: timeouts, DNS, TLS ...
        msg = str(e)
        if "timed out" in msg.lower() or "timeout" in msg.lower():
            raise requests.Timeout(msg)
        raise requests.ConnectionError(msg)
    resp = requests.Response()
    resp.status_code = r.status_code
    resp._content = r.content
    resp._content_consumed = True
    resp.url = str(r.url)
    resp.reason = getattr(r, "reason", "") or ""
    resp.encoding = r.encoding
    hdrs = requests.structures.CaseInsensitiveDict(dict(r.headers))
    hdrs.pop("Content-Encoding", None)                        # curl already decoded the body
    resp.headers = hdrs
    resp.request = requests.Request(method, url).prepare()
    return resp


_IMG_PATH = re.compile(r"\.(?:jpe?g|png|webp|gif|avif)$", re.I)


def _bridge_response(method, url, kwargs):
    """Fetch url through the browser extension (bridge.py) when one is connected. Returns a requests.Response or None."""
    try:
        import bridge
        if not bridge.connected():
            return None
        full = url
        if kwargs.get("params"):
            from urllib.parse import urlencode, urlparse
            full = url + ("&" if "?" in url else "?") + urlencode(kwargs["params"], doseq=True)
        from urllib.parse import urlparse as _up
        binary = bool(_IMG_PATH.search(_up(full).path))
        r = bridge.fetch(full, method=method, data=kwargs.get("data"), binary=binary)
    except Exception:
        return None
    if not r:
        return None
    resp = requests.Response()
    resp.status_code = int(r.get("status") or 200)
    resp._content = bridge.decode_body(r)
    try:                                     # keep the last few pages fetched through the browser, for debugging a parser
        if not r.get("data"):
            d = os.path.join(os.path.dirname(COOKIE_FILE), "bridge_dump")
            os.makedirs(d, exist_ok=True)
            safe = re.sub(r"[^A-Za-z0-9]+", "_", full.split("://", 1)[-1])[:100]
            with open(os.path.join(d, safe + ".html"), "wb") as f:
                f.write(resp._content)
    except Exception:
        pass
    resp._content_consumed = True
    resp.url = r.get("url") or full
    resp.encoding = "utf-8"
    resp.headers = requests.structures.CaseInsensitiveDict({"Content-Type": r.get("ct") or "text/html; charset=utf-8"})
    resp.request = requests.Request(method, full).prepare()
    return resp


def _wrapped(self, method, url, *args, **kwargs):
    if kwargs.pop("netguard_skip", False):
        return _orig_request(self, method, url, *args, **kwargs)
    try:
        _apply_stored(self, method, url, kwargs)
    except Exception:
        pass                                          # never let the bookkeeping break a request
    try:
        entry = stored(host_of(url))
        if entry and not args and _curl_available():
            resp = _curl_request(self, method, url, kwargs, entry)
        else:
            resp = _orig_request(self, method, url, *args, **kwargs)
    except (requests.ConnectionError, requests.Timeout) as e:
        _note(url, UNREACHABLE, str(e)[:200])
        raise
    kind = classify(resp)
    if kind in (CAPTCHA, BLOCKED) and not kwargs.get("netguard_nobridge"):
        alt = _bridge_response(method, url, kwargs)     # the Companion extension fetches it through the person's real browser
        if alt is not None:
            _note(url, OK)
            return alt
    if kind == CAPTCHA:
        _note(url, CAPTCHA)
        raise CloudFlareProtected(url, response=resp)
    if kind == BLOCKED:
        _note(url, BLOCKED)
        raise CloudFlareBlocked(url, response=resp)
    if resp.status_code < 500:
        _note(url, OK)
    return resp


def install():
    """Wrap requests.Session.request (idempotent). Call once, before the server starts."""
    global _orig_request
    if _orig_request is not None:
        return False
    _orig_request = requests.Session.request
    requests.Session.request = _wrapped
    return True


def uninstall():
    global _orig_request
    if _orig_request is not None:
        requests.Session.request = _orig_request
        _orig_request = None
