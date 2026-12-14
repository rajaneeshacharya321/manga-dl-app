"""History API: newest first, no duplicates, remove and clear. Uses a temporary profile."""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp(prefix="mangadl_history_")
os.environ["USERPROFILE"] = os.environ["HOME"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import server

c = server.app.test_client()


def titles():
    return [e["title"] for e in c.get("/api/history").get_json()["entries"]]


for url, title in (("u1", "One"), ("u2", "Two"), ("u1", "")):
    assert c.post("/api/history", json={"site": "mangatop", "manga_url": url, "title": title}).status_code == 200
assert titles() == ["One", "Two"], titles()          # revisit moves up and keeps its title
c.post("/api/history", json={"site": "mangatop", "manga_url": "u1", "remove": True})
assert titles() == ["Two"]
c.post("/api/history", json={"clear": True})
assert titles() == []
assert c.post("/api/history", data="x").status_code == 400
assert c.get("/history").status_code == 200
print("history OK")
