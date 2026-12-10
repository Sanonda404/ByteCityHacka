"""Replay a Night file against the app in-process and compare responses.

Usage: python tests/replay_night0.py path/to/Night.json [--fake]
--fake uses hand-written compiled rules for Night 0 instead of the LLM.
"""
import asyncio, json, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import httpx
from app import compiler
from app.main import app

FAKE = {
 "R-ATO-02": {"when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": True}, {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}, "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True},
 "R-ATO-03": {"when": {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}, "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False},
}

async def main(path, fake):
    d = json.load(open(path))
    if fake:
        async def fake_compile(text):
            return FAKE["R-ATO-03" if "failed to log in" in text else "R-ATO-02"]
        compiler._fallback = lambda t: None; compiler.compile_text = (lambda f: (lambda text, started: f(text)))(fake_compile)
    tr = httpx.ASGITransport(app=app)
    ok = bad = 0
    async with httpx.AsyncClient(transport=tr, base_url="http://t") as c:
        dels = d["deliveries"]
        i = 0
        while i < len(dels):
            w = dels[i]["wave"]
            group = [dels[i]]
            if w != "seq":
                blk = dels[i].get("block")
                j = i + 1
                while j < len(dels) and dels[j]["wave"] == w and dels[j].get("block") == blk:
                    group.append(dels[j]); j += 1
            async def send(x, delay):
                await asyncio.sleep(delay)
                r = await c.post("/decide", json=x["event"])
                return x, r
            if w != "seq":
                wv = [x for x in d.get("waves", []) if x.get("order") and set(x["order"]) == {g["event"]["seq"] for g in group}]
                if wv:
                    order = wv[0]["order"]
                    group.sort(key=lambda g: order.index(g["event"]["seq"]))
            res = await asyncio.gather(*(send(x, k * 0.05) for k, x in enumerate(group)))
            for x, r in res:
                exp = x["body"]; got = r.json()
                fields = [k for k in exp if k != "explanation"]
                diffs = {k: (exp.get(k), got.get(k)) for k in fields if exp.get(k) != got.get(k)}
                if r.status_code != x["status"]:
                    diffs["status"] = (x["status"], r.status_code)
                if diffs:
                    bad += 1; print("MISMATCH seq", x["event"].get("seq"), diffs)
                else:
                    ok += 1
            i += len(group)
    print(f"ok={ok} bad={bad}")

asyncio.run(main(sys.argv[1], "--fake" in sys.argv))
