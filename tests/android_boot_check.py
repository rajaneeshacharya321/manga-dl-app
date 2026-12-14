"""Boot the staged Android layout on the PC (no SDK needed). Run `python android/sync.py` first.

Only the staged files are importable, so a module or folder that sync.py forgets shows up here.
"""
import os
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(ROOT, "android", "app", "src", "main")

sys.path = [p for p in sys.path if os.path.abspath(p or ".") not in (ROOT, os.path.join(ROOT, "tests"))]
sys.path.insert(0, os.path.join(MAIN, "python"))
sys.dont_write_bytecode = True

tmp = tempfile.mkdtemp(prefix="mangadl_boot_")
os.environ["USERPROFILE"] = os.path.join(tmp, "ext")   # Windows ignores HOME: keep the real config untouched

import android_main

threading.Thread(target=android_main.start, daemon=True,
                 args=(os.path.join(tmp, "files"), os.path.join(tmp, "ext"),
                       os.path.join(MAIN, "assets", "mangadl"), "1")).start()
port = android_main.port()
for _ in range(100):
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=2).close()
        break
    except OSError:
        time.sleep(0.2)

for path in ("/", "/mobile.css", "/static/mobile.css"):
    try:
        r = urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=5)
        print(path, r.status, len(r.read()))
    except OSError as e:
        print(path, e)

import sites
print("sites:", len(sites.SITES), "| with a plugin:", sum(1 for s in sites.SITES if s.get("plugin")))
os._exit(0)
