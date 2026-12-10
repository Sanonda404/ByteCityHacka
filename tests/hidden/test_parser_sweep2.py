"""Second, unseen parser sweep: phrasings written after the B1-B10 fixes, to check the fixes
did not overfit. Expected rules hand-derived from RL §1.7 / §2.
Run: python -I tests/hidden/test_parser_sweep2.py"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from app import compiler
def L(f, op, v=None): return {"fact": f, "op": op, "value": v}
HK = ("HOLD", "CARD_TESTING", False, False); HM = ("HOLD", "MULE_ACTIVITY", False, False)
HA = ("HOLD", "ACCOUNT_TAKEOVER", False, False); HS = ("HOLD", "SOCIAL_ENGINEERING_SCAM", False, False)
DMs = ("DECLINE", "MULE_ACTIVITY", False, True)
CASES = [
 ("S01", 'If the memo contains any of these, ignoring case: "bill payment", "card", hold it for the analysts as a social engineering scam, and keep checking the rest.',
  L("event.memo", "contains_any", ["bill payment", "card"]), HS),
 ("S02", 'If the payee\'s name is "Card Palace" and the amount is 1000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.',
  {"all": [L("event.counterparty.name", "eq", "Card Palace"), L("event.amount", "gte", 1000)]}, HM),
 ("S03", 'If the biller category is one of these: "GAS", "WATER", hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.biller_category", "in", ["GAS", "WATER"]), HM),
 ("S04", 'If the card payment was made at a merchant whose category is "BILL PAYMENT SERVICES", hold it as card testing and keep checking the rest.',
  L("event.merchant.category", "eq", "BILL PAYMENT SERVICES"), HK),
 ("S05", 'Hold it for the analysts as card testing and keep checking the rest when the same card was used for 3 or more card payments in the 15 minutes before this one.',
  L("f.card_txn_15m", "gte", 3), HK),
 ("S06", 'If the account made 4 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 25 minutes before this one, decline it as mule activity and don\'t check any further rules.',
  L("f.out_count_25m", "gte", 4), DMs),
 ("S07", 'If the customer is something other than a salaried customer, hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.customer.segment", "neq", "SALARIED"), HM),
 ("S08", 'If the MFS agent who paid the cash out is none of these: "AG-1", "AG-2", hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.agent_id", "not_in", ["AG-1", "AG-2"]), HM),
 ("S09", 'If the customer\'s home city is "Khulna", hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.customer.home_geo", "eq", "Khulna"), HM),
 ("S10", 'If whether this was made in the customer\'s home city is false and the amount is more than 20000, hold it for the analysts as an account takeover, and keep checking the rest.',
  {"all": [L("txn.geo_is_home", "eq", False), L("event.amount", "gt", 20000)]}, HA),
 ("S11", 'If the payee\'s account is one of these: "X-1", "X-2", decline it as mule activity and don\'t check any further rules.',
  L("event.counterparty.account_id", "in", ["X-1", "X-2"]), DMs),
 ("S12", 'If the device used is "D-1" and the customer failed to log in 2 or more times in the 20 minutes before this one, hold it for the analysts as an account takeover, and keep checking the rest.',
  {"all": [L("event.device_id", "eq", "D-1"), L("f.failed_logins_20m", "gte", 2)]}, HA),
 ("S13", 'If the amount equals the number 5000, hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.amount", "eq", 5000), HM),
 ("S14", 'If whether the payee has been confirmed as a fraudster equals the string "true", decline it as mule activity and don\'t check any further rules.',
  L("counterparty.confirmed_fraud", "eq", "true"), DMs),
 ("S15", 'If the reset method of the customer\'s latest password reset is "CALL_CENTER", hold it for the analysts as an account takeover, and keep checking the rest.',
  L("f.last_reset_method", "eq", "CALL_CENTER"), HA),
 ("S16", 'For students, if the amount is more than 50000, hold it for the analysts as mule activity, and keep checking the rest.',
  {"all": [L("event.customer.segment", "eq", "STUDENT"), L("event.amount", "gt", 50000)]}, HM),
 ("S17", 'If the remittance came from one of these: "AE", "MY", approve it with no fraud reason and keep checking the rest.',
  L("event.source_country", "in", ["AE", "MY"]), ("APPROVE", "NONE", False, False)),
 ("S18", 'If the card used is something other than "K-9", hold it as card testing and keep checking the rest.',
  L("event.card_id", "neq", "K-9"), HK),
 ("S19", 'If the memo of this account\'s latest earlier transfer contains any of these, ignoring case: "loan", hold it for the analysts as a social engineering scam, and keep checking the rest.',
  L("f.last_memo", "contains_any", ["loan"]), HS),
 ("S20", 'If either the device used is "D-7" or the payee\'s bank is "Card Bank", hold it for the analysts as an account takeover, and keep checking the rest.',
  {"any": [L("event.device_id", "eq", "D-7"), L("event.counterparty.bank", "eq", "Card Bank")]}, HA),
]
def norm(c):
    if "fact" in c: return ("leaf", c["fact"], c["op"], json.dumps(c.get("value") if c["op"] != "is_missing" else None))
    for k in ("all", "any"):
        if k in c: return (k, tuple(norm(x) for x in c[k]))
    return ("not", norm(c["not"]))
res = []
for cid, text, when, outc in CASES:
    try: got = compiler._fallback(text); err = None
    except Exception as e: got, err = None, repr(e)
    ok = got is not None and norm(got["when"]) == norm(when) and (got["decision"], got["reason"], got["freeze"], got["stop"]) == outc
    res.append({"id": cid, "status": "PASS" if ok else "FAIL", "text": text, "expected": when, "got": got, "error": err})
    if not ok: print("FAIL", cid, text[:80], "\n   exp", json.dumps(when), "\n   got", json.dumps(got["when"]) if got else err)
json.dump(res, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "parser_sweep2_results.json"), "w"), indent=1)
print({s: sum(r["status"] == s for r in res) for s in ("PASS", "FAIL")})
