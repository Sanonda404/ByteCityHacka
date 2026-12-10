# Night Watch

**A real-time fraud rule engine for Byte City Bank, built for the BYTE CITY AI Hackathon (RUET CSE Fest 2K27), Mission 01.**

The bank's risk desk writes fraud rules in plain English and can replace the whole ruleset in the middle of the night. Night Watch turns those rules into exact logic, puts every event in its right place even when the network delivers it late, twice, or out of order, keeps the night's ledger, and returns **one correct answer per event, synchronously, in well under 8 seconds**.

## Architecture: the life of one event

```mermaid
flowchart TD
    A["POST /decide<br/>one event in"] --> B["main.py<br/>parse JSON, validate fields (400s)"]
    B --> C["engine.py checks<br/>duplicate, mismatch, stale (409s)"]
    C --> D["Reorder buffer<br/>strict seq order, 1500 ms gap timer"]
    D --> E["One lock per night<br/>events applied one at a time"]
    E --> P1["1. Money in<br/>credit, APPROVE"]
    P1 --> P2["2. Frozen?<br/>DECLINE"]
    P2 --> P3["3. Funds?<br/>DECLINE"]
    P3 --> P4["4. Rules<br/>strictest decision wins"]
    P4 --> P5["5. Hold capacity<br/>HOLD becomes APPROVE if full"]
    P5 --> P6["6. Freeze<br/>FREEZE action"]
    P6 --> P7["7. Apply<br/>ledger + store response"]
    P7 --> R["Response (under 8 s)<br/>decision, reason_codes, matched_rules,<br/>actions, balance_after, facts, explanation"]
    RE["Rule engine<br/>compiler.py + features.py + rules.py"] -.-> P4
    ST[("Night state in memory<br/>balances, holds, freezes, history")] -.-> E
```

## Why this design

| Principle | How Night Watch does it |
|-----------|-------------------------|
| **Correct before clever** | The per-event path (ordering, features, rules, ledger) is pure deterministic code. No LLM is called while deciding an event. |
| **AI only where language is hard** | Claude is used once per unique rule text to translate English into the exact rule language. Results are validated and cached. |
| **Works with no AI at all** | A deterministic built-in parser takes over when there is no API key, the LLM errors, returns invalid JSON, or takes longer than 3 s. |
| **Never invent facts** | Anything the keyword table does not define is treated as missing, and missing means the condition is false. |
| **Isolated and race-free** | Every night (`session_id`) has its own state and its own lock. Nights run in parallel; events inside a night run one at a time, in `seq` order. |

## API

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | `{"status":"ok"}` |
| POST | `/decide` | One event in, one JSON response out |

A response contains `decision` (`APPROVE`, `HOLD`, `DECLINE` or `ACK`), `reason_codes`, `matched_rules`, `actions` (for example `FREEZE`), `balance_after`, `facts` and `explanation`.

| Status | Error codes |
|--------|-------------|
| 400 | `MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT` |
| 409 | `PAYLOAD_MISMATCH`, `STALE_SEQ` |
| 422 | `COMPILATION_FAILED` (ruleset events only) |

A body that is not a JSON object always returns `400 MALFORMED_JSON`, never FastAPI's default 422, whatever content-type header is sent.

## How it works

### 1. Ordering, duplicates and gaps

- Events are processed **strictly in `seq` order**. An early event waits in a per-night buffer.
- If a `seq` is missing while later ones wait, a **1500 ms gap timer** (`gap_timeout_ms`) gives the missing `seq` up and the night moves on. A late copy of a given-up `seq` gets `409 STALE_SEQ`.
- A **duplicate** (same `session_id`, `seq` and payload; only `received_at` may differ) gets exactly the first stored response, even if the rules have changed since. Any other difference gets `409 PAYLOAD_MISMATCH`.
- Invalid events (400) are not stored and never take a `seq`'s turn. A 422 does take its turn, and its duplicate gets the same 422.

### 2. Concurrency

One asyncio event loop with **one lock per night**. A rush of requests on the same account is applied one by one in `seq` order, so a balance can never be overdrawn. Different nights never block each other.

### 3. Decision pipeline

