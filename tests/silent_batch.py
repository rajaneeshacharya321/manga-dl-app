r"""Try to pass every Cloudflare-flagged site in a hidden window (no clicks), save what works, and report which still need a human.
  python tests\silent_batch.py id1 id2 ...
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("MANGA_DL_DATA", os.path.join(HERE, "MangaDL_data", "data"))
import netguard  # noqa: E402
import requests  # noqa: E402
import plugin_loader  # noqa: E402

netguard.install()
plugin_loader.load_plugins(os.path.join(HERE, "plugins"), log=lambda m: None)
import server  # noqa: E402

out = os.path.join(os.environ.get("TEMP", HERE), "silent_batch.json")
need_human, passed, other = [], [], []
for sid in sys.argv[1:]:
    site = server.SITES_BY_ID.get(sid)
    if not site:
        print(sid, "unknown", flush=True)
        continue
    host = server._site_host(site)
    url = "https://" + host + "/"
    if os.path.exists(out):
        os.remove(out)
    try:
        subprocess.run([sys.executable, os.path.join(HERE, "solve_window.py"), url, out, "silent"], timeout=90, capture_output=True)
        d = json.load(open(out)) if os.path.exists(out) else {}
    except Exception as e:
        d = {"ok": False, "message": str(e)[:80]}
    if not d.get("ok"):
        (need_human if d.get("needs_human") else other).append(sid)
        print(f"{sid:22} NEEDS HUMAN  ({d.get('message','')})", flush=True)
        continue
    netguard.save_clearance(url, d["cookies"], d["ua"])
    try:
        r = requests.Session().get(url, timeout=30)
        passed.append(sid)
        print(f"{sid:22} PASSED silently -> fetch {r.status_code} {len(r.text)} bytes", flush=True)
    except Exception as e:
        other.append(sid)
        print(f"{sid:22} cookie earned but fetch refused: {type(e).__name__}", flush=True)
print("\nPASSED:", passed, "\nNEEDS HUMAN:", need_human, "\nOTHER:", other, flush=True)
