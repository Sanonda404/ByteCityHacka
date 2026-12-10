import json, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.fallback_parser import parse_rule
L = lambda f, o, v: {"fact": f, "op": o, "value": v}
CASES = [
 # (text, when, decision, reason, freeze, stop)
 ("If the latest SIM swap occurred no more than 60 minutes ago, hold it for the analysts as an account takeover, and keep checking the rest.", L("f.mins_since_sim_swap", "lte", 60), "HOLD", "ACCOUNT_TAKEOVER", False, False),
 ("If the account has made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 15 minutes before this one, decline it as mule activity and don't check any further rules.", L("f.out_count_15m", "gte", 1), "DECLINE", "MULE_ACTIVITY", False, True),
 ("If the customer failed to log in 3 or more times in the 15 minutes before this event, decline it as an account takeover and keep checking the rest.", L("unknown.failed_15", "gte", 3), "DECLINE", "ACCOUNT_TAKEOVER", False, False),
 ("If the amount is more than 25000 Taka, hold it for the analysts with no fraud reason, and keep checking the rest.", L("event.amount", "gt", 25000), "HOLD", "NONE", False, False),
 ("Approve it with no fraud reason when the rail is one of these: \"INTERNAL\", and keep checking the rest.", L("event.rail", "in", ["INTERNAL"]), "APPROVE", "NONE", False, False),
 ("If the rail is one of NPSB, BEFTN, decline it as mule activity and keep checking the rest.", L("event.rail", "in", ["NPSB", "BEFTN"]), "DECLINE", "MULE_ACTIVITY", False, False),
 ("If the customer's segment is something other than \"STUDENT\", approve it with no fraud reason and keep checking the rest.", L("event.customer.segment", "neq", "STUDENT"), "APPROVE", "NONE", False, False),
 ("If the merchant category is \"CRYPTO\", decline it as card testing, freeze the account, and don't check any further rules.", L("event.merchant.category", "eq", "CRYPTO"), "DECLINE", "CARD_TESTING", True, True),
 ("If the amount is a value that is one of an empty list of values, which is never true, decline it as mule activity and keep checking the rest.", L("event.amount", "in", []), "DECLINE", "MULE_ACTIVITY", False, False),
 ("If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and keep checking the rest.", {"all": []}, "APPROVE", "NONE", False, False),
 ("If the amount is the string \"7000\", hold it for the analysts as mule activity and keep checking the rest.", L("event.amount", "eq", "7000"), "HOLD", "MULE_ACTIVITY", False, False),
 ("If the customer's account was opened 30 days ago or less and the customer was last active 400 days ago or more, decline it as a dormant reactivation and keep checking the rest.", {"all": [L("event.customer.account_age_days", "lte", 30), L("event.customer.last_active_days", "gte", 400)]}, "DECLINE", "DORMANT_REACTIVATION", False, False),
 ("If the amount as a percentage of the customer's average monthly outgoing is 300 or more, hold it for the analysts as an account takeover and keep checking the rest.", L("txn.amount_pct_of_monthly_avg", "gte", 300), "HOLD", "ACCOUNT_TAKEOVER", False, False),
 ("If the event was made from the customer's home city is false, hold it for the analysts as an account takeover and keep checking the rest.", L("txn.geo_is_home", "eq", False), "HOLD", "ACCOUNT_TAKEOVER", False, False),
 ("If what the customer could still spend before this event is less than 1000 Taka, hold it for the analysts as mule activity and keep checking the rest.", L("account.balance", "lt", 1000), "HOLD", "MULE_ACTIVITY", False, False),
 ("If the customer first paid this payee 2 days ago or less, hold it for the analysts as a social engineering scam and keep checking the rest.", L("counterparty.first_seen_days", "lte", 2), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
 ("If the customer's latest device change was 30 minutes ago or less and the account's largest earlier transfer in the 60 minutes before this one is 20000 or more, decline it as an account takeover and keep checking the rest.", {"all": [L("f.mins_since_device_change", "lte", 30), L("f.tr_max_60m", "gte", 20000)]}, "DECLINE", "ACCOUNT_TAKEOVER", False, False),
 ("Hold it for the analysts as mule activity, and keep checking the rest, when the number of different MFS agents that paid out cash-outs from this account in the 90 minutes before this event, this one included, is 3 or more.", L("f.agents_90m", "gte", 3), "HOLD", "MULE_ACTIVITY", False, False),
 ("If the memo of the account's latest earlier transfer contains any of these, ignoring case: \"gift\", \"prize\", hold it for the analysts as a social engineering scam and keep checking the rest.", L("f.last_memo", "contains_any", ["gift", "prize"]), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
 ("If it is not the case that both the amount is less than 1000 Taka and the customer is a student, hold it for the analysts with no fraud reason and keep checking the rest.", {"not": {"all": [L("event.amount", "lt", 1000), L("event.customer.segment", "eq", "STUDENT")]}}, "HOLD", "NONE", False, False),
 ("If any one of these is true: the amount is 100000 Taka or more, the rail is \"RTGS\", or the customer is elderly, hold it for the analysts as a social engineering scam and keep checking the rest.", {"any": [L("event.amount", "gte", 100000), L("event.rail", "eq", "RTGS"), L("event.customer.segment", "eq", "ELDERLY")]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
 ("If the memo is missing or null, approve it with no fraud reason and keep checking the rest.", L("event.memo", "is_missing", None), "APPROVE", "NONE", False, False),
 ("If the customer's latest password reset was made by \"CALL_CENTER\", decline it as an account takeover, freeze the account, and don't check any further rules.", L("f.last_reset_method", "eq", "CALL_CENTER"), "DECLINE", "ACCOUNT_TAKEOVER", True, True),
 ("If the account sent more than 100000 Taka in outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 60 minutes before this one, hold it for the analysts as mule activity and keep checking the rest.", L("f.out_sum_60m", "gt", 100000), "HOLD", "MULE_ACTIVITY", False, False),
 ("If the card was used for 2 or more card payments in the 5 minutes before this one, decline it as card testing and keep checking the rest.", L("f.card_cnt_5m", "gte", 2), "DECLINE", "CARD_TESTING", False, False),
 ("If the event happened at an hour of 1 or more and the event happened at an hour of 4 or less, hold it for the analysts as an account takeover and keep checking the rest.", {"all": [L("txn.hour", "gte", 1), L("txn.hour", "lte", 4)]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
 ("If the merchant's country is none of these: \"BD\", \"IN\", and it's an online card payment, decline it as card testing and keep checking the rest.", {"all": [L("event.merchant.country", "not_in", ["BD", "IN"]), L("event.entry_mode", "eq", "ONLINE")]}, "DECLINE", "CARD_TESTING", False, False),
 ("If the payee was saved as a beneficiary 10 minutes ago or less, hold it for the analysts as a social engineering scam and keep checking the rest.", L("counterparty.mins_since_beneficiary_add", "lte", 10), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
]
bad = 0
for text, when, dec, rea, fr, st in CASES:
    try:
        got = parse_rule(text); g = (got["when"], got["decision"], got["reason"], got["freeze"], got["stop"])
    except Exception as e:
        g = repr(e)
    if g != (when, dec, rea, fr, st):
        bad += 1; print("DIFF:", text[:110], "\n  got", json.dumps(g, ensure_ascii=False)[:300], "\n  exp", json.dumps((when, dec, rea, fr, st))[:300])
print("bad", bad, "of", len(CASES))
