"""Turn the desk's spoken English rules into exact compiled rules with an LLM.

Each rule text is compiled once (cached by text), in parallel, and validated
against the rule language before use.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re

from .features import BUILTINS, EVENT_FIELDS, FEATURES

log = logging.getLogger("compiler")

MODEL = os.environ.get("NW_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("NW_EFFORT", "low")
TIMEOUT = float(os.environ.get("NW_LLM_TIMEOUT", "25"))

_cache: dict[str, dict] = {}
_client = None

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

FEATURE_DOC = """
f.agents_90m: number of DIFFERENT agent_ids among MFS cash-outs of the same account in the 90 minutes before this event; the current event also counts.
f.bills_20m: number of earlier bill payments of the same account in the 20 minutes before; current not counted.
f.card_30m: number of earlier card payments of the same card in the 30 minutes before; current not counted.
f.card_cnt_5m: number of earlier card payments of the same card in the 5 minutes before.
f.card_count_10m: number of earlier card payments of the same card in the 10 minutes before.
f.card_max_120m: largest amount among card payments of the same card in the 120 minutes before; the current event also counts.
f.card_max_30m: largest amount among earlier card payments of the same card in the 30 minutes before; current not counted.
f.card_txn_15m: number of earlier card payments of the same card in the 15 minutes before.
f.cash_count_60m: number of earlier MFS cash-outs of the same CUSTOMER in the 60 minutes before.
f.cash_max_45m: largest amount among earlier MFS cash-outs of the same account in the 45 minutes before.
f.cashouts_10m: number of earlier MFS cash-outs of the same account in the 10 minutes before.
f.cp_senders_30m: number of different sending accounts among transfers to the same payee account in the 30 minutes before; the current event also counts.
f.cust_amt_60m: sum of amounts over earlier transfers or logins of the same customer in the 60 minutes before.
f.dev_big_60m: number of earlier transfers or MFS cash-outs from the same device with amount at least 10000 in the 60 minutes before.
f.dev_fail_30m: number of earlier failed logins on the same DEVICE in the 30 minutes before.
f.dev_people_60m: number of different customers among earlier logins or transfers on the same device in the 60 minutes before.
f.devices_60m: number of different devices among earlier logins of the same customer in the 60 minutes before.
f.failed_25m: number of earlier failed logins of the same customer in the 25 minutes before.
f.failed_logins_20m / f.failed_logins_30m / f.failed_logins_45m / f.failed_logins_60m: number of earlier failed logins of the same customer in the N minutes before (only N = 20, 30, 45, 60 exist).
f.last_memo: memo of the latest earlier transfer of the same account.
f.last_out_memo: memo of the latest earlier transfer or MFS cash-out of the same account.
f.last_reset_method: method of the customer's latest earlier password reset.
f.mins_since_device_change: minutes since the customer's latest device change.
f.mins_since_fail: minutes since the customer's latest failed login.
f.mins_since_login: minutes since the customer's latest successful login.
f.mins_since_out: minutes since the latest earlier outgoing payment (transfer, MFS cash-out, card payment or bill payment) of the same account.
f.mins_since_reset: minutes since the customer's latest password reset.
f.mins_since_sim_swap: minutes since the customer's latest SIM swap.
f.new_device: the new device id of the customer's latest device change.
f.out_cnt_60m: number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 60 minutes before.
f.out_count_10m / f.out_count_15m / f.out_count_20m / f.out_count_25m / f.out_count_30m: number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the N minutes before (only N = 10, 15, 20, 25, 30 exist).
f.out_new_sum_90m: sum of amounts over earlier transfers of the same account to payees never paid before (first_seen null) in the 90 minutes before.
f.out_sum_30m_inc: sum of amounts over outgoing payments of the same account in the 30 minutes before, the current event ALSO counts.
f.out_sum_15m / f.out_sum_30m / f.out_sum_60m / f.out_sum_90m: sum of amounts over earlier outgoing payments of the same account in the N minutes before, current not counted (only N = 15, 30, 60, 90 exist).
f.payers_60m: number of different sending accounts among earlier transfers to the same payee account in the 60 minutes before; current NOT counted.
f.senders_15m: number of different sending accounts among transfers to the same payee account in the 15 minutes before; current also counts.
f.senders_to_cp_60m: number of different sending accounts among transfers to the same payee account in the 60 minutes before; current ALSO counts.
f.small_card_10m: number of earlier card payments of the same card with amount at most 100 in the 10 minutes before.
f.tr_max_60m: largest amount among earlier transfers of the same account in the 60 minutes before.
"""

BUILTIN_DOC = """
account.balance: what the customer could still spend from the account just before this event (integer).
txn.hour: the hour a clock in Dhaka showed when the event happened, 0-23.
txn.geo_is_home: boolean, whether the event's geo is exactly the customer's home geo.
txn.amount_pct_of_monthly_avg: floor(amount*100/max(1, avg_monthly_out)) - the amount as a percentage of the customer's average monthly outgoing.
counterparty.is_new: boolean, a transfer to a payee this customer has never paid before (first_seen is null).
counterparty.first_seen_days: how many days ago the customer first paid this payee.
counterparty.confirmed_fraud: boolean, analysts have confirmed this payee as a fraudster.
counterparty.mins_since_beneficiary_add: full minutes since this customer last added this payee as a beneficiary.
"""

EVENT_DOC = """
event.type (LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD, TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, ANALYST_VERDICT)
event.amount, event.account_id, event.customer.id,
event.customer.segment (STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL),
event.customer.age_band ("18-25","26-35","36-45","46-59","60+"),
event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo,
event.geo, event.device_id, event.rail (NPSB, BEFTN, RTGS, INTERNAL), event.memo,
event.counterparty.account_id, event.counterparty.bank, event.counterparty.name, event.counterparty.first_seen,
event.agent_id, event.card_id, event.merchant.id, event.merchant.category, event.merchant.country,
event.entry_mode (ONLINE, POS), event.biller_category, event.source, event.source_country,
event.success (boolean), event.old_device_id, event.new_device_id, event.method,
event.beneficiary.account_id, event.beneficiary.bank, event.beneficiary.name, event.ref_seq, event.verdict (FRAUD, LEGIT)
"""

SYSTEM = f"""You translate one bank fraud rule, spoken in English by a risk officer, into an exact JSON rule.

