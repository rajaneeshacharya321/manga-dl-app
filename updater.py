"""
In-app updater: web files (static/ + .py) from GitHub releases, and the Android APK.

Release layout (made by make_release.py, uploaded to a GitHub release whose tag is the version, e.g. v1.1.0):
    manga_dl_update.zip   version.json + static/** + top-level *.py   (applied on both PC and phone)
    version.json          {"version": "1.1.0", "apk_version_code": 25, "notes": "..."}   (small, read without the zip)
    manga_dl.apk          Android app (optional, phone only, the user confirms the install)

A downloaded web update is only *staged* (<home>/update.new). It becomes active at the next start (see overlay_boot.py),
so the running code and the static files never get out of step. "Restart now" in Settings does that start for you.
"""
import json
import os
import re
import sys
import threading
import time
import zipfile

import requests
from flask import jsonify, request, send_from_directory

import overlay_boot
from common import get_logger

log = get_logger("updater")

DEFAULT_REPO = "rajaneeshacharya321/manga-dl-app"
ASSET_ZIP = "manga_dl_update.zip"
ASSET_APK = "manga_dl.apk"
ASSET_VER = "version.json"
CHECK_EVERY_S = 6 * 3600
IS_ANDROID = bool(os.environ.get("MANGA_DL_ANDROID"))

# Files that must never come from an update (they run before updates are loaded).
PROTECTED_PY = {"overlay_boot.py", "launcher.py", "android_main.py", "solve_window.py"}


class UpdateError(Exception):
    pass


# ---------------------------------------------------------------- paths / settings

def data_dir():
    return os.environ.get("MANGA_DL_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "MangaDL_data", "data")


def home_dir():
    return os.path.dirname(data_dir())


def _p(name):
    return os.path.join(home_dir(), name)


def _settings_path():
    return os.path.join(data_dir(), "updates.json")


_DEFAULTS = {"repo": DEFAULT_REPO, "ask_before_install": False, "token": "", "last_check": 0, "skip_version": ""}
_slock = threading.Lock()


def load_settings():
    s = dict(_DEFAULTS)
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if k in _DEFAULTS})
    except (OSError, ValueError):
        pass
    return s


