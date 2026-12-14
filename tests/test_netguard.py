"""Offline test of netguard.py against a tiny local server that imitates Cloudflare. Plain script (no pytest needed):
  python -B tests\\test_netguard.py
"""
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import requests
import netguard

CHALLENGE = b"<html><head><title>Just a moment...</title></head><body>Checking your browser <script src='/cdn-cgi/challenge-platform/x'></script></body></html>"
BLOCKED = b"<html><head><title>Attention Required! | Cloudflare</title></head><body>Error 1020 Access denied</body></html>"
PAGE = b"<html><head><title>Real page</title></head><body>hello <!-- mentions Just a moment... in a comment far below --></body></html>"


class H(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def send(self, code, body, cf=True):
        self.send_response(code)
        if cf:
            self.send_header("Server", "cloudflare")
            self.send_header("CF-RAY", "abc123")
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        H.seen.append((self.path, self.headers.get("User-Agent"), self.headers.get("Cookie")))
        if self.path == "/ok":
            self.send(200, PAGE)
        elif self.path == "/challenge":
            self.send(503, CHALLENGE)
        elif self.path == "/blocked":
            self.send(403, BLOCKED)
        elif self.path == "/plain403":
            self.send(403, b"forbidden", cf=False)
        elif self.path == "/gated":              # only passes with the cookie AND the User-Agent it was earned with
            if "cf_clearance=good" in (self.headers.get("Cookie") or "") and self.headers.get("User-Agent") == "EarnedUA/1.0":
                self.send(200, PAGE)
            else:
                self.send(403, CHALLENGE)
        else:
            self.send(404, b"nope", cf=False)


def main():
    netguard.COOKIE_FILE = os.path.join(tempfile.mkdtemp(), "site_cookies.json")
    netguard._store = None
    srv = HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    fails = []

    def check(name, cond):
        print(("[PASS] " if cond else "[FAIL] ") + name)
        if not cond:
            fails.append(name)

    check("install() wraps once", netguard.install() is True and netguard.install() is False)
    s = requests.Session()

    check("a normal page passes and the site is 'ok'", s.get(base + "/ok").status_code == 200 and netguard.state_of(base)["state"] == netguard.OK)

    try:
        s.get(base + "/challenge"); e = None
    except netguard.CloudFlareProtected as ex:
        e = ex
    check("503 'Just a moment' raises CloudFlareProtected tagged with the site", e is not None and e.site == "127.0.0.1" and e.url.endswith("/challenge"))
    check("...and it is a requests.RequestException (old except-blocks still catch it)", isinstance(e, requests.RequestException))
    check("...and the site state is 'captcha'", netguard.state_of(base)["state"] == netguard.CAPTCHA)

    try:
        s.get(base + "/blocked"); e = None
    except netguard.CloudFlareBlocked as ex:
        e = ex
    check("Error 1020 raises CloudFlareBlocked, state 'blocked'", e is not None and netguard.state_of(base)["state"] == netguard.BLOCKED)

    r = s.get(base + "/ok")
    check("a later good page clears the state back to 'ok'", netguard.state_of(base)["state"] == netguard.OK)

    try:
        s.get(base + "/plain403"); e = None
    except netguard.SiteError as ex:
        e = ex
    check("a plain 403 (not Cloudflare) is NOT turned into a captcha error", e is None)

    try:
        requests.get("http://127.0.0.1:1/x", timeout=2); e = None
    except requests.ConnectionError as ex:
        e = ex
    check("a refused connection still raises ConnectionError and the site state is 'unreachable'", e is not None and netguard.state_of("http://127.0.0.1:1/")["state"] == netguard.UNREACHABLE)

    # the solve window earned a cookie + User-Agent: later requests carry both, even from a brand new Session
    try:
        requests.Session().get(base + "/gated", headers={"User-Agent": "Other/9"}); e = None
    except netguard.CloudFlareProtected as ex:
        e = ex
    check("/gated is refused before any clearance is saved", e is not None)
    netguard.save_clearance(base + "/", [{"name": "cf_clearance", "value": "good"}], "EarnedUA/1.0")
    r = requests.Session().get(base + "/gated", headers={"User-Agent": "Other/9"})
    check("after save_clearance a NEW session passes /gated (cookie and the earned User-Agent are sent)", r.status_code == 200)
    check("the earned User-Agent replaced the caller's", H.seen[-1][1] == "EarnedUA/1.0" and "cf_clearance=good" in H.seen[-1][2])
    check("clearance survives a restart (reloaded from the file)", (setattr(netguard, "_store", None) or True) and netguard.stored(base)["ua"] == "EarnedUA/1.0")
    netguard.forget(base)
    check("forget() removes it", netguard.stored(base) is None)

    netguard.uninstall()
    srv.shutdown()
    print("RESULT:", "FAIL " + str(fails) if fails else "OK")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
