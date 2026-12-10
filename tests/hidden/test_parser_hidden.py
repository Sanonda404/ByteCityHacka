"""Compile-level hidden tests for the built-in English parser (the path used when no
ANTHROPIC_API_KEY is set, the LLM fails, or the LLM is slower than 3 s).
Expected compiled rules are written by hand from RL §1.7 and §2 (keyword table).
Run: python -I tests/hidden/test_parser_hidden.py
"""
import json, os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, ROOT)
from app import compiler

def L(f, op, v): return {"fact": f, "op": op, "value": v}
H = lambda reason: ("HOLD", reason, False, False)
CASES = [
 ("C01", 'If whether the payee is new equals the number 1, decline it as mule activity and don\'t check any further rules.',
  L("counterparty.is_new", "eq", 1), ("DECLINE", "MULE_ACTIVITY", False, True), "RL §1.4 'the number 1' example: a number, never true"),
 ("C02", 'If the customer is elderly and the memo contains any of these, ignoring case: "gift card", "OTP", hold it for the analysts as a social engineering scam, and keep checking the rest.',
  {"all": [L("event.customer.segment", "eq", "ELDERLY"), L("event.memo", "contains_any", ["gift card", "OTP"])]}, H("SOCIAL_ENGINEERING_SCAM"), "RL §2 event.memo"),
 ("C03", 'If the customer\'s usual city is "Rajshahi", hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.customer.home_geo", "eq", "Rajshahi"), H("MULE_ACTIVITY"), "RL §2 event.customer.home_geo"),
 ("C04", 'If the bill category is "GAS", hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.biller_category", "eq", "GAS"), H("MULE_ACTIVITY"), "RL §2 event.biller_category"),
 ("C05", 'If the device used is "D-ff02", hold it for the analysts as an account takeover, and keep checking the rest.',
  L("event.device_id", "eq", "D-ff02"), H("ACCOUNT_TAKEOVER"), "RL §2 event.device_id"),
 ("C06", 'If the card used is "K-1", hold it for the analysts as card testing, and keep checking the rest.',
  L("event.card_id", "eq", "K-1"), H("CARD_TESTING"), "RL §2 event.card_id"),
 ("C07", 'If the payee\'s account is "X-771", decline it as mule activity and don\'t check any further rules.',
  L("event.counterparty.account_id", "eq", "X-771"), ("DECLINE", "MULE_ACTIVITY", False, True), "RL §2 event.counterparty.account_id"),
 ("C08", 'If the sum of earlier transfers from this account to payees never paid before in the 90 minutes before this one is 50000 or more, hold it as mule activity and keep checking the rest.',
  L("f.out_new_sum_90m", "gte", 50000), H("MULE_ACTIVITY"), "RL §2 f.out_new_sum_90m"),
 ("C09", 'If the number of different accounts that sent transfers to this payee in the 30 minutes before this one, counting this one, is 3 or more, hold it as mule activity and keep checking the rest.',
  L("f.cp_senders_30m", "gte", 3), H("MULE_ACTIVITY"), "RL §2 f.cp_senders_30m"),
 ("C10", 'If the device has been used for 2 or more transfers or MFS cash-outs of at least 10000 Taka in the 60 minutes before this one, hold it as mule activity and keep checking the rest.',
  L("f.dev_big_60m", "gte", 2), H("MULE_ACTIVITY"), "RL §2 f.dev_big_60m"),
 ("C11", 'If the new device from the customer\'s latest device change is "D-9", hold it as an account takeover and keep checking the rest.',
  L("f.new_device", "eq", "D-9"), H("ACCOUNT_TAKEOVER"), "RL §2 f.new_device"),
 ("C12", 'If the memo of this account\'s latest earlier transfer or MFS cash-out is missing or null, hold it for the analysts as mule activity, and keep checking the rest.',
  L("f.last_out_memo", "is_missing", None), H("MULE_ACTIVITY"), "RL §2 f.last_out_memo"),
 ("C13", 'If 2 or more different customers used this device for logins or transfers in the 60 minutes before this one, hold it as an account takeover and keep checking the rest.',
  L("f.dev_people_60m", "gte", 2), H("ACCOUNT_TAKEOVER"), "RL §2 f.dev_people_60m"),
 ("C14", 'If the total amount of this customer\'s transfers and logins in the 60 minutes before this one is 50000 or more, hold it as mule activity and keep checking the rest.',
  L("f.cust_amt_60m", "gte", 50000), H("MULE_ACTIVITY"), "RL §2 f.cust_amt_60m"),
 ("C15", 'If the payee\'s first-seen date is null, hold it for the analysts as mule activity and keep checking the rest.',
  L("event.counterparty.first_seen", "eq", None), H("MULE_ACTIVITY"), "RL §1.7 'null is null' -> literal eq null, which RL §1.4 makes never true (is_missing is said 'is missing or null')", True),
 ("C16", 'For elderly customers, if the memo contains any of these, ignoring case: "OTP", then hold it for the analysts as a social engineering scam, and keep checking the rest.',
  {"all": [L("event.customer.segment", "eq", "ELDERLY"), L("event.memo", "contains_any", ["OTP"])]}, H("SOCIAL_ENGINEERING_SCAM"), "RL §1.7 wording is free, outcome first or last"),
 ("C17", 'If the customer is aged 46-59, hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.customer.age_band", "eq", "46-59"), H("MULE_ACTIVITY"), "RL §2 age_band enum"),
 ("C18", 'If the login succeeded is false, hold it as an account takeover and keep checking the rest.',
  L("event.success", "eq", False), H("ACCOUNT_TAKEOVER"), "RL §2 event.success", True),
 ("C19", 'If the customer\'s ID is "C-113", hold it for the analysts as an account takeover, and keep checking the rest.',
  L("event.customer.id", "eq", "C-113"), H("ACCOUNT_TAKEOVER"), "RL §2 event.customer.id"),
 # controls that should pass
 ("C20", 'If the customer is a student, hold it for the analysts as mule activity, and keep checking the rest.',
  L("event.customer.segment", "eq", "STUDENT"), H("MULE_ACTIVITY"), "control"),
 ("C21", 'If the card was used in person at a point of sale and the merchant\'s country is none of these: "BD", "IN", decline it as card testing and don\'t check any further rules.',
  {"all": [L("event.entry_mode", "eq", "POS"), L("event.merchant.country", "not_in", ["BD", "IN"])]}, ("DECLINE", "CARD_TESTING", False, True), "control"),
]

def norm(c):
    if isinstance(c, dict) and "fact" in c:
        v = c.get("value") if c.get("op") != "is_missing" else None
        return ("leaf", c["fact"], c["op"], json.dumps(v))
    if isinstance(c, dict) and ("all" in c or "any" in c):
        k = "all" if "all" in c else "any"
        return (k, tuple(norm(x) for x in c[k]))
    if isinstance(c, dict) and "not" in c: return ("not", norm(c["not"]))
    return ("?", json.dumps(c))

results = []
for case in CASES:
    cid, text, when, (dec, rea, frz, stop), ref = case[:5]
    amb = len(case) > 5
    try:
        got = compiler._fallback(text); err = None
    except Exception as e:  # noqa
        got, err = None, repr(e)
    ok = got is not None and norm(got["when"]) == norm(when) and (got["decision"], got["reason"], got["freeze"], got["stop"]) == (dec, rea, frz, stop)
    st = "PASS" if ok else ("AMBIGUOUS" if amb else ("FAIL-422" if err else "FAIL-WRONG"))
    results.append({"id": cid, "status": st, "text": text, "expected_when": when, "got": got, "error": err, "ref": ref})
    if not ok:
        print(f"{st:10} {cid}  {text[:80]}\n           expected {json.dumps(when)}\n           got      {json.dumps(got['when']) if got else err}")
json.dump(results, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "parser_results.json"), "w"), indent=1, ensure_ascii=False)
from collections import Counter; print(Counter(r["status"] for r in results))
