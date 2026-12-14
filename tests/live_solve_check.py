"""Manual live check (needs a human): forget a site's saved clearance, open the Solve window, then fetch pages with the new clearance.
  python tests\live_solve_check.py brainrotcomics.com
Uses the same data folder as the launcher run from this folder (MangaDL_data\\data).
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

host = sys.argv[1] if len(sys.argv) > 1 else "brainrotcomics.com"
base = "https://" + host + "/"
netguard.forget(host)
out = os.path.join(os.environ.get("TEMP", HERE), "solve_retest.json")
if os.path.exists(out):
    os.remove(out)
subprocess.run([sys.executable, os.path.join(HERE, "solve_window.py"), base, out], timeout=300)
d = json.load(open(out))
print("solve ok =", d.get("ok"), "| ua =", d.get("ua"), "| cookies =", [c["name"] for c in d.get("cookies", [])], flush=True)
if d.get("ok"):
    netguard.install()
    netguard.save_clearance(base, d["cookies"], d["ua"])
    print("impersonating as", netguard.impersonation_for(d["ua"]), flush=True)
    for u in (base, base + "?s=solo"):
        try:
            r = requests.Session().get(u, timeout=30)
            print(u, r.status_code, len(r.text), "bs cards:", r.text.count('class="bs"'), flush=True)
        except Exception as e:
            print(u, type(e).__name__, str(e)[:120], flush=True)
