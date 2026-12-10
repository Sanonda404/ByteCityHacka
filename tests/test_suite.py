"""Hidden-test-style suite: API, compile failure, ruleset updates, ledger, features,
concurrency. Runs in-process over real ASGI HTTP. Usage: python tests/test_suite.py"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import logging; logging.disable(logging.CRITICAL)
import httpx
from app import compiler
from app.compiler import CompileError
from app.features import compute_feature, compute_builtin, FEATURES, MISSING, parse_ts
from app.rules import eval_leaf, eval_cond

# ---- fake compiler: rule text is a key into this table; "FAIL..." raises
RULES = {}
async def fake_compile(text, started):
    if text.startswith("FAIL"):
        raise CompileError("cannot")
    return RULES[text]
compiler.compile_text = fake_compile
from app.main import app

def R(fact, op, value, decision="HOLD", reason="MULE_ACTIVITY", freeze=False, stop=False):
    return {"when": {"fact": fact, "op": op, "value": value}, "decision": decision, "reason": reason, "freeze": freeze, "stop": stop}

RULES.update({
    "big_hold": R("event.amount", "gte", 50000),
    "big_decline_freeze": R("event.amount", "gte", 90000, "DECLINE", "ACCOUNT_TAKEOVER", True, True),
    "fail45": R("f.failed_logins_45m", "gte", 2, "DECLINE", "ACCOUNT_TAKEOVER"),
    "cf": R("counterparty.confirmed_fraud", "eq", True, "DECLINE", "MULE_ACTIVITY"),
    "approve_small_stop": R("event.amount", "lt", 100, "APPROVE", "NONE", stop=True),
    "small_hold": R("event.amount", "lt", 1000, "HOLD", "CARD_TESTING"),
    "unknown": R("unknown.risk", "neq", 5, "DECLINE", "MULE_ACTIVITY"),
    "not_unknown": {"when": {"not": {"fact": "unknown.risk", "op": "eq", "value": 5}}, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False},
    "disabled_fact": R("f.out_sum_60m", "gte", 1, "DECLINE", "MULE_ACTIVITY"),
})

passed = failed = 0
def check(name, got, exp):
    global passed, failed
    if got == exp: passed += 1
    else:
        failed += 1; print("FAIL", name, "\n   got", got, "\n   exp", exp)

CUST = {"id": "C-1", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 100, "last_active_days": 1, "avg_monthly_out": 10000, "home_geo": "Dhaka"}
CUST2 = dict(CUST, id="C-2")
from datetime import datetime, timedelta
def T(sec):
    return (datetime.fromisoformat("2026-12-10T22:00:00+06:00") + timedelta(seconds=sec)).isoformat()
def env(sid, seq, typ, sec, **kw):
    e = {"session_id": sid, "seq": seq, "type": typ, "ts": T(sec), "received_at": T(sec)}; e.update(kw); return e
def start(sid, rules, cap=5, accounts=None, default=None):
    accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}, {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]
    return env(sid, 1, "SESSION_START", 0, config={"night_start": T(0), "night_end": T(7000), "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500, "accounts": accounts,
        "rules": {"version": "v", "default": default or {"decision": "APPROVE", "reason": "NONE"}, "rules": [{"id": f"R{i}", "priority": p, "enabled": en, "text": t} for i, (p, en, t) in enumerate(rules, 1)]}})
def upd(sid, seq, sec, rules):
    return env(sid, seq, "RULES_UPDATE", sec, rules={"version": "u", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [{"id": f"U{i}", "priority": p, "enabled": en, "text": t} for i, (p, en, t) in enumerate(rules, 1)]})
def tr(sid, seq, sec, amt, cp="X-1", rail="NPSB", cust=CUST, acct="A-1", first_seen=None, memo=None, device="D1"):
    e = env(sid, seq, "TRANSFER", sec, customer=cust, account_id=acct, amount=amt, rail=rail, device_id=device, geo="Dhaka", counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen})
    if memo is not None: e["memo"] = memo
    return e
def login(sid, seq, sec, ok, cust=CUST, dev="D1"):
    return env(sid, seq, "LOGIN", sec, customer=cust, device_id=dev, geo="Dhaka", success=ok)

async def run():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        async def P(e): 
            r = await c.post("/decide", json=e); return r.status_code, r.json()

        # ================= API / validation =================
        s = "API"
        check("health", (await c.get("/health")).json(), {"status": "ok"})
        check("unknown session", await P(env(s, 2, "SIM_SWAP", 1, customer=CUST)), (400, {"error": "UNKNOWN_SESSION"}))
        check("start ok", await P(start(s, [])), (200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}))
        ACK = (200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})
        bads = [
            ("missing customer", env(s, 2, "SIM_SWAP", 1), "MISSING_FIELD"),
            ("null customer", env(s, 2, "SIM_SWAP", 1, customer=None), "MISSING_FIELD"),
            ("bad segment", env(s, 2, "SIM_SWAP", 1, customer=dict(CUST, segment="KING")), "INVALID_FIELD"),
            ("bad ts", dict(env(s, 2, "SIM_SWAP", 1, customer=CUST), ts="2026-12-10 22:00:00"), "INVALID_FIELD"),
            ("bad ts tz", dict(env(s, 2, "SIM_SWAP", 1, customer=CUST), ts="2026-12-10T22:00:00Z"), "INVALID_FIELD"),
            ("missing ts", {k: v for k, v in env(s, 2, "SIM_SWAP", 1, customer=CUST).items() if k != "ts"}, "MISSING_FIELD"),
            ("unknown type", env(s, 2, "WIRE", 1, customer=CUST), "UNKNOWN_TYPE"),
            ("amount float", tr(s, 2, 1, 10.5), "INVALID_FIELD"),
            ("amount zero", tr(s, 2, 1, 0), "INVALID_FIELD"),
            ("amount bool", tr(s, 2, 1, True), "INVALID_FIELD"),
            ("amount string", tr(s, 2, 1, "100"), "INVALID_FIELD"),
            ("bad rail", tr(s, 2, 1, 10, rail="SWIFT"), "INVALID_FIELD"),
            ("unknown account", tr(s, 2, 1, 10, acct="A-77"), "UNKNOWN_ACCOUNT"),
            ("internal unknown cp", tr(s, 2, 1, 10, rail="INTERNAL", cp="A-77"), "UNKNOWN_ACCOUNT"),
            ("first_seen bad date", tr(s, 2, 1, 10, first_seen="2026-13-45"), "INVALID_FIELD"),
            ("success not bool", login(s, 2, 1, "yes"), "INVALID_FIELD"),
            ("verdict bad", env(s, 2, "ANALYST_VERDICT", 1, ref_seq=1, verdict="MAYBE"), "INVALID_FIELD"),
            ("memo number", tr(s, 2, 1, 10, memo=5), "INVALID_FIELD"),
        ]
        for name, e, code in bads:
            check("400 " + name, await P(e), (400, {"error": code}))
        e = tr(s, 2, 1, 10); del e["counterparty"]["first_seen"]
        check("400 first_seen key absent", await P(e), (400, {"error": "MISSING_FIELD"}))
        # invalid events did not consume seq 2: every type now valid in order
        valid = [
            env(s, 2, "LOGIN", 10, customer=CUST, device_id="D1", geo="Dhaka", success=True),
            env(s, 3, "DEVICE_CHANGE", 20, customer=CUST, old_device_id="D1", new_device_id="D2"),
            env(s, 4, "SIM_SWAP", 30, customer=CUST),
            env(s, 5, "PASSWORD_RESET", 40, customer=CUST, device_id="D2", method="SMS_OTP"),
            env(s, 6, "BENEFICIARY_ADD", 50, customer=CUST, beneficiary={"account_id": "X-1", "bank": "B", "name": "N"}),
        ]
        for e in valid:
            check("ack " + e["type"], await P(e), ACK)
        st, b = await P(tr(s, 7, 60, 100, memo=None)); check("transfer null memo", (st, b["decision"], b["balance_after"]), (200, "APPROVE", 99900))
        st, b = await P(env(s, 8, "MFS_CASHOUT", 70, customer=CUST, account_id="A-1", amount=100, agent_id="AG1", geo="Dhaka")); check("cashout", (b["decision"], b["balance_after"]), ("APPROVE", 99800))
        st, b = await P(env(s, 9, "CARD_TXN", 80, customer=CUST, account_id="A-1", amount=100, card_id="K1", merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS")); check("card", b["balance_after"], 99700)
        st, b = await P(env(s, 10, "BILL_PAY", 90, customer=CUST, account_id="A-1", amount=100, biller_category="GAS")); check("bill", b["balance_after"], 99600)
        st, b = await P(env(s, 11, "SALARY_CREDIT", 100, customer=CUST, account_id="A-1", amount=400, source="ACME")); check("salary", (b["decision"], b["reason_codes"], b["balance_after"]), ("APPROVE", ["NONE"], 100000))
        st, b = await P(env(s, 12, "REMITTANCE_IN", 110, customer=CUST2, account_id="A-2", amount=50, source_country="MY")); check("remit", b["balance_after"], 50)
        check("verdict ack", await P(env(s, 13, "ANALYST_VERDICT", 120, ref_seq=7, verdict="LEGIT")), ACK)
        check("end ack", await P(env(s, 14, "SESSION_END", 130)), ACK)
        check("dup after end", (await P(tr(s, 7, 60, 100, memo=None)))[1]["balance_after"], 99900)
        check("mismatch", await P(tr(s, 7, 60, 101)), (409, {"error": "PAYLOAD_MISMATCH"}))
        check("dup start", (await P(start(s, [])))[0], 200)

        # ================= compile failure =================
        s = "CF1"  # failed SESSION_START: 422, default applies, duplicate repeats 422
        st0 = start(s, [(1, True, "big_hold"), (2, True, "FAIL x")], default={"decision": "HOLD", "reason": "MULE_ACTIVITY"})
        check("start 422", await P(st0), (422, {"error": "COMPILATION_FAILED"}))
        check("start 422 dup", await P(st0), (422, {"error": "COMPILATION_FAILED"}))
        st, b = await P(tr(s, 2, 10, 10))
        check("default after failed start", (b["decision"], b["reason_codes"], b["matched_rules"], b["facts"]), ("HOLD", ["MULE_ACTIVITY"], [], {}))
        s = "CF2"  # failed RULES_UPDATE keeps previous ruleset, takes its seq
        await P(start(s, [(1, True, "big_hold")]))
        check("update 422", await P(upd(s, 2, 10, [(1, True, "FAIL y")])), (422, {"error": "COMPILATION_FAILED"}))
        st, b = await P(tr(s, 3, 20, 60000)); check("previous ruleset kept", (b["decision"], b["matched_rules"]), ("HOLD", ["R1"]))
        check("update ok", await P(upd(s, 4, 30, [(1, True, "small_hold")])), ACK)
        st, b = await P(tr(s, 5, 40, 30000)); check("new ruleset live", (b["decision"], b["matched_rules"]), ("APPROVE", []))
        s = "CF3"  # disabled rule that cannot compile is ignored, its facts not echoed
        check("disabled FAIL not compiled", await P(start(s, [(1, False, "FAIL z"), (2, False, "disabled_fact"), (3, True, "big_hold")])), ACK)
        st, b = await P(tr(s, 2, 10, 10)); check("disabled facts absent", b["facts"], {})

        # ================= ruleset update sees history =================
        s = "HIST"
        await P(start(s, [(1, True, "big_hold")]))
        await P(login(s, 2, 60, False)); await P(login(s, 3, 120, False))
        check("upd", await P(upd(s, 4, 180, [(1, True, "fail45")])), ACK)
        st, b = await P(tr(s, 5, 240, 10))
        check("new feature sees earlier logins", (b["decision"], b["facts"], b["matched_rules"]), ("DECLINE", {"f.failed_logins_45m": 2}, ["U1"]))

        # ================= evaluation: priority, ties, stop, unknown, severity =================
        s = "EV"
        await P(start(s, [(5, True, "small_hold"), (5, True, "approve_small_stop"), (9, True, "unknown"), (9, True, "not_unknown")]))
        st, b = await P(tr(s, 2, 10, 50)); check("tie by id + stop", (b["decision"], b["matched_rules"], b["reason_codes"]), ("HOLD", ["R1", "R2"], ["CARD_TESTING"]))
        st, b = await P(tr(s, 3, 20, 500)); check("unknown neq false, not(unknown eq) true", (b["matched_rules"], b["facts"]), (["R1", "R4"], {}))

        # ================= ledger =================
        s = "LED"
        await P(start(s, [(1, True, "big_hold"), (0, True, "cf")], cap=10))
        st, b = await P(tr(s, 2, 10, 60000, rail="INTERNAL", cp="A-2")); check("internal hold", (b["decision"], b["balance_after"]), ("HOLD", 40000))
        st, b = await P(env(s, 3, "REMITTANCE_IN", 20, customer=CUST2, account_id="A-2", amount=1, source_country="MY")); check("receiver not credited on hold", b.get("balance_after", b), 1)
        await P(env(s, 4, "ANALYST_VERDICT", 30, ref_seq=2, verdict="LEGIT"))
        st, b = await P(env(s, 5, "REMITTANCE_IN", 40, customer=CUST2, account_id="A-2", amount=1, source_country="MY")); check("LEGIT credits receiver", b["balance_after"], 60002)
        await P(env(s, 6, "ANALYST_VERDICT", 50, ref_seq=2, verdict="FRAUD"))
        st, b = await P(tr(s, 7, 60, 1)); check("repeat verdict no money effect", b["balance_after"], 39999)
        st, b = await P(tr(s, 8, 70, 60000, cp="X-9")); check("hold 2", (b["decision"], b["balance_after"]), ("DECLINE", 39999))
        st, b = await P(tr(s, 9, 80, 30000, cp="X-9")); check("small approve", b["balance_after"], 9999)
        await P(env(s, 10, "ANALYST_VERDICT", 90, ref_seq=9, verdict="FRAUD"))
        st, b = await P(tr(s, 11, 100, 1, cp="X-9")); check("FRAUD on approved transfer marks payee", (b["decision"], b["facts"].get("counterparty.confirmed_fraud"), b["balance_after"]), ("DECLINE", True, 9999))
        st, b = await P(tr(s, 12, 110, 1, cp="X-10")); check("other payee fine", (b["decision"], b["facts"].get("counterparty.confirmed_fraud")), ("APPROVE", False))
        await P(env(s, 13, "ANALYST_VERDICT", 120, ref_seq=99, verdict="FRAUD"))
        check("verdict on future seq harmless", (await P(tr(s, 14, 130, 1)))[1]["balance_after"], 9997)

        s = "FRZ"
        await P(start(s, [(1, True, "big_decline_freeze"), (2, True, "big_hold")], cap=1))
        st, b = await P(tr(s, 2, 10, 50000)); check("hold uses capacity", b["decision"], "HOLD")
        st, b = await P(tr(s, 3, 20, 50000)); check("capacity exceeded", (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]), ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R2"], 0))
        await P(env(s, 4, "SALARY_CREDIT", 3700, customer=CUST, account_id="A-1", amount=200000, source="X"))
        st, b = await P(tr(s, 5, 3710, 50000)); check("new hour capacity", b["decision"], "HOLD")
        st, b = await P(tr(s, 6, 3720, 90000)); check("decline+freeze", (b["decision"], b["actions"], b["matched_rules"], b["balance_after"]), ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}], ["R1"], 150000))
        st, b = await P(tr(s, 7, 3730, 1)); check("frozen", (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"]), ("DECLINE", ["ACCOUNT_FROZEN"], [], []))
        st, b = await P(env(s, 8, "SALARY_CREDIT", 3740, customer=CUST, account_id="A-1", amount=5, source="X")); check("credit into frozen", b["balance_after"], 150005)
        st, b = await P(tr(s, 9, 3750, 1, acct="A-2", cust=CUST2)); check("insufficient", (b["decision"], b["reason_codes"], b["balance_after"]), ("DECLINE", ["INSUFFICIENT_FUNDS"], 0))

        # ================= ordering / concurrency =================
        s = "ORD"
        await P(start(s, [(1, True, "big_hold")]))
        # pending duplicate: seq 3 sent twice before seq 2
        f1 = asyncio.ensure_future(P(tr(s, 3, 20, 70000))); f2 = asyncio.ensure_future(P(tr(s, 3, 20, 70000)))
        await asyncio.sleep(0.05)
        r2 = await P(tr(s, 2, 10, 20000)); r3a, r3b = await f1, await f2
        check("ooo processed in order", (r2[1]["balance_after"], r3a[1]["balance_after"]), (80000, 10000))
        check("pending dup same answer", r3a, r3b)
        t0 = time.time(); r = await P(tr(s, 5, 40, 1)); dt = time.time() - t0
        check("gap timeout ~1.5s", 1.4 < dt < 2.5, True)
        check("after gap", r[1]["balance_after"], 9999)
        check("stale", await P(tr(s, 4, 30, 1)), (409, {"error": "STALE_SEQ"}))
        # burst: 30 shuffled events, 3 sessions in parallel, must be identical
        import random
        async def night(sid):
            await P(start(sid, [(1, True, "big_hold")], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 25000}]))
            evs = [env(sid, i, "BILL_PAY", i * 10, customer=CUST, account_id="A-1", amount=1000, biller_category="GAS") for i in range(2, 32)]
            random.shuffle(evs)
            rs = await asyncio.gather(*(P(e) for e in evs))
            return sorted((e["seq"], r[1]["decision"], r[1]["balance_after"]) for e, r in zip(evs, rs))
        outs = await asyncio.gather(*(night(f"B{i}") for i in range(3)))
        check("burst sessions identical", outs[0] == outs[1] == outs[2], True)
        check("burst ledger", [x[2] for x in outs[0]][:3] + [outs[0][-1][1]], [24000, 23000, 22000, "DECLINE"])
        check("burst never negative", min(x[2] for x in outs[0]) >= 0, True)

# ================= features (direct, boundaries) =================
def feature_tests():
    base = parse_ts(T(3600 * 2)).timestamp()
    def H(typ, sec_before, **kw):
        e = {"type": typ, "_t": base - sec_before}; e.update(kw); return e
    cur_tr = {"type": "TRANSFER", "account_id": "A-1", "customer": {"id": "C-1"}, "device_id": "D1", "amount": 500, "counterparty": {"account_id": "X-1", "first_seen": None}}
    cur_card = {"type": "CARD_TXN", "account_id": "A-1", "customer": {"id": "C-1"}, "card_id": "K1", "amount": 50}
    cur_cash = {"type": "MFS_CASHOUT", "account_id": "A-1", "customer": {"id": "C-1"}, "agent_id": "AG9", "amount": 700}
    acct = dict(account_id="A-1", customer={"id": "C-1"})
    for name, spec in FEATURES.items():
        if spec.window is None: continue
        w = spec.window * 60
        cur = cur_card if "CARD_TXN" in spec.types and spec.key == "card" else (cur_cash if spec.types == ("MFS_CASHOUT",) else cur_tr)
        typ = spec.types[0]
        ev = {"amount": 10000 if name == "f.dev_big_60m" else 100, "agent_id": "AG1", "card_id": "K1", "device_id": "D1", "success": False, "counterparty": {"account_id": "X-1", "first_seen": None}, **acct}
        if spec.key == "payee": ev["account_id"] = "A-5"
        if name == "f.cust_amt_60m": typ = "TRANSFER"
        inside = H(typ, w, **ev); outside = H(typ, w + 1, **ev)
        v_in = compute_feature(name, cur, base, [inside]); v_out = compute_feature(name, cur, base, [outside])
        cur_counts = spec.include_current and cur["type"] in spec.types
        empty = compute_feature(name, cur, base, [])
        check(f"{name} boundary differs", v_in != v_out, True)
        if spec.kind == "count": check(f"{name} empty=0", empty, 0)
        if spec.kind == "sum": check(f"{name} empty", empty, cur["amount"] if cur_counts else 0)
        if spec.kind == "max": check(f"{name} empty", empty, (cur["amount"] if cur_counts else MISSING))
        if spec.kind == "distinct": check(f"{name} empty", empty, 1 if cur_counts else 0)
    # specific values
    cur = cur_tr
    hist = [H("LOGIN", 100, success=False, customer={"id": "C-1"}, device_id="D1"), H("LOGIN", 200, success=True, customer={"id": "C-1"}, device_id="D2"),
            H("LOGIN", 50, success=False, customer={"id": "C-2"}, device_id="D1"), H("SIM_SWAP", 3599, customer={"id": "C-1"}),
            H("TRANSFER", 600, amount=7000, memo="hello", **acct, counterparty={"account_id": "X-1", "first_seen": "2026-01-01"}, device_id="D1"),
            H("MFS_CASHOUT", 300, amount=2000, **acct, agent_id="AG1"),
            H("TRANSFER", 60, amount=3000, **acct, counterparty={"account_id": "X-2", "first_seen": None}, device_id="D1")]
    exp = {"f.failed_logins_20m": 1, "f.mins_since_fail": 1, "f.mins_since_login": 3, "f.mins_since_sim_swap": 59, "f.devices_60m": 2,
           "f.dev_fail_30m": 2, "f.dev_people_60m": 2, "f.last_memo": MISSING, "f.last_out_memo": MISSING, "f.out_sum_15m": 12000, "f.out_count_10m": 3,
           "f.out_new_sum_90m": 3000, "f.tr_max_60m": 7000, "f.cust_amt_60m": 10000, "f.mins_since_out": 1, "f.out_sum_30m_inc": 12500,
           "f.senders_15m": 1, "f.payers_60m": 1, "f.mins_since_reset": MISSING, "f.new_device": MISSING, "f.agents_90m": 1}
    for k, v in exp.items():
        check(f"value {k}", compute_feature(k, cur, base, hist), v)
    hist2 = hist + [H("TRANSFER", 30, amount=1, **acct, memo="last one", counterparty={"account_id": "X-1", "first_seen": None}, device_id="D1")]
    check("last_memo", compute_feature("f.last_memo", cur, base, hist2), "last one")
    hist3 = hist2 + [H("MFS_CASHOUT", 20, amount=5, **acct, agent_id="AG2", memo="cash memo"),
                     H("PASSWORD_RESET", 610, customer={"id": "C-1"}, method="CALL_CENTER"),
                     H("PASSWORD_RESET", 400, customer={"id": "C-2"}, method="SMS_OTP"),
                     H("DEVICE_CHANGE", 179, customer={"id": "C-1"}, old_device_id="D1", new_device_id="D9")]
    check("last_out_memo (cash-out is latest)", compute_feature("f.last_out_memo", cur, base, hist3), "cash memo")
    check("last_memo ignores cash-out", compute_feature("f.last_memo", cur, base, hist3), "last one")
    check("last_reset_method same customer", compute_feature("f.last_reset_method", cur, base, hist3), "CALL_CENTER")
    check("mins_since_reset floors", compute_feature("f.mins_since_reset", cur, base, hist3), 10)
    check("mins_since_device_change floors", compute_feature("f.mins_since_device_change", cur, base, hist3), 2)
    check("new_device", compute_feature("f.new_device", cur, base, hist3), "D9")
    check("mins_since_out uses latest", compute_feature("f.mins_since_out", cur, base, hist3), 0)
    check("cash_max_45m", compute_feature("f.cash_max_45m", cur_cash, base, hist3), 2000)
    check("agents_90m distinct incl current", compute_feature("f.agents_90m", cur_cash, base, hist3), 3)
    check("cash_count_60m by customer", compute_feature("f.cash_count_60m", cur_cash, base, hist3), 2)
    check("card feature missing on transfer", compute_feature("f.card_30m", cur, base, hist), MISSING)
    # builtins
    class Ctx: history = hist + [H("BENEFICIARY_ADD", 125, customer={"id": "C-1"}, beneficiary={"account_id": "X-1"})]; confirmed_fraud = set()
    Ctx.available = staticmethod(lambda a: 4242)
    ev = dict(cur_tr, geo="Dhaka", customer={"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 0}, counterparty={"account_id": "X-1", "first_seen": "2026-12-01"})
    check("balance", compute_builtin("account.balance", ev, base, Ctx), 4242)
    check("hour", compute_builtin("txn.hour", ev, base, Ctx), 0)
    check("geo_is_home", compute_builtin("txn.geo_is_home", ev, base, Ctx), True)
    check("pct avg 0", compute_builtin("txn.amount_pct_of_monthly_avg", ev, base, Ctx), 50000)
    check("is_new false", compute_builtin("counterparty.is_new", ev, base, Ctx), False)
    check("first_seen_days (Dhaka calendar)", compute_builtin("counterparty.first_seen_days", ev, base, Ctx), 10)
    check("benef mins", compute_builtin("counterparty.mins_since_beneficiary_add", ev, base, Ctx), 2)
    check("confirmed false", compute_builtin("counterparty.confirmed_fraud", ev, base, Ctx), False)
    check("geo missing on card", compute_builtin("txn.geo_is_home", dict(cur_card, customer={"home_geo": "Dhaka"}), base, Ctx), MISSING)
    check("is_new missing on card", compute_builtin("counterparty.is_new", cur_card, base, Ctx), MISSING)

def operator_tests():
    M = MISSING
    cases = [("eq", True, 1, False), ("eq", 1, True, False), ("eq", 1, 1, True), ("eq", "a", "A", False), ("neq", M, 5, False), ("neq", None, 5, False),
             ("neq", "x", 5, False), ("neq", "x", "y", True), ("not_in", M, [1], False), ("not_in", 3, [], True), ("in", 3, [], False), ("in", 1, [True], False),
             ("in", "BD", ["BD"], True), ("gt", True, 0, False), ("gte", 5, 5, True), ("lt", "4", 5, False), ("lte", 2**40, 2**40, True),
             ("contains_any", "Send INVEST now", ["invest"], True), ("contains_any", "abc", [], False), ("contains_any", "abc", [""], True),
             ("contains_any", 123, ["1"], False), ("contains_any", "লটারি জিতেছেন", ["লটারি"], True), ("contains_any", "é", ["é"], True),
             ("is_missing", M, None, True), ("is_missing", None, None, True), ("is_missing", "", None, False), ("eq", M, None, False)]
    for op, f, v, exp in cases:
        check(f"op {op} {f!r} {v!r}", eval_leaf(op, f, v), exp)
    check("empty all", eval_cond({"all": []}, lambda n: M), True)
    check("empty any", eval_cond({"any": []}, lambda n: M), False)
    check("not missing", eval_cond({"not": {"fact": "x", "op": "eq", "value": 1}}, lambda n: M), True)

asyncio.run(run())
feature_tests()
operator_tests()
print(f"passed={passed} failed={failed}")
