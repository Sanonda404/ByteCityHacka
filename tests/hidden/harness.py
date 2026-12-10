"""Hidden-test harness. Expectations come from the official PDFs only, never from the app.

Rules whose text starts with "JSON:" are injected as already-compiled rules (so engine,
feature and pipeline tests do not depend on the English parser). Every other text goes
through the app's real compiler (the built-in parser when no ANTHROPIC_API_KEY is set).
"""
import asyncio, json, os, sys, copy, itertools
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, ROOT)
import logging; logging.disable(logging.CRITICAL)
import httpx
from app import compiler
from app.main import app

_orig = compiler.compile_text
async def _compile(text, started):
    if text.startswith("JSON:"):
        r = json.loads(text[5:])
        return {"when": r["when"], "decision": r["decision"], "reason": r["reason"],
                "freeze": bool(r.get("freeze")) and r["decision"] == "DECLINE", "stop": bool(r.get("stop"))}
    return await _orig(text, started)
compiler.compile_text = _compile

RESULTS = []          # dicts: id, cat, scenario, status, detail, ref
_sid = itertools.count(1)

def jrule(rid, when, decision="HOLD", reason="MULE_ACTIVITY", freeze=False, stop=False, priority=10, enabled=True):
    return {"id": rid, "priority": priority, "enabled": enabled,
            "text": "JSON:" + json.dumps({"when": when, "decision": decision, "reason": reason, "freeze": freeze, "stop": stop})}

def erule(rid, text, priority=10, enabled=True):
    return {"id": rid, "priority": priority, "enabled": enabled, "text": text}

def ruleset(rules, default=("APPROVE", "NONE")):
    return {"version": "H", "default": {"decision": default[0], "reason": default[1]}, "rules": rules}

def T(h, m, s=0, day=10):
    return f"2026-12-{day:02d}T{h:02d}:{m:02d}:{s:02d}+06:00"

def cust(cid="C-1", **kw):
    c = {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
         "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}
    c.update(kw); return c

class Night:
    """Builds events for one session; seq assigned in call order."""
    def __init__(self, rules=None, accounts=None, cap=5, default=("APPROVE", "NONE")):
        self.sid = f"HID-{next(_sid)}"
        self.seq = 0
        self.accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                                     {"account_id": "A-2", "customer_id": "C-2", "balance": 100000}]
        self.start = self._ev("SESSION_START", T(22, 0), config={
            "night_start": T(22, 0), "night_end": T(4, 0, day=11), "hold_capacity_per_hour": cap,
            "gap_timeout_ms": 1500, "accounts": self.accounts, "rules": ruleset(rules or [], default)})
    def _ev(self, typ, ts, seq=None, **kw):
        if seq is None:
            self.seq += 1; seq = self.seq
        e = {"session_id": self.sid, "seq": seq, "type": typ, "ts": ts, "received_at": ts}
        e.update(kw); return e
    def transfer(self, ts, amount, cp="X-9", first_seen=None, rail="NPSB", c=None, acct="A-1", device="D-1", geo="Dhaka", memo=None, **kw):
        e = self._ev("TRANSFER", ts, customer=c or cust(), account_id=acct, amount=amount, rail=rail, device_id=device, geo=geo,
                     counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen}, **kw)
        if memo is not None: e["memo"] = memo
        return e
    def card(self, ts, amount, card="K-1", c=None, acct="A-1", mode="ONLINE", country="BD", cat="GROCERY"):
        return self._ev("CARD_TXN", ts, customer=c or cust(), account_id=acct, amount=amount, card_id=card,
                        merchant={"id": "M-1", "category": cat, "country": country}, entry_mode=mode)
    def cash(self, ts, amount, agent="AG-1", c=None, acct="A-1", geo="Dhaka", memo=None):
        e = self._ev("MFS_CASHOUT", ts, customer=c or cust(), account_id=acct, amount=amount, agent_id=agent, geo=geo)
        if memo is not None: e["memo"] = memo
        return e
    def bill(self, ts, amount, c=None, acct="A-1", cat="ELECTRICITY"):
        return self._ev("BILL_PAY", ts, customer=c or cust(), account_id=acct, amount=amount, biller_category=cat)
    def salary(self, ts, amount, c=None, acct="A-1"):
        return self._ev("SALARY_CREDIT", ts, customer=c or cust(), account_id=acct, amount=amount, source="ACME")
    def remit(self, ts, amount, c=None, acct="A-1"):
        return self._ev("REMITTANCE_IN", ts, customer=c or cust(), account_id=acct, amount=amount, source_country="AE")
    def login(self, ts, success, device="D-1", c=None, geo="Dhaka"):
        return self._ev("LOGIN", ts, customer=c or cust(), device_id=device, geo=geo, success=success)
    def sim(self, ts, c=None):
        return self._ev("SIM_SWAP", ts, customer=c or cust())
    def devchange(self, ts, new="D-2", old="D-1", c=None):
        return self._ev("DEVICE_CHANGE", ts, customer=c or cust(), old_device_id=old, new_device_id=new)
    def reset(self, ts, method="SMS_OTP", c=None, device="D-1"):
        return self._ev("PASSWORD_RESET", ts, customer=c or cust(), device_id=device, method=method)
    def benadd(self, ts, acct_id="X-9", c=None):
        return self._ev("BENEFICIARY_ADD", ts, customer=c or cust(), beneficiary={"account_id": acct_id, "bank": "B", "name": "N"})
    def verdict(self, ts, ref, v):
        return self._ev("ANALYST_VERDICT", ts, ref_seq=ref, verdict=v)
    def update(self, ts, rules, default=("APPROVE", "NONE")):
        return self._ev("RULES_UPDATE", ts, rules=ruleset(rules, default))
    def end(self, ts):
        return self._ev("SESSION_END", ts)

