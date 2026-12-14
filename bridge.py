"""Bridge between the app and the manga_dl Companion browser extension.

When a site answers the app with a Cloudflare / captcha check that the app cannot pass, netguard hands the request to
this module. The extension (open in the person's own Chrome) polls this tiny local server, fetches the page through the
real browser session (asking the person to solve the check if needed) and posts the result back. Parsers never know.

Fixed port so the extension can always find it. Local only (127.0.0.1)."""
import base64
import json
import queue
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = 47821
_jobs = queue.Queue()
_pending = {}            # job id -> {"event": Event, "result": dict | None}
_last_poll = 0.0
_server = None


def connected():
    """True while an extension has polled recently (it long-polls every ~20 s)."""
    return (time.time() - _last_poll) < 35


def fetch(url, method="GET", data=None, binary=False, timeout=300):
    """Ask the extension to fetch url. Returns its result dict, or None (not connected, skipped, failed, timed out).
    Result: {"status", "text", "url"} or, for binary, {"status", "data" (base64), "ct", "url"}."""
    if not connected():
        return None
    job = {"id": uuid.uuid4().hex[:12], "kind": "bin" if binary else "get", "url": url,
           "method": (method or "GET").upper(), "form": data if isinstance(data, dict) else None}
    entry = {"event": threading.Event(), "result": None}
    _pending[job["id"]] = entry
    _jobs.put(job)
    entry["event"].wait(timeout)
    _pending.pop(job["id"], None)
    res = entry["result"]
    if not res or res.get("error"):
        return None
    return res


def decode_body(result):
    """Bytes of a bridge result (text or base64 binary)."""
    if result.get("data"):
        return base64.b64decode(result["data"])
    return (result.get("text") or "").encode("utf-8")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send({})

    def do_GET(self):
        global _last_poll
        u = urlparse(self.path)
        if u.path == "/ping":
            _last_poll = time.time()
            return self._send({"ok": True, "app": "manga_dl"})
        if u.path == "/next":
            _last_poll = time.time()
            wait = min(25, max(1, int((parse_qs(u.query).get("wait") or ["20"])[0])))
            try:
                job = _jobs.get(timeout=wait)
            except queue.Empty:
                job = {}
            _last_poll = time.time()
            return self._send(job)
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path.startswith("/result/"):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                res = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except ValueError:
                res = {"error": "bad json"}
            entry = _pending.get(u.path.rsplit("/", 1)[-1])
            if entry:
                entry["result"] = res
                entry["event"].set()
            return self._send({"ok": True})
        self._send({"error": "not found"}, 404)


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False          # on Windows reuse would let a second app instance bind the same port and steal polls

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def start():
    """Start the bridge server in a daemon thread. Quietly does nothing if the port is taken (another app instance owns it)."""
    global _server
    if _server is not None:
        return True
    try:
        _server = _Server(("127.0.0.1", PORT), _Handler)
    except OSError:
        _server = None
        return False
    _server.daemon_threads = True
    threading.Thread(target=_server.serve_forever, name="manga_dl-bridge", daemon=True).start()
    return True