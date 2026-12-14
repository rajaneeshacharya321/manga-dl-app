"""
server_public.py -- run manga_dl on a public ngrok link, with protection.

Usage:
    pip install pyngrok waitress
    python server_public.py

First run asks for your ngrok authtoken (free at https://dashboard.ngrok.com,
under "Your Authtoken") and remembers it. Or set NGROK_AUTHTOKEN beforehand.

Options:
    --port 5000      local port (default 5000)
    --no-auth        don't ask visitors for a password (the blocks below
                     still apply; anyone with the link can browse/download)
    --password XXX   use your own password instead of a random one

What this does to protect your PC (server.py itself is NOT modified, so
`python server.py` still works exactly as before for local use):

  1. Debug mode is OFF. server.py's own launcher uses debug=True, whose
     Werkzeug debugger lets a stranger run code on your PC. That launcher
     is bypassed here -- this file imports the app and serves it itself.
  2. Listens on 127.0.0.1 only. Nothing on your Wi-Fi/LAN can reach it;
     the only way in is through the ngrok tunnel.
  3. Password (HTTP basic auth) by default, random each run, with a
     lockout after repeated wrong guesses.
  4. Host-affecting routes are blocked for the public:
       - POST /api/settings      (would let a visitor point the storage
                                  root at any folder on your PC)
       - POST /api/site-prefs/*  (would let a visitor hide or re-rank your sites)
       - /api/open-folder        (opens a file manager on your PC)
       - /api/training/*         (starts background scraping jobs)
     and the server-side "open this chapter in an app on the host PC"
     behaviour is disabled. "Read" still works for the visitor: the app
     hands their own browser/device the file via file_url.
  5. Security headers + no directory listing/uploads (the app has none).

Things this can NOT stop: someone with the link (and password) can still
use the downloader, which writes chapter files into your downloads folder
and uses your bandwidth/disk. Close this script to shut it all down.
"""

import argparse
import hmac
import os
import secrets
import sys
import time
from collections import defaultdict, deque

from flask import Response, jsonify, request

# ---------------------------------------------------------------- imports --
try:
    from pyngrok import ngrok, conf as ngrok_conf
    from pyngrok.exception import PyngrokError
except ImportError:
    sys.exit("Missing pyngrok. Run:  python -m pip install pyngrok waitress")

import server as manga_server  # noqa: E402  (importing does NOT start it)

app = manga_server.app

# ------------------------------------------------------------------ args ---
parser = argparse.ArgumentParser(description="Run manga_dl publicly via ngrok")
parser.add_argument("--port", type=int, default=5000)
parser.add_argument("--no-auth", action="store_true")
parser.add_argument("--password", default=None)
args = parser.parse_args()

PORT = args.port
AUTH_ENABLED = not args.no_auth
USERNAME = "manga"
PASSWORD = args.password or secrets.token_urlsafe(9)

# --------------------------------------------- 1. disable host-side opens --
def _blocked_host_action(*_a, **_k):
    raise PermissionError("disabled in public mode")


# server.py looks these up as module globals at call time, so replacing them
# here changes what the routes call. /api/open-chapter and
# /api/local-open-chapter already catch exceptions and just report
# opened=false (file_url is still returned for the visitor's own device).
manga_server._open_chapter = _blocked_host_action
manga_server._open_in_file_manager = _blocked_host_action
manga_server._launch_kotatsu_app = lambda: False

# ------------------------------------------------ 2. block risky routes ----
BLOCKED_PREFIXES = ("/api/open-folder", "/api/training/")


def _is_blocked(req):
    path = req.path
    if any(path.startswith(p) for p in BLOCKED_PREFIXES):
        return True
    if path == "/api/settings" and req.method != "GET":
        return True
    # Hiding/removing/pinning sites changes the owner's own setup.
    if path.startswith("/api/site-prefs") and req.method != "GET":
        return True
    return False


