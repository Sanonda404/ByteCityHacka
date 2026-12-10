"""Deterministic fallback translator for the desk's English rules.

Used only when the LLM compiler is unavailable or fails. It follows the
published conventions (Rule Language §1.7): explicit grouping words, fixed
comparison phrases, quoted open-text values, fixed outcome words.
"""
from __future__ import annotations

import re

REASONS = [
    ("account takeover", "ACCOUNT_TAKEOVER"),
    ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
    ("no fraud reason", "NONE"),
]

NUM = r"(-?\d+)"


class ParseError(Exception):
    pass


def _outcome(text: str):
    low = text.lower()
    m = re.search(r"\b(approve|hold|decline)\b(?: it)?", low)
    if not m:
        raise ParseError("no decision")
    decision = m.group(1).upper()
    reason = None
    for phrase, code in REASONS:
        if phrase in low:
            reason = code
            break
    if reason is None:
        raise ParseError("no reason")
    freeze = "freeze the account" in low
    stop = bool(re.search(r"(don.t|do not) check any further rules", low))
    return decision, reason, freeze, stop


# ---------------------------------------------------------------- leaves
def _window(s):
    m = re.search(r"(\d+) minutes? before", s)
    return int(m.group(1)) if m else None


INC_RE = re.compile(r"(also count|counting this|this one too|this one included|including this|this event included|includ\w* the current|current one)")