def save_settings(**changes):
    with _slock:
        s = load_settings()
        s.update(changes)
        os.makedirs(data_dir(), exist_ok=True)
        with open(_settings_path(), "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
        return s


# ---------------------------------------------------------------- versions

def running_version():
    """Version of the files this process is running (overlay version, or the bundled one)."""
    return overlay_boot.ACTIVE_VERSION or overlay_boot.BASE_VERSION


def staged_version():
    if os.path.exists(_p("update.revert")):
        return overlay_boot.BASE_VERSION
    return overlay_boot.read_version(_p("update.new"))


def restart_needed():
    return os.path.exists(_p("update.revert")) or bool(overlay_boot.read_version(_p("update.new")))


def can_rollback():
    if os.path.exists(_p("update.revert")):
        return False
    return bool(overlay_boot.read_version(_p("update.prev")) or overlay_boot.read_version(_p("update")))


def installed_apk_code():
    if not IS_ANDROID:
        return None
    try:
        from java import jclass
        ctx = jclass("com.chaquo.python.Python").getPlatform().getApplication()
        return int(ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionCode)
    except Exception as e:                                   # noqa: BLE001
        log.warning("couldn't read the installed app version: %s", e)
        return None


# ---------------------------------------------------------------- GitHub

def _headers(s, accept="application/vnd.github+json"):
    h = {"Accept": accept, "User-Agent": "manga_dl-updater", "X-GitHub-Api-Version": "2022-11-28"}
    if s.get("token"):
        h["Authorization"] = "Bearer " + s["token"].strip()
    return h


_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_state = {"last": None, "error": "", "busy": "", "progress": 0.0, "apk_path": ""}
_lock = threading.Lock()


def check(timeout=8):
    """Ask GitHub for the latest release. Returns (and remembers) a dict describing what is available."""
    s = load_settings()
    repo = (s["repo"] or "").strip()
    if not _REPO_RE.match(repo):
        raise UpdateError("Set the GitHub repository as owner/name first.")
    try:
        r = requests.get("https://api.github.com/repos/%s/releases/latest" % repo, headers=_headers(s), timeout=timeout)
    except requests.RequestException as e:
        raise UpdateError("Couldn't reach GitHub (%s)." % e.__class__.__name__)
    if r.status_code == 404:
        raise UpdateError("No release found. If the repo is private, add an access token; otherwise publish a release first.")
    if r.status_code in (401, 403):
        raise UpdateError("GitHub refused the request (%d). Check the access token, or wait if the rate limit was hit." % r.status_code)
    if not r.ok:
        raise UpdateError("GitHub answered %d." % r.status_code)
    rel = r.json()
    assets = {a.get("name"): a for a in rel.get("assets", [])}
    version = str(rel.get("tag_name") or "").lstrip("vV")
    meta = {}
    if ASSET_VER in assets:
        try:
            m = requests.get(assets[ASSET_VER]["url"], headers=_headers(s, "application/octet-stream"), timeout=timeout)
            if m.ok:
                meta = m.json()
        except (requests.RequestException, ValueError):
            pass
    version = str(meta.get("version") or version)
    vt = overlay_boot.vtuple
    newest_local = max(vt(running_version()), vt(staged_version() or "0"))
    web = ASSET_ZIP in assets and vt(version) > newest_local and version != s.get("skip_version")
    apk_code = meta.get("apk_version_code")
    have = installed_apk_code()
    apk = bool(IS_ANDROID and ASSET_APK in assets and isinstance(apk_code, int) and have is not None and apk_code > have)
    info = {
        "version": version,
        "notes": (meta.get("notes") or rel.get("body") or "")[:2000],
        "web_available": bool(web),
        "apk_available": apk,
        "apk_version_code": apk_code,
        "_zip": assets.get(ASSET_ZIP),
        "_apk": assets.get(ASSET_APK),
    }
    with _lock:
        _state["last"] = info
        _state["error"] = ""
    save_settings(last_check=int(time.time()))
    return info


def _download(asset, dest):
    s = load_settings()
    url = asset["url"] if s.get("token") else asset["browser_download_url"]
    tmp = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        with requests.get(url, headers=_headers(s, "application/octet-stream"), stream=True, timeout=(8, 30)) as r:
            if not r.ok:
                raise UpdateError("Download failed (%d)." % r.status_code)
            total = int(r.headers.get("content-length") or asset.get("size") or 0)
            got = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
                    got += len(chunk)
                    if total:
                        _state["progress"] = min(1.0, got / total)
    except requests.RequestException as e:
        raise UpdateError("Download interrupted (%s)." % e.__class__.__name__)
    os.replace(tmp, dest)


def _safe_member(name):
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n) or ".." in n.split("/"):
        return False
    if n == "version.json":
        return True
    if n.startswith("static/"):
        return True
    return "/" not in n and n.endswith(".py") and n not in PROTECTED_PY


