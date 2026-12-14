import os, sys, json
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("MANGA_DL_DATA", os.path.join(HERE, "MangaDL_data", "data"))
import netguard
import requests

host = "brainrotcomics.com"
e = netguard.stored(host)
print("stored ua:", e.get("ua"), "cookies:", [c["name"] for c in e["cookies"]])
netguard.install()
for ua in ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0",
           "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"):
    netguard.save_clearance("https://" + host + "/", e["cookies"], ua)
    print("\nUA:", ua[-40:], "-> impersonate", netguard.impersonation_for(ua))
    try:
        r = requests.Session().get("https://" + host + "/?s=solo", timeout=30)
        print(" ->", r.status_code, len(r.text), "bs cards:", r.text.count('class="bs"'))
    except Exception as ex:
        print(" ->", type(ex).__name__, str(ex)[:100])
