"""Evaluation of compiled rules (Rule Language §1.3-1.4)."""
from __future__ import annotations

import unicodedata

from .features import MISSING

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _kind(v):
    if v is None or v is MISSING:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "list"
    return "obj"


def _eq(a, b):
    return _kind(a) == _kind(b) and _kind(a) in ("bool", "num", "str") and a == b


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(op: str, fact, value) -> bool:
    if op == "is_missing":
        return fact is MISSING or fact is None
    if fact is MISSING or fact is None:
        return False
    fk = _kind(fact)
    if op in ("eq", "neq"):
        if fk not in ("bool", "num", "str") or _kind(value) != fk:
            return False
        return (fact == value) if op == "eq" else (fact != value)
    if op in ("gt", "gte", "lt", "lte"):
        if fk != "num" or _kind(value) != "num":
            return False
        return {"gt": fact > value, "gte": fact >= value,
                "lt": fact < value, "lte": fact <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list) or fk not in ("bool", "num", "str"):
            return False
        hit = any(_eq(fact, x) for x in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if fk != "str" or not isinstance(value, list):
            return False
        f = _norm(fact)
        return any(isinstance(x, str) and _norm(x) in f for x in value)
    return False


def eval_cond(cond, get_fact) -> bool:
    if not isinstance(cond, dict):
        return False
    if "all" in cond:
        return all(eval_cond(c, get_fact) for c in cond["all"])
    if "any" in cond:
        return any(eval_cond(c, get_fact) for c in cond["any"])
    if "not" in cond:
        return not eval_cond(cond["not"], get_fact)
    if "fact" in cond:
        return eval_leaf(cond.get("op"), get_fact(cond["fact"]), cond.get("value"))
    return False


def facts_in(cond, out: list):
    if not isinstance(cond, dict):
        return out
    if "all" in cond:
        for c in cond["all"]:
            facts_in(c, out)
    elif "any" in cond:
        for c in cond["any"]:
            facts_in(c, out)
    elif "not" in cond:
        facts_in(cond["not"], out)
    elif "fact" in cond:
        if cond["fact"] not in out:
            out.append(cond["fact"])
    return out


def ordered_rules(ruleset: dict):
    rules = [r for r in ruleset.get("rules", []) if r.get("enabled") is True]
    return sorted(rules, key=lambda r: (r.get("priority", 0), r.get("id", "")))