| Step | What happens |
|------|--------------|
| 1. Money in | `SALARY_CREDIT` / `REMITTANCE_IN`: credit the account, `APPROVE` with `["NONE"]`, no rules (credited even into a frozen account). |
| 2. Frozen | Frozen account: `DECLINE` with `["ACCOUNT_FROZEN"]`. |
| 3. Funds | Available balance lower than the amount: `DECLINE` with `["INSUFFICIENT_FUNDS"]`. |
| 4. Rules | Evaluate the live ruleset. |
| 5. Hold capacity | A `HOLD` when this Dhaka-clock hour's analyst capacity is used up becomes `APPROVE` with `["HOLD_CAPACITY_EXCEEDED"]`. `matched_rules` is unchanged. |
| 6. Freeze | A final `DECLINE` whose matched rule says freeze emits a `FREEZE` action; the account stays frozen for the night. |
| 7. Apply | `APPROVE` debits, `HOLD` reserves, `DECLINE` changes nothing. The response is stored under its `seq`. |

Analyst verdicts close the loop: **FRAUD** releases an open hold and marks the payee a confirmed fraudster for the rest of the night; **LEGIT** captures the hold and credits the receiver of an `INTERNAL` transfer. Approved `INTERNAL` transfers credit the receiver immediately.

### 4. Rule compiler (the AI part)

```
English rule --> Claude (max 3 s) --> validate --> cache by text --> exact rule { when, then, stop }
                   |  no key / error / invalid JSON / timeout
                   +--> deterministic built-in parser --> exact rule
```

- The prompt carries the **keyword table** and the desk's **wording conventions**, so Claude maps phrases to defined features and never makes up new ones.
- Rules are compiled **in parallel** inside the `SESSION_START` / `RULES_UPDATE` request. Disabled rules are never compiled.
- If an enabled rule still cannot be compiled, the event gets `422 COMPILATION_FAILED`. After a failed `SESSION_START` the night runs on the default decision; after a failed `RULES_UPDATE` the previous ruleset stays in force.

### 5. Feature engine

All built-in facts and every keyword-table feature come from **one declarative spec** (event kinds, key, window, whether the current event counts, filter) in `app/features.py`.

- History is every valid, non-duplicate event already processed that night, **including declined ones**.
- Windows include both ends: `[t - W, t]`. "Minutes since" is whole minutes, rounded down. All calendars and clocks are **Dhaka time (UTC+6)**.
- A past event counts only if it shares the feature's key (account, customer, card, device or payee).
- A rule added mid-night still sees the whole night so far.
- The `facts` object echoes exactly what the enabled rules read, with `null` for missing values.

### 6. Rule evaluation

- Rules run in `(priority, id)` order; a matching rule with "stop" ends evaluation.
- Strict JSON typing: booleans are not numbers, and `"7000"` is not `7000`.
- Missing or mismatched facts make every leaf false except `is_missing`. This includes `neq` and `not_in`, and a surrounding `not` flips the result to true.
- `contains_any` compares NFC-normalized, lower-cased text.
- **Several matches:** the strictest decision wins (`DECLINE` > `HOLD` > `APPROVE`). `reason_codes` holds only the reasons of matched rules whose decision equals the winner. `matched_rules` still lists every match in evaluation order.

> Example: a `HOLD` rule for mule activity and a `DECLINE` rule for account takeover both match. The answer is `DECLINE`, `reason_codes` is `["ACCOUNT_TAKEOVER"]`, and `matched_rules` lists both rules.

## MODELS

| Component | Model | Where it runs | Why |
|-----------|-------|---------------|-----|
| Rule compiler | Claude via the Anthropic API (default `claude-opus-5-5`, effort `low`; set with `NW_MODEL` / `NW_EFFORT`) | Anthropic API, only when `ANTHROPIC_API_KEY` is set | Best at turning free-form English into exact structured rules. Called once per unique rule text, then cached, so cost and latency stay tiny. |
| Fallback parser | None (deterministic Python, `app/fallback_parser.py`) | In the service process | Makes the service fully usable offline, with no key, quota or network risk. |

**Cost and latency:** the LLM is never on the per-event path. A night with 5 rules costs at most 5 short compile calls (fewer with caching), not one per event.

## Guardrails

- LLM output is **validated** against the rule language before use; invalid output is discarded and the parser is used.
- The LLM can only reference features from the keyword table. Unknown features compile to "missing", which is false.
- A **3 s** LLM budget protects the 8 s response limit.
- Errors are explicit (`COMPILATION_FAILED`, 400s, 409s) instead of guessed decisions.
- State is isolated per night: nothing leaks between `session_id`s.

## Testing

All numbers below come from running the submitted build (v2) in a clean folder.