Output ONLY a JSON object (no prose, no code fences):
{{"when": <condition>, "decision": "APPROVE"|"HOLD"|"DECLINE", "reason": "ACCOUNT_TAKEOVER"|"MULE_ACTIVITY"|"SOCIAL_ENGINEERING_SCAM"|"CARD_TESTING"|"DORMANT_REACTIVATION"|"NONE", "freeze": true|false, "stop": true|false}}

condition is one of:
  {{"fact": <keyword>, "op": <op>, "value": <value>}}
  {{"all": [condition, ...]}}   {{"any": [condition, ...]}}   {{"not": condition}}
ops: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing (value null for is_missing).

How the desk speaks (conventions, always followed):
- "X or more" / "at least X" -> gte. "X or less" / "no more than X" -> lte. "more than X" -> gt. "less than X" -> lt.
- "is not equal to" / "is something other than" -> neq. "it is not the case that ..." -> {{"not": ...}} over exactly the group it covers.
- "is missing or null" -> is_missing.
- "is one of" -> in (array, every element in order, also for one element). "is none of" -> not_in.
- "contains any of these, ignoring case: ..." -> contains_any with the strings exactly as quoted.
- An empty list or group is said explicitly, e.g. "one of an empty list of values, which is never true" -> in with []; "all of an empty list of conditions are met, which is always true" -> {{"all": []}}; "any of an empty list of conditions" -> {{"any": []}}.
- Quoted values are copied EXACTLY (case, spaces, Bangla). Numbers are in digits; copy exactly.
- Types: values are JSON typed. Booleans true/false, null is null. When the text names a different type, use it: "the number 1" -> 1 (number), "the string \\"7000\\"" -> "7000" (string). A typed mismatch is intentional: keep it.
- Published enums said in words map to the exact enum: "sent by RTGS" -> event.rail eq "RTGS"; "elderly customers" -> event.customer.segment eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+"; "an online card payment" -> event.entry_mode eq "ONLINE".
- Event kinds: "it's a transfer" -> event.type eq "TRANSFER"; "an MFS cash-out" -> "MFS_CASHOUT"; "card payment" -> "CARD_TXN"; "bill payment" -> "BILL_PAY". Only add an event.type condition when the text actually says the event is of a kind. "a transfer to a payee they have never paid before" -> counterparty.is_new eq true (do NOT add an event.type leaf for it: is_new is transfer-only already). Likewise "the payee has been confirmed as a fraudster" -> counterparty.confirmed_fraud eq true.
- Grouping is explicit: "both ... and ...", "either ... or ...", "all of these", "any one of these", "three things: ...". Build nesting exactly as said. Top-level "and" between parts -> all.
- Outcome words: approve / hold (for the analysts) / decline; reason "as an account takeover", "as mule activity", "as a social engineering scam", "as card testing", "as a dormant reactivation", "with no fraud reason" -> NONE.
  "and freeze the account" -> freeze true, otherwise false. "don't check any further rules" -> stop true; "keep checking the rest" -> stop false.
