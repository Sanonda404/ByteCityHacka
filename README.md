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
  not answered within 4.5 s. If any enabled rule still cannot be compiled, the event gets
  `422 {"error":"COMPILATION_FAILED"}` and takes its seq's turn (a duplicate gets the same 422).
  After a failed `SESSION_START` the night runs on the ruleset's default only. After a failed
  `RULES_UPDATE` the previous ruleset stays in force. Disabled rules are never compiled.
* **Rule evaluation** (`app/rules.py`). Strict JSON typing (booleans are not numbers),
  missing facts make every leaf false except `is_missing`, `contains_any` uses NFC plus
  lower-casing. Rules run in (priority, id) order and `stop` ends evaluation. The final
  decision is the most severe matched outcome (DECLINE > HOLD > APPROVE), and reason codes
  are the matched rules' reasons in order.

## Run locally

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...      # used to compile the English rules
uvicorn app.main:app --port 8080 --workers 1
python tests/replay_night0.py path/to/Night_Watch_Night_0.json   # uses the LLM
python tests/replay_night0.py path/to/Night_Watch_Night_0.json --fake
python tests/edge_cases.py
python tests/test_suite.py        # API, compile failure, ledger, features, concurrency
python tests/parser_cases.py; python tests/parser_cases2.py   # English -> rule parser
```

`POST /decide` takes the event as a JSON body (`dict` body parameter, shown in `/docs`).
A body that is not JSON or not an object gets `400 {"error":"MALFORMED_JSON"}`, never
FastAPI's default 422. The body is parsed as JSON whatever content-type header is sent.

Environment variables:

| Name                | Default            | Meaning                                  |
|---------------------|--------------------|------------------------------------------|
| `ANTHROPIC_API_KEY` | (required)         | Claude API key for the rule compiler     |
| `NW_MODEL`          | `claude-opus-5-5`  | Model used to compile rules              |
| `NW_EFFORT`         | `low`              | Effort level for the compile call        |
| `PORT`              | `8080`             | HTTP port                                |

## Deploy

Run it as **a single process** (state is in memory) on a host that never sleeps.
A `Dockerfile` and a `Procfile` are included, so Railway, Fly.io, Render (paid instance)
or any VPS works. Set `ANTHROPIC_API_KEY` in the host's environment variables.
