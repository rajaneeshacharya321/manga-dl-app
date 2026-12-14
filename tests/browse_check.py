"""Manual check of Settings > Browse on Windows: opens the real folder dialog; press OK or Cancel.

Uses a temporary profile, so the real config and download folder are not touched.
"""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp(prefix="mangadl_browse_")
real_profile = os.environ["USERPROFILE"]
os.environ["USERPROFILE"] = tmp
os.makedirs(os.path.join(tmp, "manga_dl", "downloads"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import server

os.environ["USERPROFILE"] = real_profile   # server has its temp paths now; PowerShell needs the real profile

c = server.app.test_client()
print("non-JSON:", c.post("/api/browse-folder").status_code, flush=True)
r = c.post("/api/browse-folder", json={})
print("dialog:", r.status_code, r.get_json(), flush=True)
path = r.get_json().get("path")
if path:
    s = c.post("/api/settings", json={"storage_root": path})
    print("saved:", s.status_code, s.get_json())
    print("read back:", c.get("/api/settings").get_json()["storage_root"])