_client = None
async def post(e, raw=None):
    if raw is not None:
        r = await _client.post("/decide", content=raw, headers={"content-type": "application/json"})
    else:
        r = await _client.post("/decide", json=e)
    try: body = r.json()
    except Exception: body = r.text
    return r.status_code, body

async def run_seq(events):
    """Send events one at a time in the given order, return list of (status, body)."""
    out = []
    for e in events:
        out.append(await post(e))
    return out

def _match(got, exp):
    """exp is a dict of fields to compare; facts compared as subset where key must be present."""
    status, body = got
    problems = []
    if "status" in exp and status != exp["status"]:
        problems.append(f"status {status} != {exp['status']}")
    if not isinstance(body, dict):
        return problems + [f"body not JSON object: {body!r}"]
    for k, v in exp.items():
        if k == "status": continue
        if k == "facts":
            f = body.get("facts") or {}
            for fk, fv in v.items():
                if fk not in f: problems.append(f"facts[{fk}] absent, expected {fv!r}")
                elif f[fk] != fv or type(f[fk]) is not type(fv):
                    problems.append(f"facts[{fk}]={f[fk]!r} expected {fv!r}")
        elif k == "facts_absent":
            f = body.get("facts") or {}
            for fk in v:
                if fk in f: problems.append(f"facts[{fk}] present (={f[fk]!r}) but must not be echoed")
        else:
            if body.get(k) != v: problems.append(f"{k}={body.get(k)!r} expected {v!r}")
    return problems

def record(tid, cat, scenario, ref, got, exp, ambiguous=False, inputs=None):
    probs = _match(got, exp)
    status = "PASS" if not probs else ("AMBIGUOUS" if ambiguous else "FAIL")
    RESULTS.append({"id": tid, "cat": cat, "scenario": scenario, "ref": ref, "status": status,
                    "expected": exp, "got": {"status": got[0], "body": got[1]}, "problems": probs, "inputs": inputs})

REG = []
def test(tid, cat, scenario, ref, ambiguous=False):
    def deco(fn):
        REG.append((tid, cat, scenario, ref, ambiguous, fn)); return fn
    return deco

async def main(selected=None):
    global _client
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        _client = c
        for tid, cat, scenario, ref, amb, fn in REG:
            if selected and tid not in selected: continue
            try:
                await fn(lambda got, exp, sub="", inputs=None, tid=tid: record(tid + sub, cat, scenario, ref, got, exp, amb, inputs))
            except Exception as ex:  # noqa
                import traceback
                RESULTS.append({"id": tid, "cat": cat, "scenario": scenario, "ref": ref, "status": "ERROR",
                                "problems": [repr(ex), traceback.format_exc()[-600:]], "expected": None, "got": None, "inputs": None})
