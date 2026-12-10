"""Synthetic edge cases: ordering, gap timeout, duplicates, validation, ledger."""
import asyncio, json, sys, os, copy
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import logging; logging.disable(logging.INFO)
import httpx
from app import compiler
from app.main import app

RULES = {
 "big": {"when": {"fact": "event.amount", "op": "gte", "value": 50000}, "decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False, "stop": False},
 "fraudcp": {"when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}, "decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True, "stop": True},
}
async def fake(text): return RULES[text]
compiler.compile_text = lambda text, started: fake(text)

CUST = {"id": "C-1", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 100, "last_active_days": 1, "avg_monthly_out": 10000, "home_geo": "Dhaka"}
CUST2 = dict(CUST, id="C-2")
def ts(m): return f"2026-12-10T22:{m:02d}:00+06:00"
def tr(seq, m, amt, cp="X-1", rail="NPSB", cust=CUST, acct="A-1"):
    return {"session_id": "T1", "seq": seq, "type": "TRANSFER", "ts": ts(m), "received_at": ts(m), "customer": cust, "account_id": acct, "amount": amt, "rail": rail, "device_id": "D1", "geo": "Dhaka", "counterparty": {"account_id": cp, "bank": "B", "name": "N", "first_seen": None}}
START = {"session_id": "T1", "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0), "config": {"night_start": ts(0), "night_end": ts(59), "hold_capacity_per_hour": 1, "gap_timeout_ms": 1500, "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}, {"account_id": "A-2", "customer_id": "C-2", "balance": 0}], "rules": {"version": "1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [{"id": "R1", "priority": 1, "enabled": True, "text": "fraudcp"}, {"id": "R2", "priority": 2, "enabled": True, "text": "big"}]}}}

fails = 0
def check(name, got, exp):
    global fails
    if got != exp:
        fails += 1; print("FAIL", name, "got", got, "exp", exp)
    else: print("ok  ", name)

async def main():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=20) as c:
        P = lambda e: c.post("/decide", json=e)
        r = await c.post("/decide", content=b"{bad"); check("malformed", (r.status_code, r.json()), (400, {"error": "MALFORMED_JSON"}))
        r = await P(tr(2, 1, 10)); check("unknown session", r.json(), {"error": "UNKNOWN_SESSION"})
        r = await P(START); check("start", r.json()["decision"], "ACK")
        e = tr(2, 1, 10); del e["amount"]; r = await P(e); check("missing", r.json(), {"error": "MISSING_FIELD"})
        e = tr(2, 1, -5); r = await P(e); check("invalid amt", r.json(), {"error": "INVALID_FIELD"})
        e = tr(2, 1, 5); e["type"] = "FOO"; r = await P(e); check("unknown type", r.json(), {"error": "UNKNOWN_TYPE"})
        e = tr(2, 1, 5, rail="INTERNAL", cp="A-9"); r = await P(e); check("unknown acct", r.json(), {"error": "UNKNOWN_ACCOUNT"})
        # seq2 internal approve 1000 -> A-2
        r = await P(tr(2, 1, 1000, rail="INTERNAL", cp="A-2")); check("internal", (r.json()["decision"], r.json()["balance_after"]), ("APPROVE", 99000))
        r = await P(tr(2, 1, 1000, rail="INTERNAL", cp="A-2")); check("dup", r.json()["balance_after"], 99000)
        r = await P(tr(2, 1, 1001, rail="INTERNAL", cp="A-2")); check("mismatch", r.json(), {"error": "PAYLOAD_MISMATCH"})
        # ooo: 4 before 3
        t4 = asyncio.ensure_future(P(tr(4, 3, 60000, cp="X-2")))
        await asyncio.sleep(0.05)
        r3 = await P(tr(3, 2, 60000, cp="X-1"))
        r4 = await t4
        check("ooo3 hold", (r3.json()["decision"], r3.json()["balance_after"]), ("HOLD", 39000))
        check("ooo4 insufficient", r4.json()["reason_codes"], ["INSUFFICIENT_FUNDS"])
        # verdict FRAUD on 3 -> release, X-1 confirmed fraud
        r = await P({"session_id": "T1", "seq": 5, "type": "ANALYST_VERDICT", "ts": ts(4), "received_at": ts(4), "ref_seq": 3, "verdict": "FRAUD"}); check("verdict", r.json()["decision"], "ACK")
        # gap: seq 6 lost, 7 arrives, waits 1.5s
        import time; t0 = time.time()
        r = await P(tr(7, 6, 100, cp="X-1")); dt = time.time() - t0
        check("gap waited", 1.3 < dt < 3, True)
        j = r.json()
        check("fraud cp decline+freeze", (j["decision"], j["actions"], j["balance_after"], j["facts"].get("counterparty.confirmed_fraud")), ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}], 99000, True))
        r = await P(tr(6, 5, 100)); check("stale", (r.status_code, r.json()), (409, {"error": "STALE_SEQ"}))
        r = await P(tr(8, 7, 100)); check("frozen", r.json()["reason_codes"], ["ACCOUNT_FROZEN"])
        r = await P({"session_id": "T1", "seq": 9, "type": "SALARY_CREDIT", "ts": ts(8), "received_at": ts(8), "customer": CUST, "account_id": "A-1", "amount": 5, "source": "X"}); check("credit frozen", (r.json()["decision"], r.json()["balance_after"]), ("APPROVE", 99005))
        r = await P(tr(10, 9, 10**9, cust=CUST2, acct="A-2")); check("insufficient", r.json()["reason_codes"], ["INSUFFICIENT_FUNDS"])
    print("FAILS", fails)
asyncio.run(main())
