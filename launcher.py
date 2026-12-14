"""
Starts Manga DL on a PC: runs the server and opens your browser.
Used as the entry point of the Windows exe (and works from source: python launcher.py).

Next to the exe it creates:
    MangaDL_data/   logs and the apps own data (site rankings etc.)
    plugins/        drop extra scraper .py files here (see plugins/README.md)
"""
import os
import shutil
import socket
import sys
import threading
import time
import webbrowser


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def writable_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".probe")
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False


def free_port(preferred=5000):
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


def main():
    base = app_dir()
    bundled = getattr(sys, "_MEIPASS", base)       # where PyInstaller unpacks static/ and data/
    home = os.path.join(base, "MangaDL_data")
    if not writable_dir(home):                      # e.g. exe inside Program Files
        home = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "MangaDL")
        os.makedirs(home, exist_ok=True)
    data = os.path.join(home, "data")
    os.makedirs(data, exist_ok=True)
    os.environ["MANGA_DL_DATA"] = data
    os.chdir(home)                                  # the relative "logs" folder lands here
    if base not in sys.path:
        sys.path.insert(0, base)

    # In-app updates: promote a staged update, then prefer its files over the bundled ones (see overlay_boot.py).
    import overlay_boot
    overlay_boot.apply_staged(home)
    static_dir = overlay_boot.use_overlay(home)
    try:
        import updater
        if updater.startup_auto():                      # automatic mode: check GitHub and install before anything loads
            overlay_boot.forget_modules("updater", "common")
            static_dir = overlay_boot.use_overlay(home)
    except Exception as e:                              # an update problem must never stop the app from starting
        print("[updater]", e)

    seed = os.path.join(bundled, "data")            # first run: copy the shipped defaults
    if os.path.isdir(seed):
        for name in os.listdir(seed):
            dst = os.path.join(data, name)
            if not os.path.exists(dst):
                shutil.copy2(os.path.join(seed, name), dst)

    plugins = os.path.join(base, "plugins")
    try:
        os.makedirs(plugins, exist_ok=True)
    except OSError:
        pass
    import netguard
    netguard.install()                              # Cloudflare / unreachable detection + remembered solve cookies for every request
    import plugin_loader
    plugin_loader.load_plugins(plugins, log=lambda m: print("[plugins]", m))

    import server                                   # after chdir + plugins, so both are picked up
    if static_dir:                                  # an installed update brings its own web files
        server.app.static_folder = static_dir
    try:
        import updater
        updater.register(server.app, idle_fn=getattr(server, "queue_idle", None))
    except Exception as e:
        print("[updater]", e)
    port = free_port(5000)
    url = "http://127.0.0.1:%d/" % port

    def open_when_ready():
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
                break
            except OSError:
                time.sleep(0.2)
        webbrowser.open(url)

    threading.Thread(target=open_when_ready, daemon=True).start()
    print("Manga DL is running at", url)
    print("Close this window to stop it.")
    server.app.run(host="127.0.0.1", port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
