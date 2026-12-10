"""Out-of-order delivery over a real uvicorn server (official timing: stagger <= 100 ms,
gap timeout 1500 ms, late copies >= 4 s after give-up).
Usage: python tests/ordering_http.py   (starts its own server on port 8097)"""
import asyncio, os, subprocess, sys, time
import httpx

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PORT = 8097
URL = f"http://127.0.0.1:{PORT}"
passed = failed = 0
def check(name, got, exp):
    global passed, failed
    if got == exp: passed += 1; print("ok  ", name)
    else: failed += 1; print("FAIL", name, "got", got, "exp", exp)

CUST = {"id": "C-1", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 100, "last_active_days": 1, "avg_monthly_out": 10000, "home_geo": "Dhaka"}
def T(m): return f"2026-12-10T22:{m:02d}:00+06:00"
def ev(sid, seq, typ, m, **kw):
    e = {"session_id": sid, "seq": seq, "type": typ, "ts": T(m), "received_at": T(m)}; e.update(kw); return e
def start(sid):
    return ev(sid, 1, "SESSION_START", 0, config={"night_start": T(0), "night_end": T(59), "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
              "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
              "rules": {"version": "1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}})
def bill(sid, seq, m, amt=100): return ev(sid, seq, "BILL_PAY", m, customer=CUST, account_id="A-1", amount=amt, biller_category="GAS")
def sim(sid, seq, m): return ev(sid, seq, "SIM_SWAP", m, customer=CUST)

async def main():
    async with httpx.AsyncClient(base_url=URL, timeout=10) as c:
        async def P(e, delay=0.0):
            await asyncio.sleep(delay)
            t = time.time(); r = await c.post("/decide", json=e); return r.status_code, r.json(), time.time() - t

        s = "O1"  # seq 4 then seq 3 within 100 ms
        await P(start(s)); await P(bill(s, 2, 1))
        r4, r3 = await asyncio.gather(P(sim(s, 4, 3)), P(bill(s, 3, 2), 0.1))
        check("4 then 3 (100ms): 3 not stale", (r3[0], r3[1].get("decision"), r3[1].get("balance_after")), (200, "APPROVE", 800))
        check("4 then 3 (100ms): 4 ACK", (r4[0], r4[1]["decision"]), (200, "ACK"))
        check("4 waited only for 3, not the timeout", r4[2] < 1.0, True)

        s = "O2"  # wave [7,6,5,4,3] with 50 ms stagger
        await P(start(s)); await P(bill(s, 2, 1))
        rs = await asyncio.gather(*(P(bill(s, q, q), 0.05 * i) for i, q in enumerate([7, 6, 5, 4, 3])))
        check("reverse wave balances in seq order", sorted((r[1]["balance_after"]) for r in rs), [400, 500, 600, 700, 800])
        check("reverse wave: seq7 saw 400", rs[0][1]["balance_after"], 400)

        s = "O3"  # seq 3 lost: 4 waits ~1.5 s, then 3's late copy is stale
        await P(start(s)); await P(bill(s, 2, 1))
        r4 = await P(bill(s, 4, 3))
        check("lost seq: 4 answered after gap", (r4[0], r4[1]["balance_after"], 1.4 < r4[2] < 2.5), (200, 800, True))
        r3 = await P(bill(s, 3, 2))
        check("late copy after give-up is STALE_SEQ", r3[:2], (409, {"error": "STALE_SEQ"}))
        check("duplicate after processing replays", (await P(bill(s, 4, 3)))[:2], (200, r4[1]))
        check("conflicting payload after processing", (await P(bill(s, 4, 3, amt=101)))[:2], (409, {"error": "PAYLOAD_MISMATCH"}))

        s = "O4"  # pending duplicate + pending conflict
        await P(start(s)); await P(bill(s, 2, 1))
        a, b, cfl, r3 = await asyncio.gather(P(bill(s, 4, 3)), P(bill(s, 4, 3), 0.02), P(bill(s, 4, 3, amt=5), 0.04), P(bill(s, 3, 2), 0.1))
        check("pending duplicate same answer", a[:2], b[:2])
        check("pending conflicting payload", cfl[:2], (409, {"error": "PAYLOAD_MISMATCH"}))
        check("then 3 and 4 in order", (r3[1]["balance_after"], a[1]["balance_after"]), (800, 700))

        s = "O5"  # missing seq arrives just before the gap expires: accepted
        await P(start(s)); await P(bill(s, 2, 1))
        r4, r3 = await asyncio.gather(P(bill(s, 4, 3)), P(bill(s, 3, 2), 1.3))
        check("3 at 1.3 s still accepted", (r3[0], r3[1]["balance_after"], r4[1]["balance_after"]), (200, 800, 700))

        s = "O6"  # two missing seqs (3, 4): one give-up covers both, 5 answered once
        await P(start(s)); await P(bill(s, 2, 1))
        r5 = await P(bill(s, 5, 4))
        check("two lost seqs one gap", (r5[0], r5[1]["balance_after"], r5[2] < 2.5), (200, 800, True))
        check("both stale", [(await P(bill(s, q, q)))[0] for q in (3, 4)], [409, 409])

        # sessions isolated under parallel ooo waves
        async def night(sid):
            await P(start(sid)); await P(bill(sid, 2, 1))
            rs = await asyncio.gather(*(P(bill(sid, q, q), 0.01 * i) for i, q in enumerate([6, 4, 5, 3])))
            return sorted(r[1]["balance_after"] for r in rs)
        outs = await asyncio.gather(*(night(f"P{i}") for i in range(8)))
        check("8 parallel nights identical", all(o == [500, 600, 700, 800] for o in outs), True)

proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT), "--workers", "1", "--log-level", "warning"], cwd=ROOT)
try:
    for _ in range(50):
        try:
            httpx.get(URL + "/health"); break
        except Exception: time.sleep(0.2)
    asyncio.run(main())
finally:
    proc.terminate()
print(f"passed={passed} failed={failed}")