- Nothing extra: include every part of the condition said, and nothing else.

Keywords. Use ONLY these. Pick the single keyword whose definition matches exactly (entity key, window length, whether the current event counts, which event kinds).
If the text refers to something with no matching keyword (e.g. a "risk score", or a window that doesn't exist like failed logins in 15 minutes, or outgoing count over 45 minutes), use a fact name starting with "unknown." (e.g. "unknown.risk_score") so that it reads as missing. Do not substitute a nearby keyword.

Built-in facts:{BUILTIN_DOC}
Features (history over the night):{FEATURE_DOC}
Event fields (current event):{EVENT_DOC}
Any other field of the event by dotted path, prefixed "event.".

Example text: "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."
Output: {{"when": {{"all": [{{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}}, {{"fact": "counterparty.is_new", "op": "eq", "value": true}}, {{"any": [{{"fact": "event.amount", "op": "gte", "value": 50000}}, {{"fact": "f.out_count_10m", "op": "gte", "value": 1}}]}}]}}, "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true, "stop": true}}

Example text: "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."
Output: {{"when": {{"all": [{{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}}, {{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}}]}}, "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false, "stop": false}}
"""


class CompileError(Exception):
    pass


def _validate_cond(c, depth=0):
    if depth > 12 or not isinstance(c, dict):
        raise CompileError("bad condition")
    if "all" in c or "any" in c:
        k = "all" if "all" in c else "any"
        if not isinstance(c[k], list):
            raise CompileError("bad group")
        for x in c[k]:
            _validate_cond(x, depth + 1)
        return
    if "not" in c:
        _validate_cond(c["not"], depth + 1)
        return
    if "fact" in c:
        if not isinstance(c["fact"], str) or c.get("op") not in OPS:
            raise CompileError("bad leaf")
        if c["op"] in ("in", "not_in", "contains_any") and not isinstance(c.get("value"), list):
            raise CompileError("list op needs array")
        return
    raise CompileError("unknown condition form")


def _validate(rule: dict) -> dict:
    if not isinstance(rule, dict):
        raise CompileError("not an object")
    _validate_cond(rule.get("when"))
    if rule.get("decision") not in DECISIONS or rule.get("reason") not in REASONS:
        raise CompileError("bad outcome")
    return {
        "when": rule["when"],
        "decision": rule["decision"],
        "reason": rule["reason"],
        "freeze": bool(rule.get("freeze")) and rule["decision"] == "DECLINE",
        "stop": bool(rule.get("stop")),
    }


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise CompileError("no json")
    return json.loads(m.group(0))


def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.AsyncAnthropic(timeout=TIMEOUT, max_retries=2)
    return _client


async def _llm_compile(text: str) -> dict:
    client = _get_client()
    last_err = None
    for attempt in range(3):
        try:
            resp = await client.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
                output_config={"effort": EFFORT},
                messages=[{"role": "user", "content": f"Rule text:\n{text}"}],
            )
            if resp.stop_reason == "refusal":
                raise CompileError("refusal")
            out = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
            return _validate(_extract_json(out))
        except Exception as e:  # noqa: BLE001
            last_err = e
            log.warning("compile attempt %d failed: %r", attempt, e)
    raise CompileError(f"llm failed: {last_err!r}")


def _fallback(text: str) -> dict:
    from .fallback_parser import parse_rule
    return _validate(parse_rule(text))


SOFT_BUDGET = float(os.environ.get("NW_COMPILE_SOFT", "4.5"))   # then use the parser if it worked
HARD_BUDGET = float(os.environ.get("NW_COMPILE_HARD", "6.5"))   # then give up on the rule
_llm_tasks: dict[str, asyncio.Task] = {}


def _start_llm(text: str) -> asyncio.Task:
    t = _llm_tasks.get(text)
    if t is None:
        t = asyncio.ensure_future(_llm_compile(text))
        _llm_tasks[text] = t

        def _done(task, text=text):
            if not task.cancelled() and task.exception() is None:
                _cache[text] = task.result()
                log.info("LLM compiled: %s -> %s", text[:70], json.dumps(task.result(), ensure_ascii=False))
            else:
                _llm_tasks.pop(text, None)
        t.add_done_callback(_done)
    return t


async def compile_text(text: str, started: float) -> dict:
    if text in _cache:
        return _cache[text]
    parsed, perr = None, None
    try:
        parsed = _fallback(text)
    except Exception as e:  # noqa: BLE001
        perr = e
    if not os.environ.get("ANTHROPIC_API_KEY"):
        if parsed is None:
            raise CompileError(f"parser failed: {perr!r}")
        return parsed
    loop = asyncio.get_running_loop()
    task = _start_llm(text)
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=max(0.0, started + SOFT_BUDGET - loop.time()))
    except asyncio.TimeoutError:
        if parsed is not None:
            log.warning("LLM slow, using parser for: %s", text[:70])
            return parsed
    except Exception as e:  # noqa: BLE001
        if parsed is not None:
            log.error("LLM failed (%r), using parser for: %s", e, text[:70])
            return parsed
        raise
    return await asyncio.wait_for(asyncio.shield(task), timeout=max(0.0, started + HARD_BUDGET - loop.time()))


async def compile_ruleset(ruleset: dict) -> dict:
    """Return {rule_id: compiled} for every enabled rule.

    Raises CompileError if any enabled rule cannot be compiled: the caller
    answers 422 COMPILATION_FAILED and keeps the previous ruleset (§1.8).
    Disabled rules are never compiled.
    """
    started = asyncio.get_running_loop().time()
    rules = [r for r in ruleset.get("rules", []) if r.get("enabled") is True]
    results = await asyncio.gather(*(compile_text(r.get("text", ""), started) for r in rules),
                                   return_exceptions=True)
    out = {}
    for r, res in zip(rules, results):
        if isinstance(res, BaseException):
            log.error("rule %s failed to compile: %r", r.get("id"), res)
            raise CompileError(f"rule {r.get('id')} failed: {res!r}")
        out[r["id"]] = res
        log.info("rule %s -> %s", r.get("id"), json.dumps(res, ensure_ascii=False))
    return out