def stage_web(info=None):
    """Download the release zip, verify it and leave it in <home>/update.new (applied at the next start)."""
    info = info or _state.get("last") or check()
    asset = info.get("_zip")
    if not asset:
        raise UpdateError("This release has no %s." % ASSET_ZIP)
    zpath = _p("update_download.zip")
    staging = _p("update.new.tmp")
    _state["progress"] = 0.0
    _download(asset, zpath)
    try:
        overlay_boot._rm(staging)
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            bad = [n for n in names if not _safe_member(n)]
            if bad:
                raise UpdateError("The update contains unexpected files (%s)." % bad[0])
            if "version.json" not in names:
                raise UpdateError("The update has no version.json.")
            z.extractall(staging, members=names)
        ver = overlay_boot.read_version(staging)
        if not ver:
            raise UpdateError("The update's version.json is unreadable.")
        for n in names:                                      # refuse an update that can't even be parsed
            if n.endswith(".py"):
                with open(os.path.join(staging, n), encoding="utf-8") as f:
                    try:
                        compile(f.read(), n, "exec")
                    except SyntaxError as e:
                        raise UpdateError("%s has a syntax error (line %s); update not installed." % (n, e.lineno))
        if IS_ANDROID:
            with open(os.path.join(staging, ".stamp"), "w", encoding="utf-8") as f:
                f.write(os.environ.get("MANGA_DL_STAMP", ""))
        overlay_boot._rm(_p("update.revert"))
        overlay_boot._rm(_p("update.new"))
        os.rename(staging, _p("update.new"))
    except zipfile.BadZipFile:
        raise UpdateError("The downloaded update is not a valid zip.")
    finally:
        overlay_boot._rm(staging)
        overlay_boot._rm(zpath)
    log.info("staged update %s", ver)
    return ver


def stage_rollback():
    """Go back one step: to the previous update, or to the files bundled in the app. Applied at the next start."""
    cur = overlay_boot.read_version(_p("update")) or running_version()
    prev = _p("update.prev")
    overlay_boot._rm(_p("update.new"))
    if overlay_boot.read_version(prev):
        os.rename(prev, _p("update.new"))                    # boot rotates: current becomes the new "prev"
        overlay_boot._rm(_p("update.revert"))
    else:
        with open(_p("update.revert"), "w") as f:
            f.write("1")
    save_settings(skip_version=cur)                          # don't auto-reinstall the version the user just left


def download_apk(info=None):
    info = info or _state.get("last") or check()
    asset = info.get("_apk")
    if not asset:
        raise UpdateError("This release has no %s." % ASSET_APK)
    dest = _p(os.path.join("apk", "manga_dl.apk"))
    _state["progress"] = 0.0
    _download(asset, dest)
    _state["apk_path"] = dest
    return dest


# ---------------------------------------------------------------- start-up + background

def startup_auto():
    """Called by the entry points BEFORE the server is imported. In automatic mode: check, stage, apply right away."""
    try:
        s = load_settings()
        if s.get("ask_before_install"):
            return False
        info = check(timeout=5)
        if info["web_available"]:
            stage_web(info)
            overlay_boot.apply_staged(home_dir())
            log.info("update installed at start-up")
            return True
    except Exception as e:                                   # noqa: BLE001 - never block start-up
        log.info("start-up update check skipped: %s", e)
    return False


def _loop(idle_fn):
    time.sleep(45)
    while True:
        try:
            s = load_settings()
            info = check()
            if info["web_available"] and not s.get("ask_before_install") and not _state["busy"]:
                stage_web(info)
        except Exception as e:                               # noqa: BLE001
            _state["error"] = str(e)
        time.sleep(CHECK_EVERY_S)


def restart_process():
    """PC only: start this program again in the same console/exe."""
    def go():
        time.sleep(1.0)
        os.environ["MANGA_DL_RESTART"] = "1"
        exe = sys.executable
        args = [exe] + (sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv)
        if os.name == "nt":
            args = ['"%s"' % a if " " in a else a for a in args]
        os.execv(exe, args)
    threading.Thread(target=go, daemon=True).start()


# ---------------------------------------------------------------- web API

def _public_status():
    s = load_settings()
    last = _state.get("last") or {}
    return {
        "running": running_version(),
        "bundled": overlay_boot.BASE_VERSION,
        "staged": staged_version(),
        "restart_needed": restart_needed(),
        "can_rollback": can_rollback(),
        "repo": s["repo"],
        "ask_before_install": bool(s["ask_before_install"]),
        "has_token": bool(s["token"]),
        "last_check": s["last_check"],
        "android": IS_ANDROID,
        "apk_code": installed_apk_code(),
        "busy": _state["busy"],
        "progress": _state["progress"],
        "error": _state["error"],
        "latest": {k: v for k, v in last.items() if not k.startswith("_")} if last else None,
        "apk_ready": bool(_state["apk_path"] and os.path.isfile(_state["apk_path"])),
    }


