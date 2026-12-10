"""Facts and features from the Night Watch keyword table.

Every value is computed from the night's history (valid, non-duplicate,
processed events, in seq order) plus the current event.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

DHAKA = timezone(timedelta(hours=6))
MISSING = object()

OUT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
IN_TYPES = ("SALARY_CREDIT", "REMITTANCE_IN")
MONEY_TYPES = OUT_TYPES + IN_TYPES


def get_path(ev: dict, path: str):
    cur: Any = ev
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    if cur is None:
        return MISSING
    return cur


# key name -> event path
KEYS = {
    "account": "account_id",
    "customer": "customer.id",
    "card": "card_id",
    "device": "device_id",
    "payee": "counterparty.account_id",
}


def _typed(v):
    """Identity for 'values of different types differ'."""
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, (int, float)):
        return ("n", v)
    if isinstance(v, str):
        return ("s", v)
    return ("o", repr(v))


class Spec:
    def __init__(self, kind, types, key, window=None, include_current=False,
                 filt: Optional[Callable[[dict], bool]] = None, field=None):
        self.kind = kind            # count | sum | max | distinct | last | mins_since
        self.types = types
        self.key = key
        self.window = window        # minutes or None
        self.include_current = include_current
        self.filt = filt
        self.field = field          # for sum/max/distinct/last


def _success_false(e):
    return e.get("success") is False


def _success_true(e):
    return e.get("success") is True


def _amt_ge_10000(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a >= 10000


def _amt_le_100(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a <= 100


def _first_seen_missing(e):
    cp = e.get("counterparty")
    return not isinstance(cp, dict) or cp.get("first_seen") is None


FEATURES: dict[str, Spec] = {
    "f.agents_90m": Spec("distinct", ("MFS_CASHOUT",), "account", 90, True, field="agent_id"),
    "f.bills_20m": Spec("count", ("BILL_PAY",), "account", 20),
    "f.card_30m": Spec("count", ("CARD_TXN",), "card", 30),
    "f.card_cnt_5m": Spec("count", ("CARD_TXN",), "card", 5),
    "f.card_count_10m": Spec("count", ("CARD_TXN",), "card", 10),
    "f.card_max_120m": Spec("max", ("CARD_TXN",), "card", 120, True, field="amount"),
    "f.card_max_30m": Spec("max", ("CARD_TXN",), "card", 30, field="amount"),
    "f.card_txn_15m": Spec("count", ("CARD_TXN",), "card", 15),
    "f.cash_count_60m": Spec("count", ("MFS_CASHOUT",), "customer", 60),
    "f.cash_max_45m": Spec("max", ("MFS_CASHOUT",), "account", 45, field="amount"),
    "f.cashouts_10m": Spec("count", ("MFS_CASHOUT",), "account", 10),
    "f.cp_senders_30m": Spec("distinct", ("TRANSFER",), "payee", 30, True, field="account_id"),
    "f.cust_amt_60m": Spec("sum", ("TRANSFER", "LOGIN"), "customer", 60, field="amount"),
    "f.dev_big_60m": Spec("count", ("TRANSFER", "MFS_CASHOUT"), "device", 60, filt=_amt_ge_10000),
    "f.dev_fail_30m": Spec("count", ("LOGIN",), "device", 30, filt=_success_false),
    "f.dev_people_60m": Spec("distinct", ("LOGIN", "TRANSFER"), "device", 60, field="customer.id"),
    "f.devices_60m": Spec("distinct", ("LOGIN",), "customer", 60, field="device_id"),
    "f.failed_25m": Spec("count", ("LOGIN",), "customer", 25, filt=_success_false),
    "f.last_memo": Spec("last", ("TRANSFER",), "account", field="memo"),
    "f.last_out_memo": Spec("last", ("TRANSFER", "MFS_CASHOUT"), "account", field="memo"),
    "f.last_reset_method": Spec("last", ("PASSWORD_RESET",), "customer", field="method"),
    "f.mins_since_device_change": Spec("mins_since", ("DEVICE_CHANGE",), "customer"),
    "f.mins_since_fail": Spec("mins_since", ("LOGIN",), "customer", filt=_success_false),
    "f.mins_since_login": Spec("mins_since", ("LOGIN",), "customer", filt=_success_true),
    "f.mins_since_out": Spec("mins_since", OUT_TYPES, "account"),
    "f.mins_since_reset": Spec("mins_since", ("PASSWORD_RESET",), "customer"),
    "f.mins_since_sim_swap": Spec("mins_since", ("SIM_SWAP",), "customer"),
    "f.new_device": Spec("last", ("DEVICE_CHANGE",), "customer", field="new_device_id"),
    "f.out_cnt_60m": Spec("count", OUT_TYPES, "account", 60),
    "f.out_new_sum_90m": Spec("sum", ("TRANSFER",), "account", 90, filt=_first_seen_missing, field="amount"),
    "f.out_sum_30m_inc": Spec("sum", OUT_TYPES, "account", 30, True, field="amount"),
    "f.payers_60m": Spec("distinct", ("TRANSFER",), "payee", 60, field="account_id"),
    "f.senders_15m": Spec("distinct", ("TRANSFER",), "payee", 15, True, field="account_id"),
    "f.senders_to_cp_60m": Spec("distinct", ("TRANSFER",), "payee", 60, True, field="account_id"),
    "f.small_card_10m": Spec("count", ("CARD_TXN",), "card", 10, filt=_amt_le_100),
    "f.tr_max_60m": Spec("max", ("TRANSFER",), "account", 60, field="amount"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = Spec("count", ("LOGIN",), "customer", _n, filt=_success_false)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = Spec("count", OUT_TYPES, "account", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = Spec("sum", OUT_TYPES, "account", _n, field="amount")

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo", "event.device_id",
    "event.rail", "event.memo", "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq", "event.verdict",
}


def is_known(name: str) -> bool:
    # Any event.<path> is a valid fact (Rule Language §1.5); the table lists the common ones.
    return name in FEATURES or name in BUILTINS or name.startswith("event.")


def parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def compute_feature(name: str, ev: dict, t: float, history: list[dict]):
    spec = FEATURES[name]
    keyval = get_path(ev, KEYS[spec.key])
    if keyval is MISSING:
        return MISSING
    ktyped = _typed(keyval)

    def qualifies(e):
        if e["type"] not in spec.types:
            return False
        kv = get_path(e, KEYS[spec.key])
        if kv is MISSING or _typed(kv) != ktyped:
            return False
        if spec.filt is not None and not spec.filt(e):
            return False
        return True

    if spec.kind in ("last", "mins_since"):
        for e in reversed(history):
            if qualifies(e):
                if spec.kind == "mins_since":
                    return int((t - e["_t"]) // 60)
                v = get_path(e, spec.field)
                return v  # MISSING if absent / null
        return MISSING

    lo = t - spec.window * 60
    items = [e for e in history if lo <= e["_t"] <= t and qualifies(e)]
    if spec.include_current and qualifies(ev):
        items.append(ev)

    if spec.kind == "count":
        return len(items)
    if spec.kind == "sum":
        s = 0
        for e in items:
            a = get_path(e, spec.field)
            if isinstance(a, (int, float)) and not isinstance(a, bool):
                s += a
        return s
    if spec.kind == "max":
        vals = [get_path(e, spec.field) for e in items]
        vals = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return max(vals) if vals else MISSING
    if spec.kind == "distinct":
        seen = set()
        for e in items:
            v = get_path(e, spec.field)
            if v is not MISSING:
                seen.add(_typed(v))
        return len(seen)
    raise ValueError(spec.kind)


def compute_builtin(name: str, ev: dict, t: float, ctx) -> Any:
    """ctx gives: available(account_id), confirmed_fraud set, history."""
    typ = ev.get("type")
    is_out = typ in OUT_TYPES
    if name == "account.balance":
        return ctx.available(ev["account_id"]) if is_out else MISSING
    if name == "txn.hour":
        return datetime.fromtimestamp(t, DHAKA).hour if is_out else MISSING
    if name == "txn.geo_is_home":
        if not is_out:
            return MISSING
        geo = get_path(ev, "geo")
        home = get_path(ev, "customer.home_geo")
        if geo is MISSING or home is MISSING:
            return MISSING
        return geo == home
    if name == "txn.amount_pct_of_monthly_avg":
        if not is_out:
            return MISSING
        avg = get_path(ev, "customer.avg_monthly_out")
        if avg is MISSING:
            avg = 0
        return (ev["amount"] * 100) // max(1, avg)
    if typ != "TRANSFER":
        return MISSING
    cp = ev.get("counterparty") or {}
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return MISSING
        try:
            d = datetime.strptime(fs, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return MISSING
        today = datetime.fromtimestamp(t, DHAKA).date()
        return (today - d).days
    if name == "counterparty.confirmed_fraud":
        acct = cp.get("account_id")
        return acct in ctx.confirmed_fraud
    if name == "counterparty.mins_since_beneficiary_add":
        acct = cp.get("account_id")
        cust = get_path(ev, "customer.id")
        for e in reversed(ctx.history):
            if (e["type"] == "BENEFICIARY_ADD" and get_path(e, "customer.id") == cust
                    and cust is not MISSING
                    and get_path(e, "beneficiary.account_id") == acct):
                return int((t - e["_t"]) // 60)
        return MISSING
    return MISSING


def compute_fact(name: str, ev: dict, t: float, ctx):
    if name.startswith("event."):
        return get_path(ev, name[len("event."):])
    if name in FEATURES:
        return compute_feature(name, ev, t, ctx.history)
    if name in BUILTINS:
        return compute_builtin(name, ev, t, ctx)
    return MISSING