def _feature(s: str):
    """Map a noun phrase to a keyword. s is lower-case."""
    w = _window(s)
    if w is None and re.search(r"\b(online|point of sale|point-of-sale|pos)\b", s) and "merchant" not in s:
        return "event.entry_mode"
    outgoing = "outgoing" in s or ("transfer" in s and "cash-out" in s and "card" in s and "bill" in s)
    if "sim" in s and "swap" in s:
        return "f.mins_since_sim_swap"
    if w is None and "ago" not in s and "since" not in s and \
            ("whether the login" in s or "login worked" in s or "login succeeded" in s or "login was successful" in s):
        return "event.success"
    if "first-seen" in s or "first seen" in s:
        return "event.counterparty.first_seen"
    if "percent" in s or ("monthly" in s and "average" in s and "amount" in s):
        return "txn.amount_pct_of_monthly_avg"
    if "different" in s and "agent" in s:
        return "f.agents_90m" if w == 90 else "unknown.agents"
    if "password" in s and "reset" in s:
        if "method" in s or "how" in s or ('"' in s and "minute" not in s):
            return "f.last_reset_method"
        return "f.mins_since_reset"
    if "device change" in s or "changed device" in s or "moved the account" in s or "new device" in s:
        if "new device" in s and ("which" in s or "id" in s or "the device it" in s or "from" in s) and "minutes" not in s:
            return "f.new_device"
        return "f.mins_since_device_change"
    if "beneficiary" in s or "added this payee" in s or "saved" in s and "payee" in s:
        return "counterparty.mins_since_beneficiary_add"
    if "confirmed" in s and ("fraud" in s or "fraudster" in s):
        return "counterparty.confirmed_fraud"
    if ("never" in s or "new" in s) and "payee" in s and ("sum" in s or "total" in s) and w is not None:
        return "f.out_new_sum_90m" if w == 90 else "unknown.newsum"
    if "10000" in s and "device" in s and w is not None:
        return "f.dev_big_60m" if w == 60 else "unknown.devbig"
    if "never paid" in s or "new payee" in s or "payee is new" in s or "first time" in s and "payee" in s:
        return "counterparty.is_new"
    if "first paid" in s and "days" in s:
        return "counterparty.first_seen_days"
    if "log" in s and ("fail" in s or "unsuccessful" in s):
        if "device" in s and w == 30:
            return "f.dev_fail_30m"
        if w is None and ("since" in s or "ago" in s):
            return "f.mins_since_fail"
        if w == 25:
            return "f.failed_25m"
        if w in (20, 30, 45, 60):
            return f"f.failed_logins_{w}m"
        return f"unknown.failed_{w}"
    if "log" in s and ("ago" in s or "since" in s) and ("success" in s or "logged in" in s):
        return "f.mins_since_login"
    if "different devices" in s or "devices" in s and "log" in s:
        return "f.devices_60m" if w == 60 else "unknown.devices"
    if "different customers" in s or "different people" in s:
        return "f.dev_people_60m" if w == 60 else "unknown.people"
    if "different agents" in s:
        return "f.agents_90m" if w == 90 else "unknown.agents"
    if ("different" in s and ("account" in s or "sender" in s)) or "senders" in s or "payers" in s:
        inc = bool(INC_RE.search(s))
        if w == 15:
            return "f.senders_15m"
        if w == 30:
            return "f.cp_senders_30m"
        if w == 60:
            return "f.senders_to_cp_60m" if inc else "f.payers_60m"
        return "unknown.senders"
    if "card" in s and not outgoing and w is not None:
        if "largest" in s or "biggest" in s or "highest" in s:
            return {120: "f.card_max_120m", 30: "f.card_max_30m"}.get(w, "unknown.cardmax")
        if "100" in s and ("at most" in s or "or less" in s or "small" in s):
            return "f.small_card_10m" if w == 10 else "unknown.smallcard"
        return {30: "f.card_30m", 5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m"}.get(w, "unknown.card")
    if "cash-out" in s and not outgoing and w is not None:
        if "largest" in s or "biggest" in s:
            return "f.cash_max_45m" if w == 45 else "unknown.cashmax"
        if "customer" in s and w == 60:
            return "f.cash_count_60m"
        return {10: "f.cashouts_10m", 60: "f.cash_count_60m"}.get(w, "unknown.cash")
    if "bill" in s and not outgoing and w is not None:
        return "f.bills_20m" if w == 20 else "unknown.bills"
    if "memo" in s and ("previous" in s or "last" in s or "latest" in s or "earlier" in s):
        if "cash-out" in s:
            return "f.last_out_memo"
        return "f.last_memo"
    if "memo" in s:
        return "event.memo"
    if outgoing:
        if "since" in s or "ago" in s:
            return "f.mins_since_out"
        if "sum" in s or "total" in s or "taka" in s or "amount" in s:
            if INC_RE.search(s):
                return "f.out_sum_30m_inc" if w == 30 else "unknown.outsum"
            if w in (15, 30, 60, 90):
                return f"f.out_sum_{w}m"
            return "unknown.outsum"
        if w == 60:
            return "f.out_cnt_60m"
        if w in (10, 15, 20, 25, 30):
            return f"f.out_count_{w}m"
        return "unknown.outcount"
    if "largest" in s and "transfer" in s:
        return "f.tr_max_60m" if w == 60 else "unknown.trmax"
    if ("never" in s or "new" in s) and "payee" in s and ("sum" in s or "total" in s):
        return "f.out_new_sum_90m" if w == 90 else "unknown.newsum"
    if "transfers or logins" in s or ("logins" in s and ("sum" in s or "total" in s)):
        return "f.cust_amt_60m" if w == 60 else "unknown.custamt"
    if "10000" in s and "device" in s:
        return "f.dev_big_60m" if w == 60 else "unknown.devbig"
    if "balance" in s or "could still spend" in s:
        return "account.balance"
    if "hour" in s:
        return "txn.hour"
    if "percent" in s or "monthly" in s and "amount" in s:
        return "txn.amount_pct_of_monthly_avg"
    if "home" in s and '""' in s and "whether" not in s:
        return "event.customer.home_geo"   # "the customer's home city is \"Khulna\"" (a quoted place)
    if "home" in s:
        return "txn.geo_is_home"
    if "segment" in s:
        return "event.customer.segment"
    if "age band" in s or "aged" in s:
        return "event.customer.age_band"
    if "account" in s and "opened" in s or "account age" in s or "account is" in s and "days old" in s:
        return "event.customer.account_age_days"
    if "last active" in s or "inactive" in s or "dormant" in s:
        return "event.customer.last_active_days"
    if "average monthly" in s:
        return "event.customer.avg_monthly_out"
    if "rail" in s or re.search(r"\b(npsb|beftn|rtgs)\b", s) or "internal transfer" in s or "sent internally" in s:
        return "event.rail"
    if re.search(r"\b(student|salaried|business|elderly|expat|general)\b", s) and "customer" in s:
        return "event.customer.segment"
    if "merchant" in s and "country" in s:
        return "event.merchant.country"
    if "merchant" in s and "category" in s or "merchant sells" in s:
        return "event.merchant.category"
    if "biller" in s or "bill category" in s or "kind of bill" in s:
        return "event.biller_category"
    if "entry mode" in s or "online" in s or "point of sale" in s:
        return "event.entry_mode"
    if "source country" in s or "remittance came from" in s:
        return "event.source_country"
    if "agent" in s:
        return "event.agent_id"
    if "usual city" in s or "usual district" in s or "usual place" in s:
        return "event.customer.home_geo"
    if "card" in s and ("used" in s or " id" in s):
        return "event.card_id"
    if "device" in s and ("used" in s or " id" in s):
        return "event.device_id"
    if "payee" in s and "account" in s and "bank" not in s:
        return "event.counterparty.account_id"
    if "customer" in s and (" id" in s or "identifier" in s):
        return "event.customer.id"
    if "payee" in s and "bank" in s:
        return "event.counterparty.bank"
    if "payee" in s and "name" in s:
        return "event.counterparty.name"
    if "where" in s or "geo" in s or "city" in s or "district" in s or "place" in s:
        return "event.geo"
    if "amount" in s or "taka" in s:
        return "event.amount"
    return "unknown.x"


ENUM_WORDS = {
    "event.customer.segment": {"STUDENT": ["student"], "SALARIED": ["salaried"], "BUSINESS": ["business"],
                               "ELDERLY": ["elderly"], "EXPAT_FAMILY": ["expat"], "GENERAL": ["general"]},
    "event.rail": {"NPSB": ["npsb"], "BEFTN": ["beftn"], "RTGS": ["rtgs"], "INTERNAL": ["internal"]},
    "event.entry_mode": {"ONLINE": ["online"], "POS": ["pos", "point of sale", "point-of-sale"]},
}

ENUMS = {
    "event.rail": ["NPSB", "BEFTN", "RTGS", "INTERNAL"],
    "event.customer.segment": ["STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"],
    "event.entry_mode": ["ONLINE", "POS"],
}


def _value_list(s: str):
    quoted = re.findall(r"\"([^\"]*)\"", s)
    if quoted:
        return quoted
    nums = re.findall(r"-?\d+", s)
    return [int(n) for n in nums]


def _leaf(s: str):
    raw = s.strip().strip(",.;: ")
    s = raw.lower()
    neg = False
    # event kind
    kinds = [("mfs cash-out", "MFS_CASHOUT"), ("card payment", "CARD_TXN"), ("bill payment", "BILL_PAY"),
             ("transfer", "TRANSFER")]
    if re.match(r"^(it'?s|it is|this is|the event is) (an? )?(mfs cash-out|card payment|bill payment|transfer)\b", s) \
            and "payee" not in s and "never" not in s:
        for p, k in kinds:
            if p in s:
                return {"fact": "event.type", "op": "eq", "value": k}
    fact = _feature(re.sub(r'"[^"]*"', '""', s))
    if fact == "f.small_card_10m":
        s = re.sub(r"(of |at most |no more than )?\b100\b( taka)?( or less)?", " ", s)
    elif fact == "f.dev_big_60m":
        s = re.sub(r"(of |at least )?\b10000\b( taka)?( or more)?", " ", s)
    if "is missing or null" in s:
        return {"fact": fact, "op": "is_missing", "value": None}
    if re.search(r"\b(is|equals|is equal to) null$", s):
        # RL §1.7: "null is null". A literal eq null is never true (RL §1.4), which is the faithful translation.
        return {"fact": fact, "op": "eq", "value": None}
    if fact in ("counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home") and not re.search(r"\b(true|false)\b", s) \
            and "the number" not in s and "the string" not in s:
        val = not bool(re.search(r"\b(not|isn't|hasn't|never been confirmed)\b", s)) or fact == "counterparty.is_new"
        return {"fact": fact, "op": "eq", "value": val}
    m = re.search(r"contains any of these, ignoring case:?(.*)$", s)
    if m:
        return {"fact": fact, "op": "contains_any", "value": _value_list(raw[raw.lower().index("ignoring case") :])}
    lm = re.search(r"(?<!any )(?<![\w-])(none|one) of\b", s)
    if lm:
        op = "not_in" if lm.group(1) == "none" else "in"
        tail = raw[lm.start() + len(lm.group(1)) + 1:]
        if "empty list" in s:
            return {"fact": fact, "op": op, "value": []}
        vals = _value_list(tail)
        if fact in ENUM_WORDS and not vals:
            tl = tail.lower()
            hits = []
            for e, words in ENUM_WORDS[fact].items():
                pos = [tl.find(w) for w in words if re.search(r"\b" + w + r"\b", tl)]
                if pos:
                    hits.append((min(pos), e))
            vals = [e for _, e in sorted(hits)]
        return {"fact": fact, "op": op, "value": vals}
    s_nq = re.sub(r'"[^"]*"', '""', s)
    if re.search(r"\b(true|false)\b", s_nq) and "the string" not in s:
        v = "true" in re.findall(r"\b(true|false)\b", s_nq)[-1]
        op = "neq" if ("not equal" in s or "something other than" in s) else "eq"
        return {"fact": fact, "op": op, "value": v}
    q = re.findall(r"\"([^\"]*)\"", raw)
    op = None
    if "not equal" in s or "something other than" in s:
        op = "neq"
    nums = re.findall(NUM, s)
    win = _window(s)
    cands = [int(n) for n in nums if win is None or int(n) != win]
    if op is None:
        if re.search(r"or more|at least", s):
            op = "gte"
        elif re.search(r"or less|no more than|or fewer", s):
            op = "lte"
        elif re.search(r"more than|greater than", s):
            op = "gt"
        elif re.search(r"less than|fewer than", s):
            op = "lt"
        else:
            op = "eq"
    if "the string" in s and q:
        return {"fact": fact, "op": op, "value": q[0]}
    if "the number" in s:
        mm = re.search(r"the number (-?\d+)", s)
        if mm:
            return {"fact": fact, "op": op, "value": int(mm.group(1))}
    if q:
        return {"fact": fact, "op": op, "value": q[0]}
    if fact in ENUM_WORDS:
        for e, words in ENUM_WORDS[fact].items():
            if any(re.search(r"\b" + w + r"\b", s) for w in words):
                return {"fact": fact, "op": op, "value": e}
    if fact == "event.customer.age_band":
        for b in ["18-25", "26-35", "36-45", "46-59", "60+"]:
            if b in s:
                return {"fact": fact, "op": op, "value": b}
        if "60" in s:
            return {"fact": fact, "op": "eq", "value": "60+"}
    if cands:
        return {"fact": fact, "op": op, "value": cands[-1] if "more than" not in s else cands[-1]}
    raise ParseError(f"no value in leaf: {raw}")


# ---------------------------------------------------------------- grouping
def _split_top(s: str, seps):
    """Split on separators that are not inside parentheses or quotes."""
    parts, depth, inq, cur, i = [], 0, False, "", 0
    low = s.lower()
    while i < len(s):
        ch = s[i]
        if ch == '"':
            inq = not inq
        elif not inq and ch == "(":
            depth += 1
        elif not inq and ch == ")":
            depth -= 1
        if depth == 0 and not inq:
            hit = next((sep for sep in seps if low.startswith(sep, i)), None)
            if hit and hit.strip().endswith("or") and re.match(r"(less|more|fewer|null|greater)\b", low[i + len(hit):]):
                hit = None
            if hit and hit.strip() in ("or", "and") and re.search(r"\b(transfers?|logins?|cash-outs?)$", low[:i]) \
                    and re.match(r"(an? )?(transfers?|logins?|mfs cash-outs?|card payments?|bill payments?)\b", low[i + len(hit):]):
                hit = None
            if hit:
                parts.append(cur)
                cur = ""
                i += len(hit)
                continue
        cur += ch
        i += 1
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def _cond(s: str):
    s = s.strip().strip(",.;: ")
    low = s.lower()
    m = re.match(r"^it is not the case that (.*)$", low)
    if m:
        return {"not": _cond(s[len("it is not the case that "):])}
    if "all of an empty list" in low:
        return {"all": []}
    if "any of an empty list" in low or "any one of an empty list" in low:
        return {"any": []}
    for pre, key in (("both ", "all"), ("either ", "any")):
        if low.startswith(pre):
            body = s[len(pre):]
            sep = [" and "] if key == "all" else [" or "]
            parts = _split_top(body, [", " + sep[0].strip() + " ", sep[0]])
            if len(parts) >= 2:
                return {key: [_cond(p) for p in parts]}
    m = re.match(r"^(?:(?:if|when) )?(all|any one|any) of (?:these|the following)[^:]*:\s*(.*)$", low, re.S)
    if m:
        key = "all" if m.group(1) == "all" else "any"
        body = s[len(s) - len(m.group(2)):]
        parts = _split_top(body, [";", ", and ", ", or ", ", "])
        return {key: [_cond(p) for p in parts]}
    parts = _split_top(s, [", and on top of both of those ", ", and on top of that ", "; ", ", and ", " and "])
    if len(parts) > 1:
        return {"all": [_cond(p) for p in parts]}
    parts = _split_top(s, [", or ", " or "])
    if len(parts) > 1:
        return {"any": [_cond(p) for p in parts]}
    return _leaf(s)


def _condition_text(text: str) -> str:
    t = text.strip()
    low = t.lower()
    # outcome first: "<Decline it ...> when/if <cond>. ..."
    m = re.match(r"^(approve|hold|decline) it\b.*?\b(when|if)\b(.*)$", t, re.I | re.S)
    if m and low.split()[0] in ("approve", "hold", "decline"):
        cond = m.group(3)
    else:
        m = re.match(r"^(if|when)\s+(.*?)(?:,?\s*then\b|,\s*(?:approve|hold|decline) it\b)", t, re.I | re.S)
        if not m:
            raise ParseError("cannot locate condition")
        cond = m.group(2)
    # drop trailing sentences / clauses about stopping / outcome
    cond = re.split(r"\.\s+(?=[A-Z])", cond)[0]
    cond = re.split(r",?\s*(?:and\s+)?(?:keep checking the rest|don.t check any further|do not check any further|once that matches)", cond, flags=re.I)[0]
    cond = cond.rstrip(" .,")
    cond = re.sub(r"^(?:(?:all )?\w+ (?:things|conditions)[^:]*|the following[^:]*|these things[^:]*)\s*:\s*",
                  "all of these: ", cond.strip(), flags=re.I)
    return cond


def _scope_prefix(text: str):
    """B10: "For elderly customers aged 60 or more, if <cond>, ..." -> scope leaves + the rest."""
    m = re.match(r"^\s*for ([^,]+?),\s*(?=(?:if|when)\b)", text, re.I)
    if not m:
        return [], text
    def _sing(p):
        p = re.sub(r"\bcustomers\b", "customer", p)
        p = re.sub(r"\bstudents\b", "student", p)
        p = re.sub(r"\bfamilies\b", "family", p)
        return "the customer is " + p
    leaves = [_leaf(_sing(p)) for p in re.split(r"\s+(?=aged\b)", m.group(1).strip()) if p.strip()]
    if any(l["fact"].startswith("unknown.") for l in leaves):
        raise ParseError("unrecognised scope: " + m.group(1))
    return leaves, text[m.end():]


def parse_rule(text: str) -> dict:
    decision, reason, freeze, stop = _outcome(text)
    scope, text = _scope_prefix(text)
    cond = _cond(_condition_text(text))
    if scope:
        cond = {"all": scope + (cond["all"] if set(cond) == {"all"} else [cond])}
    return {"when": cond, "decision": decision, "reason": reason,
            "freeze": freeze and decision == "DECLINE", "stop": stop}
