"""
Entry point of the Android app (Chaquopy). The Kotlin/Java shell calls start() on a background thread, waits until the
port answers, then shows http://127.0.0.1:<port>/ in a WebView. Same Flask server and same web UI as the PC build.

Layout on the phone:
    <filesDir>/mangadl/static, data   copied from the APK assets on first run and after every app update
    <externalFilesDir>/manga_dl/...   downloads (visible in the Files app under Android/data/<package>/files)
    <filesDir>/MangaDL_data/data      settings, rankings, remembered Cloudflare cookies
"""
import os
import shutil
import socket
import sys
import threading

PORT = 5000
_started = threading.Event()


def _copy_assets(asset_dir, dest, version):
    """Copy the unpacked assets (static/, data/) next to the app data. Re-copied when the app version changes."""
    stamp = os.path.join(dest, ".version")
    try:
        with open(stamp) as f:
            if f.read().strip() == version:
                return
    except OSError:
        pass
    for name in ("static", "data", "plugins"):
        src = os.path.join(asset_dir, name)
        dst = os.path.join(dest, name)
        if os.path.isdir(src):
            if name != "data" and os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src, dst, dirs_exist_ok=True)
    with open(stamp, "w") as f:
        f.write(version)


def _free_port(preferred):
    for p in (preferred, 0):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            return s.getsockname()[1]
        except OSError:
            pass
        finally:
            s.close()
    return preferred


def start(files_dir, external_dir, asset_dir, version):
    """Starts the server in this thread (blocks). Returns nothing; the shell polls the port from Java."""
    global PORT
    home = os.path.join(files_dir, "MangaDL_data")
    data = os.path.join(home, "data")
    os.makedirs(data, exist_ok=True)
    app_root = os.path.join(files_dir, "mangadl")
    os.makedirs(app_root, exist_ok=True)
    _copy_assets(asset_dir, app_root, version)

    os.environ["MANGA_DL_DATA"] = data
    os.environ["MANGA_DL_ANDROID"] = "1"
    # server.py puts downloads under ~/manga_dl/downloads and its config under ~/.manga_dl: point ~ at app-owned storage.
    os.environ["HOME"] = external_dir or files_dir
    os.chdir(home)

    seed = os.path.join(app_root, "data")
    for name in os.listdir(seed) if os.path.isdir(seed) else []:
        dst = os.path.join(data, name)
        if not os.path.exists(dst):
            shutil.copy2(os.path.join(seed, name), dst)

    import netguard
    netguard.install()
    import plugin_loader
    plugin_loader.load_plugins(os.path.join(app_root, "plugins"), log=lambda m: print("[plugins]", m))

    # In-app updates (see overlay_boot.py / updater.py). `version` identifies the installed APK, so an update made
    # under an older APK is dropped after the app itself is updated.
    os.environ["MANGA_DL_STAMP"] = str(version)
    static_dir = None
    try:
        import overlay_boot
        overlay_boot.apply_staged(home)
        static_dir = overlay_boot.use_overlay(home, stamp=str(version))
        import updater
        if updater.startup_auto():
            overlay_boot.forget_modules("updater", "common")
            static_dir = overlay_boot.use_overlay(home, stamp=str(version))
    except Exception as e:
        print("[updater]", e)

    import server
    server.app.static_folder = static_dir or os.path.join(app_root, "static")
    try:
        import updater
        updater.register(server.app, idle_fn=getattr(server, "queue_idle", None))
    except Exception as e:
        print("[updater]", e)

    PORT = _free_port(5000)
    _started.set()
    server.app.run(host="127.0.0.1", port=PORT, debug=False, threaded=True, use_reloader=False)


def port():
    """The port the server listens on (valid once start() has been called)."""
    _started.wait(60)
    return PORT
