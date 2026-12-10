# Night Watch: hardening changes and test report

Base: `ByteCity.zip` (ByteCityHacka). Changed files: `app/fallback_parser.py` (parser fixes) and `app/engine.py` (one line, organizer clarification 2). The original ByteCity.zip `app/` and `tests/` were byte-identical to the build covered by `HIDDEN_TEST_REPORT.md`.
Nothing was pushed to GitHub, and the original zip was not modified.

## 1. Audit summary (pipeline, as built)

`main.py` parses the body (400 MALFORMED_JSON), validates the event (400s), and looks up the session. `engine.py` does the dedupe and PAYLOAD_MISMATCH / STALE_SEQ checks (409), then buffers the event per night in seq order, with a 1500 ms gap timer that gives up missing seqs. Events are processed one at a time under a per-night lock, in pipeline order: money-in, frozen, funds, rules, hold capacity, freeze, apply/store. Features (`features.py`) scan the night's history. Rules are compiled by `compiler.py` (LLM if `ANTHROPIC_API_KEY` is set, else the parser in `fallback_parser.py`) and evaluated by `rules.py`.

Independent verification found no defects in validation, ordering, idempotency, features, the rule engine, the ledger, isolation or concurrency (171/171 spec-derived checks; details in `tests/hidden/HIDDEN_TEST_REPORT.md`). **Every genuine defect was in the English parser.** That is the path used when there is no API key, when the LLM fails, or when the LLM takes longer than 3 s.

## 2. Defects fixed (only `app/fallback_parser.py` changed, about 70 lines)

| # | Defect (reproduced) | Root cause | Fix |
|---|---|---|---|
| B1 | `memo contains "gift card"` compiled to `unknown.card` | Feature lookup ran on the text including quoted values, so the word *card* inside a quote picked the card branch | Quoted values are blanked before fact lookup |
| B2 | `bill category is "GAS"` compiled to `unknown.bills` | Bill/card/cash-out branches fired with no time window | Those count/max branches now require a window. Otherwise lookup falls through to plain fields |
| B3 | 90-min new-payee **sum** compiled to `counterparty.is_new eq true` (threshold lost) | The `never paid` check ran before the sum check | The `out_new_sum_90m` check now runs first (needs sum/total and a window) |
| B4 | `transfers or MFS cash-outs of at least 10000` was split into garbage `any` | The grouping splitter treated a list of event kinds as boolean OR/AND | Splitter skips `or`/`and` between two event-kind nouns. `dev_big_60m` is checked before the cash-out branch |
| B5 | `f.last_out_memo`, `f.dev_people_60m`, `f.cust_amt_60m` wordings gave a ParseError, so the **whole ruleset got a 422** | Same as B4, plus `total` wasn't accepted for `cust_amt_60m` | Covered by the B4 fix; `total` is now accepted |
| B6 | `customer's usual city` / `home city is "X"` read `event.geo` / `txn.geo_is_home` | No mapping to `event.customer.home_geo` | Mapping added (the quoted-place form only; `whether … home …` stays the boolean) |
| B7 | `device used`, `card used`, `payee's account`, `customer's ID` compiled to `unknown.*`, so the rule never fired | Missing mappings | `event.device_id`, `event.card_id`, `event.counterparty.account_id`, `event.customer.id` added |
| B8 | `new device from the latest device change is "D-9"` read `f.mins_since_device_change` | Narrow trigger words for `f.new_device` | `from` added as a trigger |
| B9 | `equals the number 1` on a boolean fact became `eq true`. `equals the string "true"` became boolean `true` | The boolean-fact shortcut ignored the stated type (RL §1.4, §1.7 "the type is named") | Stated number/string types are kept. True/false detection ignores quoted text |
| B10 | `For elderly customers aged 60 or more, if …` and `For students, if …` gave a 422 | The condition locator only accepted `If/When …` or outcome first | A `For <scope>, if …` prefix is parsed into segment / age-band leaves and ANDed with the condition (RL §1.7 says wording is free; this adds no new semantics). An unrecognized scope still raises an error rather than guessing |
| extra | `came from one of these: "AE", "MY"` became `eq "AE"` | List detection required the literal `is one of` | Any `one of` / `none of` (not `any one of`) is treated as a list |
| extra | `first-seen date is null` gave a ParseError | `null` value unsupported | Mapped to `event.counterparty.first_seen` with a literal `eq null`, which is never true per RL §1.4. This is ambiguous; see §4 |

### Organizer clarifications (10 Dec, 8:31 PM)

