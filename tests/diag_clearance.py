import os, sys, json
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("MANGA_DL_DATA", os.path.join(HERE, "MangaDL_data", "data"))
import netguard
from curl_cffi import requests as cr

for host in sys.argv[1:]:
    e = netguard.stored(host)
    if not e:
        print(host, "nothing stored"); continue
    print("\n==", host, "| ua:", (e["ua"] or "")[-50:], "| cookies:", [(c["name"], c.get("domain")) for c in e["cookies"]])
    cookies = {c["name"]: c["value"] for c in e["cookies"]}
    for imp in (netguard.impersonation_for(e["ua"]), "chrome131", "chrome124"):
        try:
            r = cr.get("https://" + host + "/", cookies=cookies, headers={"User-Agent": e["ua"]}, impersonate=imp, timeout=30)
            print(" ", imp, "ua-header ->", r.status_code, len(r.content), "cf-mitigated:", r.headers.get("cf-mitigated"), "| title:", (r.text.split("<title>")[1].split("</title>")[0][:50] if "<title>" in r.text else "-"))
        except Exception as ex:
            print(" ", imp, "ERR", str(ex)[:80])