| Suite | Result |
|-------|--------|
| Night 0 replay (in-process and over real HTTP) | **7 / 7** |
| Independent spec-derived runtime suite (facts, features, engine, ledger, validation, ordering, isolation, concurrency) | **177 / 177** |
| English to rule compile cases (B1 to B10 regressions) | **21 / 21** (was 4 / 21 before hardening) |
| Unseen-phrasing sweep, written after the fixes to catch overfitting | **20 / 20** (was 8 / 20) |
| LLM path with a mocked LLM (success, error, invalid JSON, slower than 3 s, invented fact, no key) | **7 / 7** |
| Own regression suites (226-check API/ledger suite, edge cases, parser cases, real-HTTP ordering) | all pass |

The adversarial tests cover Dhaka-calendar day counts across midnight, window edges at exactly `W` minutes and `W` minutes plus 1 second, declined events in history, strict types, NFC Unicode, integers above 2^53, hold capacity at the 22:59:59 / 23:00:00 boundary, a 30-request rush on one account, out-of-order waves, stale `seq`s, duplicates of buffered events, and malformed bodies, enums, timestamps and amounts.

## Run locally

Requires **Python 3.11+** (tested on 3.13).

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1
curl -s localhost:8080/health     # {"status":"ok"}
```

Optional: `export ANTHROPIC_API_KEY=...` so Claude compiles the rules. Without it, the built-in parser does the job.

### Run the tests (no API key needed)

```bash
sh run_tests.sh                                                   # everything
python tests/replay_night0.py problem_set/Night_Watch_Night_0.json
python -I tests/hidden/test_hidden.py                             # 177 runtime checks
python -I tests/hidden/test_parser_hidden.py                      # 21 compile cases
python -I tests/hidden/test_parser_sweep2.py                      # 20 unseen phrasings
python -I tests/hidden/test_llm_paths.py                          # mocked LLM paths
python -I tests/hidden/night0_http.py http://127.0.0.1:8080       # Night 0 over HTTP
```

Manual ordering tests: if you send `seq` 4 and then `seq` 3 by hand more than 1.5 s later, `seq` 3 correctly gets `409 STALE_SEQ`. The grader staggers out-of-order waves by at most 100 ms, and `tests/ordering_http.py` reproduces that timing.

### Environment variables

| Name | Default | Meaning |
|------|---------|---------|
| `ANTHROPIC_API_KEY` | (optional) | Enables Claude rule compilation; the parser is the fallback |
| `NW_MODEL` | `claude-opus-5-5` | Model used to compile rules |
| `NW_EFFORT` | `low` | Effort level for the compile call |
| `PORT` | `8080` | HTTP port |

## Deploy

State lives in memory, so run **exactly one instance with one worker** on a host that never sleeps (Railway, Fly.io, a paid Render instance, or any VPS). A `Dockerfile` and a `Procfile` are included.

```bash
docker build -t night-watch .
docker run -p 8080:8080 -e PORT=8080 night-watch
# optional: add -e ANTHROPIC_API_KEY=...
```

After deploying, verify with `python -I tests/hidden/night0_http.py https://<your-service>` and expect **7 / 7**.

## Project layout

```
app/
  main.py             HTTP layer: /health, /decide, JSON parsing, validation, exact error codes
  engine.py           Sessions, ordering, idempotency, decision pipeline, holds, freezes, verdicts
  compiler.py         English to exact rules (Claude, validated, cached, parallel)
  fallback_parser.py  Deterministic parser following the desk's wording conventions
  features.py         Declarative facts and keyword-table features
  rules.py            Operators, strict typing, priority ordering, stop rules
tests/                Our suites
tests/hidden/         Independent suites derived only from the official PDFs
problem_set/          Official problem PDFs and Night 0
```

## Assumptions

- When two matched rules share the winning decision, `NONE` is dropped from `reason_codes` unless it is the only reason.
- Duplicate reason codes are listed once.
- A rule that says a field "is null" compiles literally to `eq null`, which is never true.
- Idle sessions are cleaned up after 3 hours.

## Known limitations

- **Real Claude path:** tested with a mocked LLM only (no API key was available while testing). The service is fully functional without a key.
- **Parser coverage:** the fallback parser is pattern-based. It passes 85 hand-written phrasings, but unseen wording can still be misread. If any enabled rule fails to compile, the event gets a 422, as the rule language allows.
- **Memory-only state:** a restart during evaluation drops nights in progress, so run one always-on instance.
- **Deployment check:** verified locally with the Procfile command; always run the Night 0 script against the deployed URL.

---

Built by **SOHOCHORI** for RUET CSE Fest 2K27.