| Clarification | Code before | Action |
|---|---|---|
| 1. Several matched rules: strictest decision wins (DECLINE > HOLD > APPROVE) | Already done (`engine.py`, `max` by `SEVERITY`) | None. Regression test E13 |
| 2. reason_codes only from matched rules whose decision is the winning decision | **Wrong**: reasons from every matched rule | `app/engine.py`, one condition: `m["decision"] == decision`. matched_rules still lists every matched rule; freeze still follows PS §10.2 step 6. Tests E13 a/b |
| 3. Duplicate = same session_id, seq and payload; received_at may differ | Already done (`canon()` drops `received_at`) | None. Regression test O09: a received_at change returns the stored answer with no double debit; a ts or customer change returns 409 PAYLOAD_MISMATCH |

Deliberately **not** changed:
* `compile_ruleset` still answers 422 for the whole ruleset when any enabled rule fails to compile. RL §1.8 allows this, and the brief said to keep spec-compliant behavior where things are ambiguous.
* No other module, dependency or deployment file changed. `run_tests.sh` now also runs the hidden suites, and README lists them.
* The stray file `erve verified Night Watch baseline•git push -u origin verified-baseline` (an accidental terminal paste in the repo root) is left out of the final zip.

## 3. Test results (actual runs, no API key)

| Test suite | Before | After | Status |
|---|---:|---:|---|
| Existing regression (`run_tests.sh` originals: Night 0 x2, test_suite 226, edge_cases, parser 16 + 28, ordering_http 16) | all pass | all pass | ✅ |
| Hidden runtime (`test_hidden.py`, now with organizer-clarification tests E13 and O09) | 168/171 | **177/177** | ✅ |
| Parser compile B1–B10 (`test_parser_hidden.py`) | 4/21 | **21/21** | ✅ (C15 and C18 are ambiguity cases; they pass on the literal reading) |
| New adversarial parser sweep, unseen phrasings (`test_parser_sweep2.py`) | 8/20 | **20/20** | ✅ (4 failures found after the first fix round were fixed, then all suites rerun) |
| LLM path with a mocked LLM (`test_llm_paths.py`) | 7/7 | 7/7 | ✅ (compiler.py unchanged) |
| Night 0 replay in-process (parser and hand-compiled) | 7/7, 7/7 | 7/7, 7/7 | ✅ |
| Night 0 over real HTTP (uvicorn, `night0_http.py`) | – | 7/7 | ✅ |
| API startup (Procfile command): `/health` 200 `{"status":"ok"}`, `/docs` 200, `[1]` gives 400 MALFORMED_JSON | – | pass | ✅ |
| `py_compile` of app and tests | – | pass | ✅ |

## 4. Remaining risks

* **The real LLM path is untested** (no key here). The request shape (`claude-opus-5-5`, `output_config.effort`, cached system prompt) is valid for the pinned `anthropic==2.19.0`; I checked that `output_config` is accepted by the SDK signature. Mocked tests show the wiring falls back to the parser on error, invalid JSON or a slow response (over 3 s). An LLM result that names an undefined fact is accepted and reads as missing, which is spec-correct.
* **Only the LLM path is non-deterministic.** If the LLM finishes after the 3 s budget, the parser's rule is used for that request, but the LLM's later result is cached. The same text in a later RULES_UPDATE could then compile differently. This matters only if the two disagree.
* **The parser is still pattern-based.** It now passes 41 hand-written phrasings plus the 44 existing ones. Wording it has never seen can still be misread or rejected, and one rejected rule turns the whole ruleset into a 422 (kept on purpose, see §2).
* **Spec ambiguities:** whether a NONE reason is listed next to a fraud reason when both rules have the winning decision (we drop NONE unless it is the only reason); whether duplicate reason codes are kept (we keep one); `X is null` (literal `eq null`, never true, chosen).
* **State is in memory with one worker.** A restart during the 48 h window loses open nights (SESSION_START is never resent). Keep a single always-on instance.
* **Deployment is not verified here.** Only a local uvicorn run with the Procfile command was tested.

## 5. Submission checklist

```bash
pip install -r requirements.txt                    # install
sh run_tests.sh                                    # all suites (about 15 s; no key needed)
uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1 --timeout-keep-alive 75   # start (same as Procfile)
curl -s localhost:8080/health                      # verify: {"status":"ok"}
python -I tests/hidden/night0_http.py http://127.0.0.1:8080   # verify: night0 over HTTP: 7/7
# optional, for the deployed URL:
python -I tests/hidden/night0_http.py https://<your-service>
# package (from the folder above ByteCityHacka), leaving caches and venvs out:
zip -r NightWatch_final.zip ByteCityHacka -x '*/__pycache__/*' '*/.pytest_cache/*' '*/venv/*' '*/.git/*'
```