# ------------------------------------------------ 3. password + lockout ----
FAIL_WINDOW = 600      # seconds
MAX_FAILS = 10         # wrong guesses allowed per IP per window
_fails = defaultdict(deque)


def _client_ip():
    # Only ngrok (running on this PC) can reach us, so its forwarded header
    # is the real visitor address.
    fwd = request.headers.get("X-Forwarded-For", "")
    return (fwd.split(",")[0].strip() or request.remote_addr or "?")


def _locked_out(ip):
    now = time.time()
    q = _fails[ip]
    while q and now - q[0] > FAIL_WINDOW:
        q.popleft()
    return len(q) >= MAX_FAILS


def _check_password():
    auth = request.authorization
    if not auth or auth.type != "basic":
        return False
    user_ok = hmac.compare_digest((auth.username or "").encode(), USERNAME.encode())
    pass_ok = hmac.compare_digest((auth.password or "").encode(), PASSWORD.encode())
    return user_ok and pass_ok


@app.before_request
def _public_guard():
    if _is_blocked(request):
        return jsonify({"error": "disabled on the public link"}), 403

    if not AUTH_ENABLED:
        return None

    ip = _client_ip()
    if _locked_out(ip):
        return Response("Too many wrong attempts. Try again later.", 429)

    if _check_password():
        return None

    # Only count it as a failed guess if they actually sent credentials
    # (the browser's first, credential-less request is normal).
    if request.headers.get("Authorization"):
        _fails[ip].append(time.time())
    return Response(
        "Password required.", 401,
        {"WWW-Authenticate": 'Basic realm="manga_dl"'},
    )


@app.after_request
def _security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


# ------------------------------------------------------------ 4. ngrok ----
def _setup_ngrok_token():
    token = os.environ.get("NGROK_AUTHTOKEN", "").strip()
    if token:
        ngrok.set_auth_token(token)
        return
    # Already saved from a previous run / `ngrok config add-authtoken`?
    cfg = ngrok_conf.get_default()
    if getattr(cfg, "auth_token", None):
        return
    try:
        path = cfg.config_path or ngrok_conf.DEFAULT_NGROK_CONFIG_PATH
        if os.path.exists(path) and "authtoken" in open(path, encoding="utf-8").read():
            return
    except Exception:
        pass
    print("\nngrok needs a (free) authtoken.")
    print("Get it at https://dashboard.ngrok.com/get-started/your-authtoken\n")
    token = input("Paste your ngrok authtoken: ").strip()
    if not token:
        sys.exit("No token given.")
    ngrok.set_auth_token(token)


def main():
    _setup_ngrok_token()

    try:
        tunnel = ngrok.connect(PORT, "http")
    except PyngrokError as e:
        sys.exit(f"\nCouldn't start the ngrok tunnel:\n{e}\n")

    url = tunnel.public_url.replace("http://", "https://")

    print("\n" + "=" * 62)
    print("  manga_dl is PUBLIC at:\n")
    print(f"      {url}\n")
    if AUTH_ENABLED:
        print(f"  Username: {USERNAME}")
        print(f"  Password: {PASSWORD}")
    else:
        print("  No password (--no-auth): anyone with the link can use it.")
    print("\n  First visit shows an ngrok notice page -- click 'Visit Site'.")
    print("  Press Ctrl+C to shut everything down.")
    print("=" * 62 + "\n", flush=True)

    try:
        try:
            from waitress import serve
            # 127.0.0.1 only: reachable solely through the ngrok tunnel.
            serve(app, host="127.0.0.1", port=PORT, threads=8)
        except ImportError:
            print("(waitress not installed -- using Flask's server. "
                  "Better: python -m pip install waitress)\n")
            app.run(host="127.0.0.1", port=PORT, debug=False, threaded=True)
    except KeyboardInterrupt:
        pass
    finally:
        print("\nClosing tunnel...")
        try:
            ngrok.disconnect(tunnel.public_url)
            ngrok.kill()
        except Exception:
            pass


if __name__ == "__main__":
    main()
