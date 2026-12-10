# Night Watch: BYTE CITY AI Hackathon (RUET CSE Fest 2K27), Mission 01

A real-time fraud rule engine for Byte City Bank. It exposes:

| Method | Path      | Purpose                                        |
|--------|-----------|------------------------------------------------|
| GET    | `/health` | `{"status":"ok"}`                              |
| POST   | `/decide` | One event in, one decision out (synchronously) |

## How it works

```
request ─► validate (400s) ─► session lookup ─► dedupe / stale check (409s)
        ─► per-night reorder buffer ─► in-order pipeline ─► stored response
```

* **Per-night state** (`app/engine.py`). Every `session_id` has its own balances, holds,
  freezes, hourly hold capacity, confirmed-fraud payees, history and stored responses.
  Nothing is shared between nights.
* **Ordering.** Events are processed strictly in `seq` order. An early arrival waits in a
  buffer. If a seq is missing while later ones wait, a gap timer (`gap_timeout_ms`, 1500 ms)
  gives the missing seqs up and the night moves on. A late copy of a given-up seq gets
  `409 STALE_SEQ`. A duplicate gets exactly the first stored answer, and a different payload
  for the same seq gets `409 PAYLOAD_MISMATCH`. Invalid events (400) never take a seq's turn.
* **Concurrency.** One asyncio event loop with one lock per night. Rush-hour requests for
  the same account are applied one by one in seq order, so balances are never overdrawn.
  Nights run in parallel.
* **Decision pipeline** (Problem Statement §10.2): money in, then frozen, then funds,
  then rules, then hold capacity, then freeze, then apply. HOLD reserves money. Analyst
  verdicts release (FRAUD) or capture (LEGIT) open holds, credit INTERNAL receivers on LEGIT,
  and mark payees as confirmed fraudsters.
* **Facts and features** (`app/features.py`). Every built-in fact and every feature in the
  keyword table is implemented from one declarative spec: event kinds, key, window, whether the
  current event counts, and the filter. Features read the whole night's history, so a rule
  added mid-night still sees earlier events.
* **Rule compiler** (`app/compiler.py`). Each English rule text is translated by Claude into
  the exact rule language (`when` / `then` / `stop`). The prompt carries the keyword table and
  the desk's speaking conventions. Output is validated, cached by text, and compiled in
  parallel inside the `SESSION_START` / `RULES_UPDATE` request. A deterministic parser
  (`app/fallback_parser.py`) is used when no API key is set, when the LLM fails, or when it has
  not answered within 3 s. If any enabled rule still cannot be compiled, the event gets
  `422 {"error":"COMPILATION_FAILED"}` and takes its seq's turn (a duplicate gets the same 422).
  After a failed `SESSION_START` the night runs on the ruleset's default only. After a failed
  `RULES_UPDATE` the previous ruleset stays in force. Disabled rules are never compiled.
* **Rule evaluation** (`app/rules.py`). Strict JSON typing (booleans are not numbers),
  missing facts make every leaf false except `is_missing`, `contains_any` uses NFC plus
  lower-casing. Rules run in (priority, id) order and `stop` ends evaluation. The final
  decision is the most severe matched outcome (DECLINE > HOLD > APPROVE), and reason codes
  are the reasons of the matched rules whose decision equals that winning decision, in
  evaluation order (organizer clarification, 10 Dec). Duplicates are compared ignoring `received_at`.

## Run locally

Requires **Python 3.11+** (tested on 3.13).

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1
# optional: export ANTHROPIC_API_KEY=...  (Claude compiles the rules; the built-in parser is the fallback)
```

Tests (no API key needed): `sh run_tests.sh`, or run each one:

```bash
python tests/replay_night0.py problem_set/Night_Watch_Night_0.json        # Night 0, 7 deliveries
python tests/test_suite.py      # API/validation, compile failure, ledger, features, operators, concurrency
python tests/ordering_http.py   # out-of-order / gap / stale over a real uvicorn server
python tests/edge_cases.py
python tests/parser_cases.py; python tests/parser_cases2.py   # English -> rule parser
```

Independent hidden suites (expectations derived from the official PDFs, never from the app):

```bash
python -I tests/hidden/test_hidden.py          # 171 runtime checks: facts, features, engine, ledger, validation, ordering, isolation, concurrency
python -I tests/hidden/test_parser_hidden.py   # 21 English -> rule compile cases (B1-B10)
python -I tests/hidden/test_parser_sweep2.py   # 20 further unseen phrasings
python -I tests/hidden/test_llm_paths.py       # LLM path with a mocked LLM: slow / failing / invalid output / no key
python -I tests/hidden/night0_http.py http://127.0.0.1:8080   # Night 0 against a running server
```

`POST /decide` takes the event as a JSON body (a `dict` body parameter, shown in `/docs`;
Swagger shows "No parameters" plus a required JSON request body, which is correct).
A body that is not JSON or not an object gets `400 {"error":"MALFORMED_JSON"}`, never
FastAPI's default 422. The body is parsed as JSON whatever content-type header is sent.

Note on manual testing of ordering: if you send seq 4 and then type seq 3 by hand more than
1.5 s later, seq 3 is correctly `409 STALE_SEQ` (the gap timeout gave it up). The grader
staggers out-of-order waves by at most 100 ms. `tests/ordering_http.py` reproduces that timing.

Environment variables:

| Name                | Default            | Meaning                                  |
|---------------------|--------------------|------------------------------------------|
| `ANTHROPIC_API_KEY` | (optional)         | Claude compiles rules; parser otherwise  |
| `NW_MODEL`          | `claude-opus-5-5`  | Model used to compile rules              |
| `NW_EFFORT`         | `low`              | Effort level for the compile call        |
| `PORT`              | `8080`             | HTTP port                                |

## Deploy

Run it as **a single process** (state is in memory) on a host that never sleeps.
A `Dockerfile` and a `Procfile` are included, so Railway, Fly.io, Render (paid instance)
or any VPS works. Optionally set `ANTHROPIC_API_KEY` in the host's environment variables.
