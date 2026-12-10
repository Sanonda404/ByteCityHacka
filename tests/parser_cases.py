import json, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.fallback_parser import parse_rule
CASES = [
 ("If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity, freeze the account, and don't check any further rules.",
  {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}),
 ("Hold it for the analysts as card testing when the same card was used for 3 or more card payments in the 10 minutes before this one, and keep checking the rest.",
  {"fact": "f.card_count_10m", "op": "gte", "value": 3}),
 ("If the memo contains any of these, ignoring case: \"invest\", \"bonus\", \"লটারি\", and the customer is elderly, hold it for the analysts as a social engineering scam, and keep checking the rest.",
  {"all": [{"fact": "event.memo", "op": "contains_any", "value": ["invest", "bonus", "লটারি"]}, {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}]}),
 ("If the customer was last active 365 days ago or more and it is not the case that the transfer is sent by RTGS, decline it as a dormant reactivation and keep checking the rest.",
  {"all": [{"fact": "event.customer.last_active_days", "op": "gte", "value": 365}, {"not": {"fact": "event.rail", "op": "eq", "value": "RTGS"}}]}),
 ("If the merchant's country is none of these: \"BD\", approve it with no fraud reason and keep checking the rest.",
  {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]}),
 ("When either the account's outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 30 minutes before this one add up to more than 80000 Taka or the customer's latest password reset was 20 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
  {"any": [{"fact": "f.out_sum_30m", "op": "gt", "value": 80000}, {"fact": "f.mins_since_reset", "op": "lte", "value": 20}]}),
 ("Approve it with no fraud reason and don't check any further rules when the amount is less than 500 Taka.",
  {"fact": "event.amount", "op": "lt", "value": 500}),
 ("If the customer's age band is aged 60 or more and the payee was added as a beneficiary 30 minutes ago or less, hold it for the analysts as a social engineering scam, and keep checking the rest.",
  {"all": [{"fact": "event.customer.age_band", "op": "eq", "value": "60+"}, {"fact": "counterparty.mins_since_beneficiary_add", "op": "lte", "value": 30}]}),
 ("If 3 or more different accounts have sent transfers to the same payee account in the 60 minutes before this event, counting this one too, decline it as mule activity, and keep checking the rest.",
  {"fact": "f.senders_to_cp_60m", "op": "gte", "value": 3}),
 ("If the risk score is more than 80, decline it as an account takeover, and keep checking the rest.",
  {"fact": "unknown.x", "op": "gt", "value": 80}),
 ("If the customer's last password reset was done by the method \"CALL_CENTER\" and the transfer goes to a payee they have never paid before, hold it for the analysts as an account takeover and keep checking the rest.",
  {"all": [{"fact": "f.last_reset_method", "op": "eq", "value": "CALL_CENTER"}, {"fact": "counterparty.is_new", "op": "eq", "value": True}]}),
 ("If whether the payee is new equals the number 1, decline it as mule activity and keep checking the rest.",
  {"fact": "counterparty.is_new", "op": "eq", "value": 1}),
 ("If the amount is at least 20000 Taka and the transaction happened at an hour of 2 or less, hold it for the analysts as an account takeover, and keep checking the rest.",
  {"all": [{"fact": "event.amount", "op": "gte", "value": 20000}, {"fact": "txn.hour", "op": "lte", "value": 2}]}),
 ("If the event was made somewhere other than the customer's home, that is whether the place is the customer's home is false, and the amount is more than 30000 Taka, hold it for the analysts as an account takeover and keep checking the rest.",
  {"all": [{"fact": "txn.geo_is_home", "op": "eq", "value": False}, {"fact": "event.amount", "op": "gt", "value": 30000}]}),
 ("If the memo is missing or null and it's an MFS cash-out, approve it with no fraud reason and keep checking the rest.",
  {"all": [{"fact": "event.memo", "op": "is_missing", "value": None}, {"fact": "event.type", "op": "eq", "value": "MFS_CASHOUT"}]}),
 ("If the card has had 2 or more earlier card payments of 100 Taka or less in the 10 minutes before this one, and this is an online card payment, decline it as card testing, freeze the account, and don't check any further rules.",
  {"all": [{"fact": "f.small_card_10m", "op": "gte", "value": 2}, {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"}]}),
]
bad = 0
for text, exp in CASES:
    try:
        got = parse_rule(text)["when"]
    except Exception as e:
        got = repr(e)
    if got != exp:
        bad += 1; print("DIFF\n ", text, "\n  got", json.dumps(got, ensure_ascii=False), "\n  exp", json.dumps(exp, ensure_ascii=False))
print("bad", bad, "of", len(CASES))
