"""Per-night state, ordering, ledger and the decision pipeline."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime

from . import compiler
from .features import DHAKA, IN_TYPES, MISSING, OUT_TYPES, compute_fact, is_known, parse_ts
from .rules import SEVERITY, eval_cond, facts_in, ordered_rules

log = logging.getLogger("engine")

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def canon(ev: dict) -> str:
    e = {k: v for k, v in ev.items() if k != "received_at"}
    return json.dumps(e, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Ruleset:
    """A compiled, live ruleset. compiled maps enabled rule id -> compiled rule."""

    def __init__(self, raw: dict, compiled: dict):
        self.raw = raw
        self.compiled = compiled

    @classmethod
    def default_only(cls, raw: dict | None) -> "Ruleset":
        d = (raw or {}).get("default") or {"decision": "APPROVE", "reason": "NONE"}
        return cls({"default": d, "rules": []}, {})

    @classmethod
    async def build(cls, raw: dict) -> "Ruleset":
        return cls(raw, await compiler.compile_ruleset(raw))


class Session:
    def __init__(self, sid: str, start_event: dict):
        cfg = start_event["config"]
        self.sid = sid
        self.cfg = cfg
        self.gap_ms = cfg.get("gap_timeout_ms") or 1500
        self.capacity = cfg.get("hold_capacity_per_hour", 0)
        self.accounts = {a["account_id"]: a for a in cfg["accounts"]}
        self.balance = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.frozen: set[str] = set()
        self.holds: dict[int, dict] = {}       # seq -> {account, amount, to, open}
        self.hold_used: dict[str, int] = {}    # dhaka hour key -> count
        self.confirmed_fraud: set = set()
        self.history: list[dict] = []
        self.processed: dict[int, tuple[int, dict, str]] = {}
        self.pending: dict[int, tuple[dict, str, asyncio.Future]] = {}
        self.given_up: set[int] = set()
        self.next_seq = 1
        self.lock = asyncio.Lock()
        self.timer: asyncio.TimerHandle | None = None
        self.timer_for: int | None = None
        self.ruleset = Ruleset.default_only(cfg.get("rules"))
        self.last_touch = time.time()
        self.ended = False

    # ---------- helpers used by features ----------
    def available(self, acct):
        return self.balance.get(acct, 0)

    # ---------- ordering ----------
    async def submit(self, ev: dict):
        self.last_touch = time.time()
        seq = ev["seq"]
        c = canon(ev)
        if seq in self.processed:
            st, body, pc = self.processed[seq]
            if pc != c:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return st, body
        if seq in self.pending:
            pev, pc, fut = self.pending[seq]
            if pc != c:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return await asyncio.shield(fut)
        if seq < self.next_seq or seq in self.given_up:
            return 409, {"error": "STALE_SEQ"}
        fut = asyncio.get_running_loop().create_future()
        self.pending[seq] = (ev, c, fut)
        asyncio.ensure_future(self.drain())
        return await asyncio.shield(fut)

    def _arm_timer(self):
        if self.pending and self.next_seq not in self.pending:
            if self.timer is not None and self.timer_for == self.next_seq:
                return
            if self.timer is not None:
                self.timer.cancel()
            self.timer_for = self.next_seq
            loop = asyncio.get_running_loop()
            self.timer = loop.call_later(self.gap_ms / 1000.0,
                                         lambda: asyncio.ensure_future(self._gap_expired()))
        else:
            if self.timer is not None:
                self.timer.cancel()
            self.timer = None
            self.timer_for = None

    async def _gap_expired(self):
        async with self.lock:
            self.timer = None
            if not self.pending or self.next_seq in self.pending or self.timer_for != self.next_seq:
                self.timer_for = None
                await self._drain_locked()
                return
            lowest = min(self.pending)
            for s in range(self.next_seq, lowest):
                self.given_up.add(s)
            log.info("[%s] gave up seqs %d..%d", self.sid, self.next_seq, lowest - 1)
            self.next_seq = lowest
            self.timer_for = None
            await self._drain_locked()

    async def drain(self):
        async with self.lock:
            await self._drain_locked()

    async def _drain_locked(self):
        while self.next_seq in self.pending:
            seq = self.next_seq
            ev, c, fut = self.pending[seq]
            try:
                st, body = await self.process(ev)
            except Exception as e:  # noqa: BLE001
                # Never invent a success for a money event; the night still moves on.
                log.exception("[%s] process failed seq %s: %r", self.sid, seq, e)
                if ev.get("type") in OUT_TYPES or ev.get("type") in IN_TYPES:
                    st, body = 500, {"error": "INTERNAL_ERROR"}
                else:
                    st, body = 200, dict(ACK)
            self.processed[seq] = (st, body, c)
            del self.pending[seq]
            self.next_seq = seq + 1
            if not fut.done():
                fut.set_result((st, body))
        self._arm_timer()

    # ---------- processing ----------
    async def process(self, ev: dict):
        typ = ev["type"]
        t = parse_ts(ev["ts"]).timestamp()
        hev = dict(ev)
        hev["_t"] = t
        try:
            if typ in ("SESSION_START", "RULES_UPDATE"):
                raw = ev["config"]["rules"] if typ == "SESSION_START" else ev["rules"]
                try:
                    self.ruleset = await Ruleset.build(raw)
                except Exception as e:  # noqa: BLE001
                    # §1.8: the event still takes its turn. A failed SESSION_START leaves the
                    # night with its default only; a failed RULES_UPDATE keeps the previous one.
                    log.error("[%s] seq %s: ruleset compile failed: %r", self.sid, ev["seq"], e)
                    return 422, {"error": "COMPILATION_FAILED"}
                return 200, dict(ACK)
            if typ == "SESSION_END":
                self.ended = True
                return 200, dict(ACK)
            if typ == "ANALYST_VERDICT":
                self._verdict(ev)
                return 200, dict(ACK)
            if typ in IN_TYPES:
                acct = ev["account_id"]
                self.balance[acct] += ev["amount"]
                return 200, {
                    "decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                    "actions": [], "balance_after": self.balance[acct], "facts": {},
                    "explanation": f"Incoming {typ} of {ev['amount']} Taka credited; no rules apply.",
                }
            if typ in OUT_TYPES:
                return 200, await self._money_out(ev, hev, t)
            return 200, dict(ACK)
        finally:
            self.history.append(hev)

    def _verdict(self, ev):
        ref = ev["ref_seq"]
        rec = self.processed.get(ref)
        if rec is None:
            return
        _, body, _ = rec
        h = self.holds.get(ref)
        if body.get("decision") == "HOLD" and h is not None and h["open"]:
            h["open"] = False
            if ev["verdict"] == "FRAUD":
                self.balance[h["account"]] += h["amount"]
            else:
                if h["to"] is not None and h["to"] in self.balance:
                    self.balance[h["to"]] += h["amount"]
        if ev["verdict"] == "FRAUD":
            refev = next((e for e in self.history if e.get("seq") == ref), None)
            if refev is not None and refev["type"] == "TRANSFER":
                cp = refev.get("counterparty") or {}
                if cp.get("account_id") is not None:
                    self.confirmed_fraud.add(cp["account_id"])

    async def _money_out(self, ev, hev, t):
        acct = ev["account_id"]
        amt = ev["amount"]
        if acct in self.frozen:
            return self._resp("DECLINE", ["ACCOUNT_FROZEN"], [], [], acct, {},
                              f"Declined: account {acct} is frozen.")
        if self.balance[acct] < amt:
            return self._resp("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], acct, {},
                              f"Declined: available balance {self.balance[acct]} is lower than {amt}.")

        rs = self.ruleset
        compiled = rs.compiled
        rules = ordered_rules(rs.raw)
        cache: dict = {}

        def get_fact(name):
            if name not in cache:
                cache[name] = compute_fact(name, ev, t, self) if is_known(name) else MISSING
            return cache[name]

        # facts read by every enabled rule
        names: list = []
        for r in rules:
            cr = compiled.get(r["id"])
            if cr is not None:
                facts_in(cr["when"], names)
        facts = {}
        for n in names:
            if n.startswith("event.") or not is_known(n):
                continue
            v = get_fact(n)
            facts[n] = None if v is MISSING else v

        matched, mrules = [], []
        for r in rules:
            cr = compiled.get(r["id"])
            if cr is None:
                continue
            if eval_cond(cr["when"], get_fact):
                matched.append(r["id"])
                mrules.append(cr)
                if cr["stop"]:
                    break

        if mrules:
            decision = max((m["decision"] for m in mrules), key=lambda d: SEVERITY[d])
            reasons = []
            for m in mrules:   # organizer clarification: only rules whose decision is the winning one
                if m["decision"] == decision and m["reason"] != "NONE" and m["reason"] not in reasons:
                    reasons.append(m["reason"])
            reasons = reasons or ["NONE"]
        else:
            d = rs.raw.get("default") or {}
            decision = d.get("decision", "APPROVE")
            reasons = [d.get("reason", "NONE")]

        actions = []
        why = f"rules matched: {', '.join(matched)}" if matched else "no rule matched; default applied"
        if decision == "HOLD":
            hk = datetime.fromtimestamp(t, DHAKA).strftime("%Y-%m-%dT%H")
            if self.hold_used.get(hk, 0) >= self.capacity:
                decision = "APPROVE"
                reasons = ["HOLD_CAPACITY_EXCEEDED"]
                why += "; hold capacity for this hour used up, approved"
            else:
                self.hold_used[hk] = self.hold_used.get(hk, 0) + 1
        if decision == "DECLINE" and any(m["decision"] == "DECLINE" and m["freeze"] for m in mrules):
            actions = [{"type": "FREEZE", "account_id": acct}]

        # apply
        if decision == "APPROVE":
            self.balance[acct] -= amt
            if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
                to = ev["counterparty"]["account_id"]
                if to in self.balance:
                    self.balance[to] += amt
        elif decision == "HOLD":
            self.balance[acct] -= amt
            to = None
            if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
                to = ev["counterparty"]["account_id"]
            self.holds[ev["seq"]] = {"account": acct, "amount": amt, "to": to, "open": True}
        if actions:
            self.frozen.add(acct)

        fact_txt = ", ".join(f"{k}={json.dumps(v)}" for k, v in facts.items())
        expl = f"{decision} ({', '.join(reasons)}): {why}. Facts: {fact_txt or 'none'}."
        return self._resp(decision, reasons, matched, actions, acct, facts, expl)

    def _resp(self, decision, reasons, matched, actions, acct, facts, expl):
        return {
            "decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions, "balance_after": self.balance[acct], "facts": facts,
            "explanation": expl,
        }


class Store:
    def __init__(self):
        self.sessions: dict[str, Session] = {}

    def gc(self, max_idle=3 * 3600):
        now = time.time()
        for sid in [s for s, v in self.sessions.items() if now - v.last_touch > max_idle]:
            del self.sessions[sid]
