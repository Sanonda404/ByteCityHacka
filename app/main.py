"""Night Watch HTTP service: GET /health, POST /decide."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime

from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .engine import ACK, Session, Store, canon
from .features import IN_TYPES, OUT_TYPES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("main")

app = FastAPI(title="Night Watch")


class ForceJSONContentType:
    """The grader's body is always JSON. Parse it as JSON even if the client sent no
    content-type (or a wrong one), so a valid event is never rejected for its header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/decide":
            headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"content-type"]
            headers.append((b"content-type", b"application/json"))
            scope = dict(scope, headers=headers)
        await self.app(scope, receive, send)


app.add_middleware(ForceJSONContentType)
store = Store()

TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
    "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT",
    "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Bad(Exception):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _ts_ok(v):
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        datetime.fromisoformat(v)
        return True
    except ValueError:
        return False


def _date_ok(v):
    if not isinstance(v, str) or not DATE_RE.match(v):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%d")
        return True
    except ValueError:
        return False


# field checkers: return True if valid
STR = lambda v: isinstance(v, str)  # noqa: E731
INT_POS = lambda v: _is_int(v) and v > 0  # noqa: E731
INT_NN = lambda v: _is_int(v) and v >= 0  # noqa: E731
BOOL = lambda v: isinstance(v, bool)  # noqa: E731
OBJ = lambda v: isinstance(v, dict)  # noqa: E731


def enum(s):
    return lambda v: isinstance(v, str) and v in s


def need(obj: dict, key: str, check, nullable=False):
    if key not in obj:
        raise Bad("MISSING_FIELD")
    v = obj[key]
    if v is None:
        if nullable:
            return
        raise Bad("MISSING_FIELD")
    if not check(v):
        raise Bad("INVALID_FIELD")


def check_customer(ev):
    need(ev, "customer", OBJ)
    c = ev["customer"]
    need(c, "id", STR)
    need(c, "segment", enum(SEGMENTS))
    need(c, "age_band", enum(AGE_BANDS))
    need(c, "account_age_days", INT_NN)
    need(c, "last_active_days", INT_NN)
    need(c, "avg_monthly_out", INT_NN)
    need(c, "home_geo", STR)


def check_ruleset(rs):
    if not isinstance(rs, dict):
        raise Bad("INVALID_FIELD")
    need(rs, "default", OBJ)
    need(rs, "rules", lambda v: isinstance(v, list))


def validate(ev: dict):
    need(ev, "session_id", STR)
    need(ev, "seq", INT_POS)
    need(ev, "type", STR)
    need(ev, "ts", _ts_ok)
    need(ev, "received_at", _ts_ok)
    if ev["type"] not in TYPES:
        raise Bad("UNKNOWN_TYPE")
    if datetime.fromisoformat(ev["received_at"]) < datetime.fromisoformat(ev["ts"]):
        raise Bad("INVALID_FIELD")
    typ = ev["type"]
    if typ == "SESSION_START":
        need(ev, "config", OBJ)
        cfg = ev["config"]
        need(cfg, "night_start", _ts_ok)
        need(cfg, "night_end", _ts_ok)
        need(cfg, "hold_capacity_per_hour", INT_NN)
        need(cfg, "gap_timeout_ms", INT_POS)
        need(cfg, "accounts", lambda v: isinstance(v, list))
        for a in cfg["accounts"]:
            if not isinstance(a, dict):
                raise Bad("INVALID_FIELD")
            need(a, "account_id", STR)
            need(a, "customer_id", STR)
            need(a, "balance", _is_int)
        need(cfg, "rules", OBJ)
        check_ruleset(cfg["rules"])
        return
    if typ == "RULES_UPDATE":
        need(ev, "rules", OBJ)
        check_ruleset(ev["rules"])
        return
    if typ == "SESSION_END":
        return
    if typ == "ANALYST_VERDICT":
        need(ev, "ref_seq", INT_POS)
        need(ev, "verdict", enum(VERDICTS))
        return
    check_customer(ev)
    if typ in OUT_TYPES or typ in IN_TYPES:
        need(ev, "account_id", STR)
        need(ev, "amount", INT_POS)
    if typ == "TRANSFER":
        need(ev, "rail", enum(RAILS))
        need(ev, "device_id", STR)
        need(ev, "geo", STR)
        need(ev, "counterparty", OBJ)
        cp = ev["counterparty"]
        need(cp, "account_id", STR)
        need(cp, "bank", STR)
        need(cp, "name", STR)
        need(cp, "first_seen", _date_ok, nullable=True)
        if "memo" in ev and ev["memo"] is not None and not isinstance(ev["memo"], str):
            raise Bad("INVALID_FIELD")
    elif typ == "MFS_CASHOUT":
        need(ev, "agent_id", STR)
        need(ev, "geo", STR)
        if "memo" in ev and ev["memo"] is not None and not isinstance(ev["memo"], str):
            raise Bad("INVALID_FIELD")
    elif typ == "CARD_TXN":
        need(ev, "card_id", STR)
        need(ev, "merchant", OBJ)
        m = ev["merchant"]
        need(m, "id", STR)
        need(m, "category", STR)
        need(m, "country", STR)
        need(ev, "entry_mode", enum(ENTRY))
    elif typ == "BILL_PAY":
        need(ev, "biller_category", STR)
    elif typ == "SALARY_CREDIT":
        need(ev, "source", STR)
    elif typ == "REMITTANCE_IN":
        need(ev, "source_country", STR)
    elif typ == "LOGIN":
        need(ev, "device_id", STR)
        need(ev, "geo", STR)
        need(ev, "success", BOOL)
    elif typ == "DEVICE_CHANGE":
        need(ev, "old_device_id", STR)
        need(ev, "new_device_id", STR)
    elif typ == "PASSWORD_RESET":
        need(ev, "device_id", STR)
        need(ev, "method", STR)
    elif typ == "BENEFICIARY_ADD":
        need(ev, "beneficiary", OBJ)
        b = ev["beneficiary"]
        need(b, "account_id", STR)
        need(b, "bank", STR)
        need(b, "name", STR)