def _bg(kind, fn):
    with _lock:
        if _state["busy"]:
            return False
        _state["busy"] = kind
        _state["error"] = ""
    def run():
        try:
            fn()
        except UpdateError as e:
            _state["error"] = str(e)
        except Exception as e:                               # noqa: BLE001
            log.exception("update %s failed", kind)
            _state["error"] = "Unexpected error: %s" % e
        finally:
            _state["busy"] = ""
    threading.Thread(target=run, daemon=True).start()
    return True


def register(app, idle_fn=None):
    @app.route("/settings/updates")
    def _settings_updates_page():
        return send_from_directory(app.static_folder, "settings-updates.html")

    @app.route("/api/update/status")
    def _u_status():
        return jsonify(_public_status())

    @app.route("/api/update/settings", methods=["POST"])
    def _u_settings():
        d = request.get_json(silent=True) or {}
        ch = {}
        if "repo" in d:
            repo = str(d["repo"]).strip()
            repo = re.sub(r"^https?://github\.com/", "", repo).strip("/")
            repo = re.sub(r"\.git$", "", repo)
            if repo and not _REPO_RE.match(repo):
                return jsonify({"error": "Use the form owner/name, for example rajaneeshacharya321/manga-dl-app."}), 400
            ch["repo"] = repo
        if "ask_before_install" in d:
            ch["ask_before_install"] = bool(d["ask_before_install"])
        if "token" in d:
            ch["token"] = str(d["token"]).strip()
        save_settings(**ch)
        return jsonify(_public_status())

    @app.route("/api/update/check", methods=["POST"])
    def _u_check():
        try:
            info = check()
            _state["error"] = ""
            # automatic mode: a manual check also installs what it finds
            if info["web_available"] and not load_settings()["ask_before_install"]:
                _bg("install", lambda: stage_web(info))
        except UpdateError as e:
            _state["error"] = str(e)
        return jsonify(_public_status())

    @app.route("/api/update/install", methods=["POST"])
    def _u_install():
        if not (_state.get("last") or {}).get("web_available"):
            return jsonify({"error": "Nothing to install. Check for updates first."}), 400
        _bg("install", lambda: stage_web(_state["last"]))
        return jsonify(_public_status())

    @app.route("/api/update/rollback", methods=["POST"])
    def _u_rollback():
        try:
            stage_rollback()
        except OSError as e:
            return jsonify({"error": "Couldn't prepare the rollback: %s" % e}), 500
        return jsonify(_public_status())

    @app.route("/api/update/restart", methods=["POST"])
    def _u_restart():
        if idle_fn and not idle_fn() and not (request.get_json(silent=True) or {}).get("force"):
            return jsonify({"error": "busy", "message": "Downloads are running. Restart anyway?"}), 409
        if IS_ANDROID:
            return jsonify({"native": True})                 # the page calls MangaDLNative.restartApp()
        restart_process()
        return jsonify({"ok": True})

    @app.route("/api/update/apk/download", methods=["POST"])
    def _u_apk():
        if not IS_ANDROID:
            return jsonify({"error": "The APK is only for the phone app."}), 400
        if not (_state.get("last") or {}).get("apk_available"):
            return jsonify({"error": "No newer app version. Check for updates first."}), 400
        _bg("apk", lambda: download_apk(_state["last"]))
        return jsonify(_public_status())

    @app.route("/api/update/apk/path")
    def _u_apk_path():
        ok = bool(_state["apk_path"] and os.path.isfile(_state["apk_path"]))
        return jsonify({"path": _state["apk_path"] if ok else ""})

    threading.Thread(target=_loop, args=(idle_fn,), daemon=True).start()
