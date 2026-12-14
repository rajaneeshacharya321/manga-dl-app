"""The 'Solve' window: opens a site in a small in-app browser (Edge WebView2 through pywebview), like Kotatsu's captcha screen.

Run as its own process (the server starts it):  python solve_window.py <url> <result.json>
It closes by itself as soon as the Cloudflare clearance cookie (cf_clearance) shows up, and writes
{"ok": true, "ua": "...", "cookies": [{"name","value","domain","path","secure","expires"}]} to <result.json>.
The cookies are only useful together with the User-Agent that earned them, so that is saved too (netguard.save_clearance).
"""
import json
import sys
import time

# The window keeps its REAL User-Agent (Edge WebView2 = current Chromium). Cloudflare ties the cookie to it and to how the browser connects,
# so we read it back (navigator.userAgent) and the downloader later uses exactly that, with a matching Chrome connection (netguard).
TIMEOUT_S = 240
SILENT_TIMEOUT_S = 25                      # Kotatsu first tries ~20 s in a hidden browser; most automatic checks pass without a click


def _write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def _cookie_dicts(raw):
    out = []
    for item in raw or []:
        # pywebview returns http.cookies.SimpleCookie objects; each holds morsels
        try:
            morsels = item.values()
        except AttributeError:
            continue
        for m in morsels:
            exp = None
            out.append({"name": m.key, "value": m.value, "domain": m["domain"] or "", "path": m["path"] or "/",
                        "secure": bool(m["secure"]), "expires": exp})
    return out


def _edge_ua():
    """Fallback when the page will not tell us: build Edge WebView2's User-Agent from the installed runtime version."""
    major = "158"
    try:
        import winreg
        for key in (r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
                    r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                    major = winreg.QueryValueEx(k, "pv")[0].split(".")[0]
                    break
            except OSError:
                continue
    except Exception:
        pass
    return ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/%s.0.0.0 Safari/537.36 Edg/%s.0.0.0" % (major, major))


def _read_ua(window):
    for _ in range(6):
        try:
            ua = window.evaluate_js("navigator.userAgent")
            if isinstance(ua, str) and "Chrome/" in ua:
                return ua
        except Exception:
            pass
        time.sleep(0.7)
    return _edge_ua()


def _bring_to_front(title):
    """Windows only: windows opened by a background process often land behind the browser. Restore it and take the foreground."""
    try:
        import ctypes
        u = ctypes.windll.user32
        hwnd = 0
        for _ in range(10):
            hwnd = u.FindWindowW(None, title)
            if hwnd:
                break
            time.sleep(0.3)
        if not hwnd:
            return
        u.ShowWindow(hwnd, 9)                            # SW_RESTORE (also un-minimises)
        u.keybd_event(0x12, 0, 0, 0)                     # a tap on Alt lets SetForegroundWindow succeed from a background process
        u.SetForegroundWindow(hwnd)
        u.keybd_event(0x12, 0, 2, 0)
    except Exception:
        pass


def main():
    url, result = sys.argv[1], sys.argv[2]
    silent = len(sys.argv) > 3 and sys.argv[3] == "silent"
    limit = SILENT_TIMEOUT_S if silent else TIMEOUT_S
    try:
        import webview
    except ImportError:
        _write(result, {"ok": False, "message": "pywebview is not installed (pip install pywebview)"})
        return 2

    title = "Solve the check - close when done"
    try:
        # visible window: keep it above the browser so the person actually sees it
        window = webview.create_window(title, url, width=980, height=760, hidden=silent, on_top=not silent)
    except TypeError:                                    # older pywebview without on_top
        window = webview.create_window(title, url, width=980, height=760, hidden=silent)
    state = {"done": False}

    def watch():
        t0 = time.time()
        time.sleep(2)
        if not silent:
            _bring_to_front(title)
        while time.time() - t0 < limit:
            try:
                cookies = _cookie_dicts(window.get_cookies())
                if any(c["name"] == "cf_clearance" for c in cookies):
                    time.sleep(1.0)                      # let the page finish setting its other cookies
                    cookies = _cookie_dicts(window.get_cookies())
                    ua = _read_ua(window)
                    _write(result, {"ok": True, "ua": ua, "cookies": cookies})
                    state["done"] = True
                    window.destroy()
                    return
            except Exception:
                pass                                     # window not ready / already closed
            time.sleep(1.0)
        _write(result, {"ok": False, "needs_human": silent, "message": "The check wasn't solved in time."})
        try:
            window.destroy()
        except Exception:
            pass

    webview.start(watch)
    if not state["done"]:
        try:
            with open(result, encoding="utf-8") as f:
                f.read()
        except OSError:
            _write(result, {"ok": False, "message": "The window was closed before the check was solved."})
    return 0


if __name__ == "__main__":
    sys.exit(main())
