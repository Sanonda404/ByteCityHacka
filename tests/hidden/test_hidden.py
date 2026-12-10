"""Independent hidden tests. Each expectation cites the official spec.
PS = Night_Watch_Problem_Statement.pdf, RL = Night_Watch_Rule_Language.pdf.
Run: python -I tests/hidden/test_hidden.py   (from repo root, no API key needed)
"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import *  # noqa

ACK = {"status": 200, "decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
def leaf(f, op, v=None): return {"fact": f, "op": op, "value": v}
def reads(fact):  # a rule that never matches but makes `fact` echoed in facts
    return jrule("R-READ", {"all": [leaf(fact, "is_missing"), leaf("event.amount", "lt", 0)]})

# ---------------------------------------------------------------- built-in facts
@test("F01", "facts", "amount_pct_of_monthly_avg with avg_monthly_out=0 uses max(1,..)", "RL §1.5 built-ins")
async def _(chk):
    n = Night([reads("txn.amount_pct_of_monthly_avg")]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 7, c=cust(avg_monthly_out=0))), {"facts": {"txn.amount_pct_of_monthly_avg": 700}})
    chk(await post(n.bill(T(22, 2), 10, c=cust(avg_monthly_out=3))), {"facts": {"txn.amount_pct_of_monthly_avg": 333}}, "b")

@test("F02", "facts", "txn.hour by Dhaka clock: 23:59:59 -> 23, 00:30 next day -> 0", "RL §1.5 txn.hour")
async def _(chk):
    n = Night([reads("txn.hour")]); await post(n.start)
    chk(await post(n.bill(T(23, 59, 59), 5)), {"facts": {"txn.hour": 23}})
    chk(await post(n.bill(T(0, 30, day=11), 5)), {"facts": {"txn.hour": 0}}, "b")

@test("F03", "facts", "txn.geo_is_home: exact/case-sensitive; missing on CARD_TXN (no geo)", "RL §1.5 txn.geo_is_home, §1.4")
async def _(chk):
    n = Night([reads("txn.geo_is_home")]); await post(n.start)
    chk(await post(n.cash(T(22, 1), 5, geo="dhaka")), {"facts": {"txn.geo_is_home": False}})
    chk(await post(n.cash(T(22, 2), 5, geo="Dhaka")), {"facts": {"txn.geo_is_home": True}}, "b")
    chk(await post(n.card(T(22, 3), 5)), {"facts": {"txn.geo_is_home": None}}, "c")

@test("F04", "facts", "counterparty.first_seen_days counted on Dhaka calendar across midnight", "RL §1.5 first_seen_days")
async def _(chk):
    n = Night([reads("counterparty.first_seen_days")]); await post(n.start)
    # 00:30 Dhaka on Dec 11 is still Dec 10 in UTC: a UTC calendar would give 0
    chk(await post(n.transfer(T(0, 30, day=11), 5, first_seen="2026-12-10")), {"facts": {"counterparty.first_seen_days": 1}})
    chk(await post(n.transfer(T(0, 31, day=11), 5, first_seen="2025-12-11")), {"facts": {"counterparty.first_seen_days": 365}}, "b")
    chk(await post(n.transfer(T(0, 32, day=11), 5, first_seen=None)), {"facts": {"counterparty.first_seen_days": None}}, "c")

@test("F05", "facts", "counterparty.is_new missing on non-transfer; neq on missing is false; not(neq) true", "RL §1.4 missing facts, §1.5")
async def _(chk):
    r1 = jrule("R-A", leaf("counterparty.is_new", "neq", True), "HOLD", "CARD_TESTING", priority=1)
    r2 = jrule("R-B", {"not": leaf("counterparty.is_new", "neq", True)}, "DECLINE", "CARD_TESTING", priority=2)
    n = Night([r1, r2]); await post(n.start)
    chk(await post(n.card(T(22, 1), 50)), {"decision": "DECLINE", "matched_rules": ["R-B"], "reason_codes": ["CARD_TESTING"],
                                          "facts": {"counterparty.is_new": None}})

@test("F06", "facts", "mins_since_beneficiary_add: floor, latest add, same customer only", "RL §1.5")
async def _(chk):
    n = Night([reads("counterparty.mins_since_beneficiary_add")]); await post(n.start)
    await post(n.benadd(T(22, 0, 30), "X-9"))
    await post(n.benadd(T(22, 2, 0), "X-9", c=cust("C-2")))     # other customer: must not count
    chk(await post(n.transfer(T(22, 10, 29), 5, cp="X-9")), {"facts": {"counterparty.mins_since_beneficiary_add": 9}})
    chk(await post(n.transfer(T(22, 11, 0), 5, cp="X-8")), {"facts": {"counterparty.mins_since_beneficiary_add": None}}, "b")

@test("F07", "facts", "account.balance is available balance before event, after holds", "RL §1.5, PS §10.1")
async def _(chk):
    r = jrule("R-H", leaf("event.amount", "gte", 40000), "HOLD", "MULE_ACTIVITY")
    n = Night([r, reads("account.balance")]); await post(n.start)
    chk(await post(n.transfer(T(22, 1), 40000)), {"decision": "HOLD", "balance_after": 60000, "facts": {"account.balance": 100000}})
    chk(await post(n.bill(T(22, 2), 100)), {"decision": "APPROVE", "balance_after": 59900, "facts": {"account.balance": 60000}}, "b")

@test("F08", "facts", "built-ins missing on SALARY? money-in skips rules; facts not required", "PS §10.2 step1")
async def _(chk):
    n = Night([jrule("R-ALL", {"all": []}, "DECLINE", "MULE_ACTIVITY", freeze=True)]); await post(n.start)
    chk(await post(n.salary(T(22, 1), 500)), {"status": 200, "decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [], "balance_after": 100500})

# ---------------------------------------------------------------- features
@test("X01", "features", "out_count_10m: window both ends inclusive; 10:01 outside", "RL §1.6 item 4, f.out_count_{N}m")
async def _(chk):
    n = Night([reads("f.out_count_10m")]); await post(n.start)
    await post(n.bill(T(22, 0), 5))
    chk(await post(n.bill(T(22, 10), 5)), {"facts": {"f.out_count_10m": 1}})
    n2 = Night([reads("f.out_count_10m")]); await post(n2.start)
    await post(n2.bill(T(22, 0), 5))
    chk(await post(n2.bill(T(22, 10, 1), 5)), {"facts": {"f.out_count_10m": 0}}, "b")

@test("X02", "features", "History includes events DECLINED (insufficient funds) and events on frozen account", "RL §1.6 item 1 'whatever decision it got'")
async def _(chk):
    n = Night([reads("f.out_count_10m")], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10}]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 500)), {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [], "balance_after": 10})
    chk(await post(n.bill(T(22, 2), 5)), {"decision": "APPROVE", "facts": {"f.out_count_10m": 1}}, "b")

@test("X03", "features", "agents_90m counts current event (distinct agents)", "RL f.agents_90m")
async def _(chk):
    n = Night([reads("f.agents_90m")]); await post(n.start)
    chk(await post(n.cash(T(22, 1), 5, agent="AG-1")), {"facts": {"f.agents_90m": 1}})
    chk(await post(n.cash(T(22, 2), 5, agent="AG-1")), {"facts": {"f.agents_90m": 1}}, "b")
    chk(await post(n.cash(T(22, 3), 5, agent="AG-2")), {"facts": {"f.agents_90m": 2}}, "c")

@test("X04", "features", "card_max_120m includes current; card_max_30m excludes current (missing on first)", "RL f.card_max_*")
async def _(chk):
    n = Night([reads("f.card_max_120m"), dict(reads("f.card_max_30m"), id="R-READ2")]); await post(n.start)
    chk(await post(n.card(T(22, 1), 500)), {"facts": {"f.card_max_120m": 500, "f.card_max_30m": None}})
    chk(await post(n.card(T(22, 2), 300)), {"facts": {"f.card_max_120m": 500, "f.card_max_30m": 500}}, "b")
    chk(await post(n.card(T(22, 3), 300, card="K-2")), {"facts": {"f.card_max_120m": 300, "f.card_max_30m": None}}, "c")

@test("X05", "features", "senders_15m includes current; payers_60m excludes current", "RL f.senders_15m, f.payers_60m")
async def _(chk):
    n = Night([reads("f.senders_15m"), dict(reads("f.payers_60m"), id="R-READ2")]); await post(n.start)
    chk(await post(n.transfer(T(22, 1), 5, cp="X-5")), {"facts": {"f.senders_15m": 1, "f.payers_60m": 0}})
    chk(await post(n.transfer(T(22, 2), 5, cp="X-5", c=cust("C-2"), acct="A-2")), {"facts": {"f.senders_15m": 2, "f.payers_60m": 1}}, "b")
    chk(await post(n.transfer(T(22, 3), 5, cp="X-5")), {"facts": {"f.senders_15m": 2, "f.payers_60m": 2}}, "c")

@test("X06", "features", "cust_amt_60m: transfers+logins of customer, logins have no amount (skipped)", "RL f.cust_amt_60m")
async def _(chk):
    n = Night([reads("f.cust_amt_60m")]); await post(n.start)
    await post(n.login(T(22, 0), True)); await post(n.transfer(T(22, 1), 700)); await post(n.bill(T(22, 2), 50))
    chk(await post(n.transfer(T(22, 3), 5)), {"facts": {"f.cust_amt_60m": 700}})

@test("X07", "features", "out_new_sum_90m only transfers with first_seen null", "RL f.out_new_sum_90m")
async def _(chk):
    n = Night([reads("f.out_new_sum_90m")]); await post(n.start)
    await post(n.transfer(T(22, 1), 100, first_seen=None)); await post(n.transfer(T(22, 2), 200, first_seen="2026-01-01"))
    chk(await post(n.transfer(T(22, 3), 5)), {"facts": {"f.out_new_sum_90m": 100}})

@test("X08", "features", "dev_big_60m: MFS cash-outs carry no device_id so never count; CARD_TXN current -> missing", "RL §1.6 item 3, f.dev_big_60m")
async def _(chk):
    n = Night([reads("f.dev_big_60m")]); await post(n.start)
    await post(n.cash(T(22, 1), 20000)); await post(n.transfer(T(22, 2), 10000, device="D-1")); await post(n.transfer(T(22, 3), 9999, device="D-1"))
    chk(await post(n.transfer(T(22, 4), 5, device="D-1")), {"facts": {"f.dev_big_60m": 1}})
    chk(await post(n.card(T(22, 5), 5)), {"facts": {"f.dev_big_60m": None}}, "b")

@test("X09", "features", "dev_people_60m distinct customers on same device from LOGIN+TRANSFER, current excluded", "RL f.dev_people_60m")
async def _(chk):
    n = Night([reads("f.dev_people_60m")]); await post(n.start)
    await post(n.login(T(22, 1), False, device="D-7", c=cust("C-2"))); await post(n.login(T(22, 2), True, device="D-7", c=cust("C-3")))
    await post(n.login(T(22, 3), True, device="D-7", c=cust("C-3")))
    chk(await post(n.transfer(T(22, 4), 5, device="D-7")), {"facts": {"f.dev_people_60m": 2}})

@test("X10", "features", "last_memo: latest earlier transfer has no memo -> missing even if older had one", "RL f.last_memo")
async def _(chk):
    n = Night([reads("f.last_memo"), dict(reads("f.last_out_memo"), id="R-READ2")]); await post(n.start)
    await post(n.transfer(T(22, 1), 5, memo="gift")); await post(n.transfer(T(22, 2), 5)); await post(n.cash(T(22, 3), 5, memo="nogod"))
    chk(await post(n.transfer(T(22, 4), 5)), {"facts": {"f.last_memo": None, "f.last_out_memo": "nogod"}})

@test("X11", "features", "mins_since_* floor; new_device; last_reset_method; mins_since_fail/login", "RL features")
async def _(chk):
    fs = ["f.mins_since_device_change", "f.new_device", "f.last_reset_method", "f.mins_since_reset",
          "f.mins_since_fail", "f.mins_since_login", "f.mins_since_sim_swap", "f.mins_since_out"]
    n = Night([dict(reads(f), id=f"R-{i}") for i, f in enumerate(fs)]); await post(n.start)
    await post(n.devchange(T(22, 0, 59), new="D-9")); await post(n.reset(T(22, 1, 0), method="CALL_CENTER"))
    await post(n.login(T(22, 2, 0), False)); await post(n.login(T(22, 3, 0), True)); await post(n.sim(T(22, 4, 30)))
    await post(n.bill(T(22, 5, 0), 5))
    chk(await post(n.bill(T(22, 10, 29), 5)), {"facts": {"f.mins_since_device_change": 9, "f.new_device": "D-9",
        "f.last_reset_method": "CALL_CENTER", "f.mins_since_reset": 9, "f.mins_since_fail": 8, "f.mins_since_login": 7,
        "f.mins_since_sim_swap": 5, "f.mins_since_out": 5}})

@test("X12", "features", "failed_logins_20m vs undefined window failed_logins_15m (missing); risk score (missing)", "RL f.failed_logins_{N}m, §1.6 item 5")
async def _(chk):
    r1 = jrule("R-1", leaf("f.failed_logins_15m", "gte", 0), "HOLD", "ACCOUNT_TAKEOVER", priority=1)
    r2 = jrule("R-2", leaf("f.failed_logins_15m", "is_missing"), "DECLINE", "ACCOUNT_TAKEOVER", priority=2)
    r3 = jrule("R-3", leaf("f.failed_logins_20m", "gte", 1), "HOLD", "ACCOUNT_TAKEOVER", priority=3)
    n = Night([r1, r2, r3]); await post(n.start)
    await post(n.login(T(22, 0), False)); await post(n.login(T(22, 1), True))
    chk(await post(n.bill(T(22, 20), 5)), {"decision": "DECLINE", "matched_rules": ["R-2", "R-3"],
                                          "facts": {"f.failed_logins_20m": 1}})

@test("X13", "features", "cash_count_60m keyed by customer.id; cashouts_10m by account", "RL f.cash_count_60m")
async def _(chk):
    n = Night([reads("f.cash_count_60m"), dict(reads("f.cashouts_10m"), id="R-2"), dict(reads("f.cash_max_45m"), id="R-3")]); await post(n.start)
    await post(n.cash(T(22, 0), 300)); await post(n.cash(T(22, 1), 100, c=cust("C-2"), acct="A-2"))
    chk(await post(n.cash(T(22, 11), 5)), {"facts": {"f.cash_count_60m": 1, "f.cashouts_10m": 0, "f.cash_max_45m": 300}})

@test("X14", "features", "small_card_10m amount at most 100 inclusive; bills_20m", "RL f.small_card_10m")
async def _(chk):
    n = Night([reads("f.small_card_10m"), dict(reads("f.bills_20m"), id="R-2")]); await post(n.start)
    await post(n.card(T(22, 0), 100)); await post(n.card(T(22, 1), 101)); await post(n.bill(T(22, 2), 1))
    chk(await post(n.card(T(22, 3), 5)), {"facts": {"f.small_card_10m": 1, "f.bills_20m": 1}})  # bills_20m is keyed by account, so the 22:02 bill counts
    chk(await post(n.bill(T(22, 4), 5)), {"facts": {"f.small_card_10m": None, "f.bills_20m": 1}}, "b")

@test("X15", "features", "Feature after RULES_UPDATE sees pre-update history; 400 events not in history", "RL §1.6 items 1-2, PS §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    await post(n.login(T(22, 0), False))
    bad = n.login(T(22, 1), "no"); bad_seq = bad["seq"]
    chk(await post(bad), {"status": 400, "error": "INVALID_FIELD"}, "a")
    n.seq = bad_seq - 1
    await post(n.login(T(22, 1), False))
    await post(n.update(T(22, 2), [jrule("R-F", leaf("f.failed_logins_30m", "gte", 2), "HOLD", "ACCOUNT_TAKEOVER")]))
    chk(await post(n.bill(T(22, 3), 5)), {"decision": "HOLD", "matched_rules": ["R-F"], "facts": {"f.failed_logins_30m": 2}})

@test("X16", "features", "Disabled rule's facts not echoed; event.* not echoed", "PS §8.2 facts")
async def _(chk):
    n = Night([reads("f.out_count_10m"), dict(reads("f.out_sum_30m"), id="R-OFF", enabled=False),
               jrule("R-E", leaf("event.amount", "gt", 999999))]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 5)), {"facts": {"f.out_count_10m": 0}, "facts_absent": ["f.out_sum_30m", "event.amount"]})

@test("X17", "features", "out_sum_30m_inc includes current; out_sum_30m excludes; tr_max_60m", "RL f.out_sum_*")
async def _(chk):
    n = Night([reads("f.out_sum_30m_inc"), dict(reads("f.out_sum_30m"), id="R-2"), dict(reads("f.tr_max_60m"), id="R-3")]); await post(n.start)
    await post(n.transfer(T(22, 0), 400)); await post(n.card(T(22, 1), 50))
    chk(await post(n.bill(T(22, 2), 7)), {"facts": {"f.out_sum_30m_inc": 457, "f.out_sum_30m": 450, "f.tr_max_60m": 400}})

# ---------------------------------------------------------------- rule engine
@test("E01", "engine", "Priority tie broken by id in codepoint order ('R-10' < 'R-9', 'Z' < 'a')", "RL §1.2 priority")
async def _(chk):
    a = jrule("R-9", {"all": []}, "HOLD", "MULE_ACTIVITY", priority=5)
    b = jrule("R-10", {"all": []}, "HOLD", "CARD_TESTING", priority=5)
    c = jrule("a", {"all": []}, "HOLD", "ACCOUNT_TAKEOVER", priority=5)
    d = jrule("Z", {"all": []}, "HOLD", "DORMANT_REACTIVATION", priority=5)
    e = jrule("R-0", {"all": []}, "HOLD", "SOCIAL_ENGINEERING_SCAM", priority=4)
    n = Night([a, b, c, d, e]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 5)), {"matched_rules": ["R-0", "R-10", "R-9", "Z", "a"],
        "reason_codes": ["SOCIAL_ENGINEERING_SCAM", "CARD_TESTING", "MULE_ACTIVITY", "DORMANT_REACTIVATION", "ACCOUNT_TAKEOVER"]})

@test("E02", "engine", "Matching stop rule ends evaluation; non-matching stop rule has no effect", "RL §1.2 stop")
async def _(chk):
    n = Night([jrule("A", leaf("event.amount", "gt", 100), "DECLINE", stop=True, priority=1),
               jrule("B", {"all": []}, "HOLD", "CARD_TESTING", stop=True, priority=2),
               jrule("C", {"all": []}, "DECLINE", "MULE_ACTIVITY", priority=3)]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 5)), {"decision": "HOLD", "matched_rules": ["B"], "reason_codes": ["CARD_TESTING"]})

@test("E03", "engine", "No match -> ruleset default (HOLD default reserves money, uses capacity)", "RL §1.2 default, PS §10.3")
async def _(chk):
    n = Night([jrule("A", leaf("event.amount", "gt", 10 ** 6))], default=("HOLD", "MULE_ACTIVITY"), cap=1); await post(n.start)
    chk(await post(n.bill(T(22, 1), 50)), {"decision": "HOLD", "reason_codes": ["MULE_ACTIVITY"], "matched_rules": [], "balance_after": 99950})
    chk(await post(n.bill(T(22, 2), 50)), {"decision": "APPROVE", "reason_codes": ["HOLD_CAPACITY_EXCEEDED"], "matched_rules": [], "balance_after": 99900}, "b")

@test("E04", "engine", "Default DECLINE (no rule matched) never freezes", "PS §10.2 step 6")
async def _(chk):
    n = Night([], default=("DECLINE", "NONE")); await post(n.start)
    chk(await post(n.bill(T(22, 1), 50)), {"decision": "DECLINE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [], "balance_after": 100000})
    chk(await post(n.bill(T(22, 2), 50)), {"decision": "DECLINE", "reason_codes": ["NONE"]}, "b")

@test("E05", "engine", "Strict types: bool vs number, string vs number, in with mixed types", "RL §1.4 types")
async def _(chk):
    n = Night([jrule("A", leaf("counterparty.is_new", "eq", 1), priority=1),
               jrule("B", leaf("event.amount", "eq", "7000"), priority=2),
               jrule("C", leaf("event.amount", "in", ["7000", True, 7000.5]), priority=3),
               jrule("D", leaf("counterparty.is_new", "gt", 0), priority=4),
               jrule("E", leaf("counterparty.is_new", "in", [1, 0]), priority=5),
               jrule("F", leaf("event.amount", "in", [7000]), "HOLD", "CARD_TESTING", priority=6)]); await post(n.start)
    chk(await post(n.transfer(T(22, 1), 7000)), {"matched_rules": ["F"], "reason_codes": ["CARD_TESTING"]})

@test("E06", "engine", "neq / not_in on missing fact are false; not wraps to true", "RL §1.4 box")
async def _(chk):
    n = Night([jrule("A", leaf("event.memo", "neq", "x"), priority=1),
               jrule("B", leaf("event.memo", "not_in", ["x"]), priority=2),
               jrule("C", {"not": leaf("event.memo", "not_in", ["x"])}, "DECLINE", "SOCIAL_ENGINEERING_SCAM", priority=3)]); await post(n.start)
    chk(await post(n.transfer(T(22, 1), 5, memo=None)), {"decision": "DECLINE", "matched_rules": ["C"]})

@test("E07", "engine", "contains_any: NFC + lowercase; empty-string element matches present string; empty list false", "RL §1.4")
async def _(chk):
    n = Night([jrule("A", leaf("event.memo", "contains_any", ["CAFÉ"]), "HOLD", "SOCIAL_ENGINEERING_SCAM", priority=1),
               jrule("B", leaf("event.memo", "contains_any", [""]), "HOLD", "MULE_ACTIVITY", priority=2),
               jrule("C", leaf("event.memo", "contains_any", []), "DECLINE", priority=3),
               jrule("D", leaf("event.amount", "contains_any", ["5"]), "DECLINE", priority=4)]); await post(n.start)
    chk(await post(n.transfer(T(22, 1), 5, memo="my café bill")), {"matched_rules": ["A", "B"], "reason_codes": ["SOCIAL_ENGINEERING_SCAM", "MULE_ACTIVITY"]})
    chk(await post(n.transfer(T(22, 2), 5, memo="")), {"matched_rules": ["B"]}, "b")

@test("E08", "engine", "Empty all true, empty any false, in [] false, not_in [] true", "RL §1.3, §1.4")
async def _(chk):
    n = Night([jrule("A", {"any": []}, "DECLINE", priority=1),
               jrule("B", leaf("event.amount", "in", []), "DECLINE", priority=2),
               jrule("C", {"all": [leaf("event.amount", "not_in", []), {"all": []}]}, "HOLD", "CARD_TESTING", priority=3)]); await post(n.start)
    chk(await post(n.card(T(22, 1), 5)), {"decision": "HOLD", "matched_rules": ["C"]})

@test("E09", "engine", "Integers beyond 32/53 bits compared exactly", "RL §1.4 'may exceed 32 bits'")
async def _(chk):
    big = 9007199254740993
    n = Night([jrule("A", leaf("event.amount", "lt", big), "HOLD", "CARD_TESTING")],
              accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": big + 10}]); await post(n.start)
    chk(await post(n.bill(T(22, 1), big - 1)), {"decision": "HOLD", "balance_after": 11})

@test("E10", "engine", "Freeze only when final DECLINE and a matched DECLINE rule has freeze", "PS §10.2 step 6")
async def _(chk):
    n = Night([jrule("A", leaf("event.amount", "gte", 1000), "DECLINE", "ACCOUNT_TAKEOVER", freeze=True)]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 999)), {"decision": "APPROVE", "actions": []})
    chk(await post(n.bill(T(22, 2), 1000)), {"decision": "DECLINE", "actions": [{"type": "FREEZE", "account_id": "A-1"}], "balance_after": 99001}, "b")
    chk(await post(n.bill(T(22, 3), 1)), {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [], "actions": [], "balance_after": 99001}, "c")
    chk(await post(n.salary(T(22, 4), 10)), {"decision": "APPROVE", "reason_codes": ["NONE"], "balance_after": 99011}, "d")

@test("E11", "engine", "Hold capacity per Dhaka clock hour; resets next hour; capacity 0", "PS §10.3")
async def _(chk):
    r = jrule("H", {"all": []}, "HOLD", "MULE_ACTIVITY")
    n = Night([r], cap=1); await post(n.start)
    chk(await post(n.bill(T(22, 59, 59), 10)), {"decision": "HOLD"})
    chk(await post(n.bill(T(23, 0, 0), 10)), {"decision": "HOLD"}, "b")
    chk(await post(n.bill(T(23, 30, 0), 10)), {"decision": "APPROVE", "reason_codes": ["HOLD_CAPACITY_EXCEEDED"], "matched_rules": ["H"], "balance_after": 99970}, "c")
    n0 = Night([r], cap=0); await post(n0.start)
    chk(await post(n0.bill(T(22, 1), 10)), {"decision": "APPROVE", "reason_codes": ["HOLD_CAPACITY_EXCEEDED"]}, "d")

@test("E12", "engine", "Capacity not restored when analyst resolves a hold", "PS §10.3")
async def _(chk):
    n = Night([jrule("H", {"all": []}, "HOLD", "MULE_ACTIVITY")], cap=1); await post(n.start)
    s = n.bill(T(22, 1), 10); await post(s)
    await post(n.verdict(T(22, 2), s["seq"], "LEGIT"))
    chk(await post(n.bill(T(22, 3), 10)), {"decision": "APPROVE", "reason_codes": ["HOLD_CAPACITY_EXCEEDED"]})

@test("E13", "engine", "Several matched rules: strictest decision wins; reason_codes only from rules with the winning decision; matched_rules lists all", "Organizer clarification 10 Dec 8:31 PM (items 1-2), PS §8.2")
async def _(chk):
    n = Night([jrule("A", {"all": []}, "HOLD", "MULE_ACTIVITY", priority=1),
               jrule("B", {"all": []}, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, priority=2),
               jrule("C", {"all": []}, "APPROVE", "NONE", priority=3),
               jrule("D", {"all": []}, "DECLINE", "CARD_TESTING", priority=4)]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 10)), {"decision": "DECLINE", "matched_rules": ["A", "B", "C", "D"], "reason_codes": ["ACCOUNT_TAKEOVER", "CARD_TESTING"],
                                          "actions": [{"type": "FREEZE", "account_id": "A-1"}], "balance_after": 100000})
    n2 = Night([jrule("A", {"all": []}, "APPROVE", "NONE", priority=1),
                jrule("B", {"all": []}, "HOLD", "SOCIAL_ENGINEERING_SCAM", priority=2),
                jrule("C", {"all": []}, "APPROVE", "MULE_ACTIVITY", priority=3)]); await post(n2.start)
    chk(await post(n2.bill(T(22, 1), 10)), {"decision": "HOLD", "matched_rules": ["A", "B", "C"], "reason_codes": ["SOCIAL_ENGINEERING_SCAM"], "balance_after": 99990}, "b")


@test("O09", "idempotency", "Duplicate with different received_at is a duplicate (same answer, no double debit); any other field change is PAYLOAD_MISMATCH", "Organizer clarification 10 Dec 8:31 PM (item 3), PS §6, §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    t = n.bill(T(22, 1), 10); first = await post(t)
    chk(first, {"status": 200, "balance_after": 99990}, "a")
    t2 = dict(t, received_at=T(22, 1, 30))
    chk(await post(t2), {"status": 200, "decision": "APPROVE", "balance_after": 99990}, "b")
    t3 = dict(t, ts=T(22, 0, 59))   # still <= received_at, so the event itself is valid
    chk(await post(t3), {"status": 409, "error": "PAYLOAD_MISMATCH"}, "c")
    t4 = json.loads(json.dumps(t)); t4["customer"]["home_geo"] = "Khulna"
    chk(await post(t4), {"status": 409, "error": "PAYLOAD_MISMATCH"}, "d")
    chk(await post(n.bill(T(22, 2), 5)), {"status": 200, "balance_after": 99985}, "e")

# ---------------------------------------------------------------- pipeline / ledger
@test("L01", "ledger", "Balance exactly equal to amount is allowed (only 'lower than' declines)", "PS §10.2 step 3")
async def _(chk):
    n = Night([], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 500}]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 501)), {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "balance_after": 500})
    chk(await post(n.bill(T(22, 2), 500)), {"decision": "APPROVE", "balance_after": 0}, "b")

@test("L02", "ledger", "HOLD then FRAUD releases; repeated verdict no effect; LEGIT on released no effect", "PS §10.4")
async def _(chk):
    n = Night([jrule("H", leaf("event.amount", "gte", 1000), "HOLD", "MULE_ACTIVITY")]); await post(n.start)
    h = n.transfer(T(22, 1), 1000); await post(h)
    await post(n.verdict(T(22, 2), h["seq"], "FRAUD")); await post(n.verdict(T(22, 3), h["seq"], "LEGIT"))
    chk(await post(n.bill(T(22, 4), 1)), {"balance_after": 99999})

@test("L03", "ledger", "HOLD INTERNAL then LEGIT captures and credits receiver", "PS §10.1, §10.4")
async def _(chk):
    n = Night([jrule("H", leaf("event.amount", "gte", 1000), "HOLD", "MULE_ACTIVITY")]); await post(n.start)
    h = n.transfer(T(22, 1), 5000, rail="INTERNAL", cp="A-2"); await post(h)
    chk(await post(n.bill(T(22, 2), 1, c=cust("C-2"), acct="A-2")), {"balance_after": 99999}, "a")  # not yet credited
    await post(n.verdict(T(22, 3), h["seq"], "LEGIT"))
    chk(await post(n.bill(T(22, 4), 1, c=cust("C-2"), acct="A-2")), {"balance_after": 104998}, "b")
    chk(await post(n.bill(T(22, 5), 1)), {"balance_after": 94999}, "c")

@test("L04", "ledger", "FRAUD verdict on APPROVED transfer still marks payee confirmed_fraud; verdict on non-money no effect", "PS §10.4")
async def _(chk):
    n = Night([jrule("CF", leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY")]); await post(n.start)
    t = n.transfer(T(22, 1), 100, cp="X-77"); chk(await post(t), {"decision": "APPROVE", "facts": {"counterparty.confirmed_fraud": False}}, "a")
    l = n.login(T(22, 2), True); await post(l)
    await post(n.verdict(T(22, 3), t["seq"], "FRAUD")); await post(n.verdict(T(22, 4), l["seq"], "FRAUD"))
    chk(await post(n.transfer(T(22, 5), 100, cp="X-77", c=cust("C-2"), acct="A-2")), {"decision": "DECLINE", "facts": {"counterparty.confirmed_fraud": True}, "balance_after": 100000}, "b")

@test("L05", "ledger", "FRAUD verdict on a transfer DECLINED for funds still marks payee", "PS §10.4 'whatever you decided'")
async def _(chk):
    n = Night([jrule("CF", leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY")],
              accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10}, {"account_id": "A-2", "customer_id": "C-2", "balance": 1000}]); await post(n.start)
    t = n.transfer(T(22, 1), 100, cp="X-66"); await post(t)
    await post(n.verdict(T(22, 2), t["seq"], "FRAUD"))
    chk(await post(n.transfer(T(22, 3), 100, cp="X-66", c=cust("C-2"), acct="A-2")), {"decision": "DECLINE", "reason_codes": ["MULE_ACTIVITY"]})

@test("L06", "ledger", "Verdict referencing a future seq has no effect", "PS §10.4")
async def _(chk):
    n = Night([jrule("H", leaf("event.amount", "gte", 1000), "HOLD", "MULE_ACTIVITY")]); await post(n.start)
    v = n.verdict(T(22, 1), n.seq + 2, "LEGIT"); await post(v)
    chk(await post(n.transfer(T(22, 2), 1000)), {"decision": "HOLD", "balance_after": 99000})
    chk(await post(n.bill(T(22, 3), 1)), {"balance_after": 98999}, "b")

@test("L07", "ledger", "Approved INTERNAL credits receiver immediately; money-in to frozen account credited", "PS §10.1")
async def _(chk):
    n = Night([jrule("F", leaf("event.amount", "eq", 3), "DECLINE", "MULE_ACTIVITY", freeze=True)]); await post(n.start)
    await post(n.bill(T(22, 0), 3, c=cust("C-2"), acct="A-2"))  # freezes A-2
    chk(await post(n.transfer(T(22, 1), 500, rail="INTERNAL", cp="A-2")), {"decision": "APPROVE", "balance_after": 99500})
    chk(await post(n.remit(T(22, 2), 1, c=cust("C-2"), acct="A-2")), {"decision": "APPROVE", "balance_after": 100501}, "b")

# ---------------------------------------------------------------- validation
@test("V01", "validation", "Body is a JSON array / string -> MALFORMED_JSON", "PS §8.4")
async def _(chk):
    chk(await post(None, raw=b"[1,2]"), {"status": 400, "error": "MALFORMED_JSON"})
    chk(await post(None, raw=b'"x"'), {"status": 400, "error": "MALFORMED_JSON"}, "b")
    chk(await post(None, raw=b""), {"status": 400, "error": "MALFORMED_JSON"}, "c")

@test("V02", "validation", "Amount 0, float, boolean, string -> INVALID_FIELD", "PS §8.4, §7.4")
async def _(chk):
    n = Night([]); await post(n.start)
    for i, v in enumerate([0, 10.5, True, "100", -1, 10.0]):
        e = n.bill(T(22, 1), 5); e["amount"] = v; n.seq -= 1
        chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, f"_{v!r}", inputs=e)

@test("V03", "validation", "seq as boolean/string/0 -> INVALID_FIELD", "PS §8.4, §7.2", ambiguous=False)
async def _(chk):
    n = Night([]); await post(n.start)
    for v in [True, "2", 2.5]:
        e = n.bill(T(22, 1), 5); e["seq"] = v; n.seq -= 1
        chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, f"_{v!r}", inputs=e)

@test("V04", "validation", "counterparty.first_seen key absent -> MISSING_FIELD; null OK", "PS §7.6 'key itself is required'")
async def _(chk):
    n = Night([]); await post(n.start)
    e = n.transfer(T(22, 1), 5); del e["counterparty"]["first_seen"]; n.seq -= 1
    chk(await post(e), {"status": 400, "error": "MISSING_FIELD"}, inputs=e)
    chk(await post(n.transfer(T(22, 1), 5)), {"status": 200, "decision": "APPROVE"}, "b")

@test("V05", "validation", "Unknown enum values: rail, entry_mode, verdict, segment, age_band -> INVALID_FIELD", "PS §7.4, §7.5, §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    cases = [("rail", n.transfer(T(22, 1), 5, rail="SWIFT")), ("entry", n.card(T(22, 1), 5, mode="CONTACTLESS")),
             ("verdict", n.verdict(T(22, 1), 1, "MAYBE")), ("segment", n.bill(T(22, 1), 5, c=cust(segment="VIP"))),
             ("age", n.bill(T(22, 1), 5, c=cust(age_band="60-plus"))), ("rail_lower", n.transfer(T(22, 1), 5, rail="npsb"))]
    for name, e in cases:
        e["seq"] = 2
        chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, "_" + name, inputs=e)

@test("V06", "validation", "Malformed timestamps -> INVALID_FIELD", "PS §7.2, §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    for bad in ["2026-12-10 22:01:00", "2026-12-10T22:01:00", "2026-13-10T22:01:00+06:00", "yesterday", 1733846460]:
        e = n.bill(T(22, 1), 5); e["ts"] = bad; e["seq"] = 2; n.seq = 1
        chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, f"_{bad}", inputs=e)

@test("V07", "validation", "Missing nested customer field / null required field -> MISSING_FIELD; memo absent OK", "PS §7.3, §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    e = n.bill(T(22, 1), 5); del e["customer"]["home_geo"]; n.seq = 1
    chk(await post(e), {"status": 400, "error": "MISSING_FIELD"}, "a", inputs=e)
    e = n.login(T(22, 1), None); n.seq = 1
    chk(await post(e), {"status": 400, "error": "MISSING_FIELD"}, "b", inputs=e)
    e = n.bill(T(22, 1), 5); e["received_at"] = None; n.seq = 1
    chk(await post(e), {"status": 400, "error": "MISSING_FIELD"}, "c", inputs=e)
    chk(await post(n.cash(T(22, 1), 5)), {"status": 200, "decision": "APPROVE"}, "d")

@test("V08", "validation", "UNKNOWN_ACCOUNT for account_id not in config; UNKNOWN_SESSION; UNKNOWN_TYPE", "PS §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    chk(await post(n.bill(T(22, 1), 5, acct="A-404")), {"status": 400, "error": "UNKNOWN_ACCOUNT"}, "a"); n.seq = 1
    chk(await post(n.transfer(T(22, 1), 5, rail="INTERNAL", cp="X-1")), {"status": 400, "error": "UNKNOWN_ACCOUNT"}, "b"); n.seq = 1
    e = n.bill(T(22, 1), 5); e["session_id"] = "NOPE-SESSION"; n.seq = 1
    chk(await post(e), {"status": 400, "error": "UNKNOWN_SESSION"}, "c")
    e = n.bill(T(22, 1), 5); e["type"] = "transfer"; n.seq = 1
    chk(await post(e), {"status": 400, "error": "UNKNOWN_TYPE"}, "d")
    chk(await post(n.bill(T(22, 1), 5)), {"status": 200, "decision": "APPROVE", "balance_after": 99995}, "e")

@test("V09", "validation", "Invalid event doesn't take seq turn; resend of invalid still 400; then valid seq OK", "PS §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    e = n.bill(T(22, 1), 0); n.seq = 1
    chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, "a")
    chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, "b")
    chk(await post(n.bill(T(22, 1), 5)), {"status": 200, "balance_after": 99995}, "c")

@test("V10", "validation", "Unknown extra fields ignored, success as string invalid, ref_seq string invalid", "PS §7.2, §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    e = n.bill(T(22, 1), 5); e["foo"] = {"bar": 1}; e["customer"]["extra"] = 1
    chk(await post(e), {"status": 200, "decision": "APPROVE"}, "a")
    e = n.login(T(22, 2), "true"); n.seq -= 1
    chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, "b")
    e = n.verdict(T(22, 2), "2", "FRAUD"); n.seq -= 1
    chk(await post(e), {"status": 400, "error": "INVALID_FIELD"}, "c")

# ---------------------------------------------------------------- ordering / idempotency / isolation
@test("O01", "idempotency", "Duplicate after RULES_UPDATE returns first answer", "PS §6")
async def _(chk):
    n = Night([jrule("H", {"all": []}, "HOLD", "MULE_ACTIVITY")]); await post(n.start)
    t = n.bill(T(22, 1), 10); first = await post(t)
    await post(n.update(T(22, 2), []))
    chk(await post(t), {"status": 200, **{k: first[1].get(k) for k in ("decision", "reason_codes", "matched_rules", "balance_after")}})
    chk(await post(n.start), ACK, "b")

@test("O02", "idempotency", "Same seq different payload -> 409 PAYLOAD_MISMATCH (also for SESSION_START)", "PS §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    t = n.bill(T(22, 1), 10); await post(t)
    t2 = dict(t, amount=11); chk(await post(t2), {"status": 409, "error": "PAYLOAD_MISMATCH"})
    s2 = json.loads(json.dumps(n.start)); s2["config"]["hold_capacity_per_hour"] = 99
    chk(await post(s2), {"status": 409, "error": "PAYLOAD_MISMATCH"}, "b")

@test("O03", "ordering", "Out-of-order wave 4,3,2 processed in seq order (ledger + features)", "PS §6, RL §1.6")
async def _(chk):
    n = Night([reads("f.out_count_10m")], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 100}]); await post(n.start)
    e2, e3, e4 = n.bill(T(22, 1), 60), n.bill(T(22, 2), 60), n.bill(T(22, 3), 30)
    async def later(e, d): await asyncio.sleep(d); return await post(e)
    r4, r3, r2 = await asyncio.gather(later(e4, 0), later(e3, 0.05), later(e2, 0.1))
    chk(r2, {"decision": "APPROVE", "balance_after": 40, "facts": {"f.out_count_10m": 0}}, "a")
    chk(r3, {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "balance_after": 40}, "b")
    chk(r4, {"decision": "APPROVE", "balance_after": 10, "facts": {"f.out_count_10m": 2}}, "c")

@test("O04", "ordering", "Gap give-up then late copy -> STALE_SEQ; night continues", "PS §6.2, §8.4")
async def _(chk):
    n = Night([]); await post(n.start)
    lost = n.bill(T(22, 1), 10); nxt = n.bill(T(22, 2), 10)
    chk(await post(nxt), {"status": 200, "balance_after": 99990}, "a")
    chk(await post(lost), {"status": 409, "error": "STALE_SEQ"}, "b")

@test("O05", "ordering", "Duplicate of buffered (waiting) event gets same answer", "PS §6")
async def _(chk):
    n = Night([]); await post(n.start)
    e2, e3 = n.bill(T(22, 1), 10), n.bill(T(22, 2), 20)
    async def later(e, d): await asyncio.sleep(d); return await post(e)
    a, b, c = await asyncio.gather(later(e3, 0), later(e3, 0.02), later(e2, 0.08))
    chk(a, {"status": 200, "balance_after": 99970}, "a"); chk(b, {"status": 200, "balance_after": 99970}, "b"); chk(c, {"status": 200, "balance_after": 99990}, "c")

@test("O06", "isolation", "Two sessions with same account/customer/payee ids don't leak state", "PS §2, §7.2")
async def _(chk):
    r = jrule("CF", leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", freeze=True)
    a = Night([r, reads("f.out_count_10m")]); b = Night([r, reads("f.out_count_10m")])
    await post(a.start); await post(b.start)
    t = a.transfer(T(22, 1), 100, cp="X-1"); await post(t); await post(a.verdict(T(22, 2), t["seq"], "FRAUD"))
    chk(await post(a.transfer(T(22, 3), 100, cp="X-1")), {"decision": "DECLINE", "actions": [{"type": "FREEZE", "account_id": "A-1"}]}, "a")
    chk(await post(b.transfer(T(22, 3), 100, cp="X-1")), {"decision": "APPROVE", "balance_after": 99900, "facts": {"f.out_count_10m": 0, "counterparty.confirmed_fraud": False}}, "b")

@test("O07", "concurrency", "Rush: 30 concurrent same-account debits never overdraw, exact approvals", "PS §3, §10.1")
async def _(chk):
    n = Night([], accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}]); await post(n.start)
    evs = [n.bill(T(22, 1, i), 100) for i in range(30)]
    rs = await asyncio.gather(*(post(e) for e in reversed(evs)))
    ap = sum(1 for s, b in rs if isinstance(b, dict) and b.get("decision") == "APPROVE")
    chk((200, {"approved": ap, "min_bal": min(b.get("balance_after", -1) for s, b in rs)}), {"approved": 10, "min_bal": 0})

@test("O08", "compile", "Duplicate of a 422 RULES_UPDATE gets same 422; previous ruleset stays", "RL §1.8")
async def _(chk):
    n = Night([jrule("H", {"all": []}, "HOLD", "MULE_ACTIVITY")]); await post(n.start)
    u = n.update(T(22, 1), [erule("BAD", "zzzz qqqq wibble")])
    s1 = await post(u)
    if s1[0] == 422:
        chk(await post(u), {"status": 422, "error": "COMPILATION_FAILED"}, "a")
    chk(await post(n.bill(T(22, 2), 10)), {"status": 200, "decision": "HOLD"}, "b")

# ---------------------------------------------------------------- English parser (real compiler)
def E(rid, text, pr=10): return erule(rid, text, pr)
PARSER = [
 # id, text, event builder (Night->event), expected subset
 ("P01", "If the amount is more than 20000 Taka, hold it for the analysts as mule activity, and keep checking the rest.",
  lambda n: n.bill(T(22, 1), 20000), {"decision": "APPROVE", "matched_rules": []}),
 ("P02", "Hold it for the analysts as mule activity and keep checking the rest when the amount is 20000 Taka or more.",
  lambda n: n.bill(T(22, 1), 20000), {"decision": "HOLD", "matched_rules": ["R"]}),
 ("P03", "If the transfer is sent by RTGS and the amount is less than 500, decline it as a social engineering scam and don't check any further rules.",
  lambda n: n.transfer(T(22, 1), 499, rail="RTGS"), {"decision": "DECLINE", "reason_codes": ["SOCIAL_ENGINEERING_SCAM"]}),
 ("P04", "For elderly customers aged 60 or more, if the memo contains any of these, ignoring case: \"gift card\", \"OTP\", then hold it for the analysts as a social engineering scam, and keep checking the rest.",
  lambda n: n.transfer(T(22, 1), 10, c=cust(segment="ELDERLY", age_band="60+"), memo="Send otp now"), {"decision": "HOLD", "reason_codes": ["SOCIAL_ENGINEERING_SCAM"]}),
 ("P05", "If the number of earlier card payments with the same card in the 5 minutes before this one is 3 or more, decline it as card testing, freeze the account, and don't check any further rules.",
  None, None),  # special-cased below
 ("P06", "If the customer's risk score is more than 80, decline it as an account takeover and don't check any further rules.",
  lambda n: n.bill(T(22, 1), 10), {"status": 200, "decision": "APPROVE", "matched_rules": []}),
 ("P07", "If it is not the case that the merchant's country is one of these: \"BD\", hold it for the analysts as card testing, and keep checking the rest.",
  lambda n: n.transfer(T(22, 1), 10), {"decision": "HOLD", "matched_rules": ["R"]}),
 ("P08", "If the memo is missing or null and the amount is at least 100, decline it with no fraud reason and keep checking the rest.",
  lambda n: n.cash(T(22, 1), 100), {"decision": "DECLINE", "reason_codes": ["NONE"], "matched_rules": ["R"]}),
 ("P09", "If whether the payee is new equals the number 1, decline it as mule activity and don't check any further rules.",
  lambda n: n.transfer(T(22, 1), 10), {"decision": "APPROVE", "matched_rules": []}),
 ("P10", "If the customer has failed to log in 2 or more times in the 15 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest.",
  None, None),
 ("P11", "Decline it as a dormant reactivation and freeze the account, and don't check any further rules, if the customer was last active 365 or more days before tonight and the amount is no more than 5000.",
  lambda n: n.cash(T(22, 1), 5000, c=cust(last_active_days=365)), {"decision": "DECLINE", "reason_codes": ["DORMANT_REACTIVATION"], "actions": [{"type": "FREEZE", "account_id": "A-1"}]}),
 ("P12", "If the customer's segment is one of an empty list of values, which is never true, decline it as mule activity and don't check any further rules.",
  lambda n: n.bill(T(22, 1), 10), {"decision": "APPROVE", "matched_rules": []}),
 ("P13", "If either the amount is more than 90000 or the merchant's category is \"JEWELRY\", hold it for the analysts as card testing, and keep checking the rest.",
  lambda n: n.card(T(22, 1), 10, cat="JEWELRY"), {"decision": "HOLD"}),
 ("P14", "If the payee's bank is \"Eastern Bank\" and the amount is more than -5, approve it with no fraud reason and don't check any further rules.",
  lambda n: n.transfer(T(22, 1), 10), {"decision": "APPROVE", "matched_rules": []}),
]

def _register_parser():
    for pid, text, mk, exp in PARSER:
        if mk is None: continue
        def make(text=text, mk=mk, exp=exp):
            async def fn(chk):
                n = Night([E("R", text)]); s = await post(n.start)
                chk(s, ACK, "_compile", inputs=text)
                if s[0] == 200 or s[0] == 422:
                    chk(await post(mk(n)), exp, inputs=text)
            return fn
        test(pid, "parser", text[:90], "RL §1.7 / §2")(make())
_register_parser()

@test("P05", "parser", PARSER[4][1][:90], "RL §1.7, f.card_cnt_5m")
async def _(chk):
    n = Night([E("R", PARSER[4][1])]); chk(await post(n.start), ACK, "_compile")
    for i in range(3): await post(n.card(T(22, 0, i), 1))
    chk(await post(n.card(T(22, 5, 0), 1)), {"decision": "DECLINE", "reason_codes": ["CARD_TESTING"], "facts": {"f.card_cnt_5m": 3}, "actions": [{"type": "FREEZE", "account_id": "A-1"}]})

@test("P10", "parser", PARSER[9][1][:90], "RL f.failed_logins_{N}m: 15 is not a defined window -> missing")
async def _(chk):
    n = Night([E("R", PARSER[9][1])]); chk(await post(n.start), ACK, "_compile")
    await post(n.login(T(22, 0), False)); await post(n.login(T(22, 1), False))
    chk(await post(n.bill(T(22, 2), 1)), {"status": 200, "decision": "APPROVE", "matched_rules": []})

@test("P15", "parser", "Night 0 rule texts (R-1, R-2) compile and Night 0 replays exactly", "PS §14")
async def _(chk):
    d = json.load(open(os.path.join(ROOT, "problem_set", "Night_Watch_Night_0.json")))
    sid = "HID-N0"
    for i, dl in enumerate(d["deliveries"]):
        e = dict(dl["event"]); e["session_id"] = sid
        got = await post(e)
        exp = {"status": dl["status"]}; exp.update({k: v for k, v in dl["body"].items() if k != "explanation"})
        chk(got, exp, f"_seq{e['seq']}")

if __name__ == "__main__":
    os.environ.pop("ANTHROPIC_API_KEY", None)
    sel = set(sys.argv[1:]) or None
    t0 = time.time()
    asyncio.run(main(sel))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.json")
    json.dump(RESULTS, open(out, "w"), indent=1, ensure_ascii=False, default=str)
    from collections import Counter
    for r in RESULTS:
        if r["status"] != "PASS":
            print(f"{r['status']:9} {r['id']:14} [{r['cat']}] {r['scenario'][:70]}")
            for p in r["problems"][:4]: print("           ", str(p)[:300])
    print(Counter(r["status"] for r in RESULTS), f"{time.time()-t0:.1f}s")
