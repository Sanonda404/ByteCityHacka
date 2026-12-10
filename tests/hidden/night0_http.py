"""Replay Night 0 against a running server: python tests/hidden/night0_http.py http://127.0.0.1:8080"""
import json, os, sys, httpx
url = sys.argv[1].rstrip("/")
d = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "problem_set", "Night_Watch_Night_0.json")))
sid = "N0-HTTP-%d" % os.getpid(); bad = 0
for dl in d["deliveries"]:
    e = dict(dl["event"]); e["session_id"] = sid
    r = httpx.post(url + "/decide", json=e, timeout=10); b = r.json()
    exp = {k: v for k, v in dl["body"].items() if k != "explanation"}
    got = {k: b.get(k) for k in exp}
    ok = r.status_code == dl["status"] and got == exp; bad += not ok
    print("ok " if ok else "BAD", e["seq"], r.status_code, "" if ok else f"got {got} exp {exp}")
print(f"night0 over HTTP: {len(d['deliveries']) - bad}/{len(d['deliveries'])}")