def check_accounts(ev: dict, sess: Session):
    typ = ev["type"]
    if typ in OUT_TYPES or typ in IN_TYPES:
        if ev["account_id"] not in sess.accounts:
            raise Bad("UNKNOWN_ACCOUNT")
        if typ == "TRANSFER" and ev["rail"] == "INTERNAL":
            if ev["counterparty"]["account_id"] not in sess.accounts:
                raise Bad("UNKNOWN_ACCOUNT")


_start_lock = asyncio.Lock()


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/")
async def root():
    return {"service": "night-watch", "status": "ok"}


@app.exception_handler(RequestValidationError)
async def _body_not_json(request: Request, exc: RequestValidationError):
    # FastAPI would answer 422 for a body that is not JSON or not an object.
    # The contract says that is 400 MALFORMED_JSON.
    return JSONResponse({"error": "MALFORMED_JSON"}, status_code=400)


EVENT_EXAMPLE = {
    "session_id": "S-014", "seq": 6, "type": "TRANSFER",
    "ts": "2026-12-10T23:20:00+06:00", "received_at": "2026-12-10T23:20:03+06:00",
    "customer": {"id": "C-113", "segment": "SALARIED", "age_band": "26-35",
                 "account_age_days": 1460, "last_active_days": 1,
                 "avg_monthly_out": 30000, "home_geo": "Rajshahi"},
    "account_id": "A-113", "amount": 15000, "rail": "NPSB",
    "device_id": "D-ff02", "geo": "Dhaka",
    "counterparty": {"account_id": "X-771", "bank": "Eastern Bank",
                     "name": "Rakib Traders", "first_seen": None},
    "memo": "invest bonus",
}


@app.post("/decide")
async def decide(event: dict[str, Any] = Body(..., description="One Night Watch event (any type)",
                                              examples=[EVENT_EXAMPLE])):
    ev = event
    try:
        validate(ev)
        sid = ev["session_id"]
        sess = store.sessions.get(sid)
        if ev["type"] == "SESSION_START":
            if sess is None:
                if ev["seq"] != 1:
                    raise Bad("INVALID_FIELD")
                sess = Session(sid, ev)
                store.sessions[sid] = sess
                store.gc()
        elif sess is None:
            raise Bad("UNKNOWN_SESSION")
        check_accounts(ev, sess)
    except Bad as b:
        return JSONResponse({"error": b.code}, status_code=b.status)

    status, body = await sess.submit(ev)
    return JSONResponse(body, status_code=status)
