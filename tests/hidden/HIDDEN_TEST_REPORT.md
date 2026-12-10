# Night Watch: independent hidden test report

Build tested: `BYTECITY_NIGHT_WATCH_FINAL.zip` (project files), run in-process (FastAPI ASGI) with **no `ANTHROPIC_API_KEY`**, so every English rule went through `app/fallback_parser.py`.
I wrote the expectations from the two PDFs and Night 0 only. I did not use the app's output to derive them. Production code was not changed. The patch below was applied to a separate copy and verified there.

Run: `sh tests/hidden/run_hidden.sh` (about 2 s). Raw results: `tests/hidden/results.json`, `tests/hidden/parser_results.json`.

## Summary

| Suite | Checks | Pass | Fail | Ambiguous |
|---|---|---|---|---|
| Runtime (`test_hidden.py`): facts, features, engine, ledger, validation, ordering, idempotency, isolation, concurrency, parser end-to-end, Night 0 replay | 171 | 168 | 3 (all parser) | 0 |
| Parser compile (`test_parser_hidden.py`): English to rule, compared with hand-written rules | 21 | 4 | 15 | 2 |
| Existing suite (`run_tests.sh`) | all | all | 0 | – |

**Verdict:** the engine, ledger, pipeline, ordering and validation held up against every adversarial case I wrote. **The weak point is the built-in English parser.** With no API key, it silently mistranslates or rejects common phrasings for fields that hidden nights are likely to use.

## What passed (no bugs found)

* **Built-ins:** `amount_pct` with avg 0 and floor; `txn.hour` across midnight; `geo_is_home` (case-sensitive, missing on CARD_TXN); `first_seen_days` on the Dhaka calendar at 00:30 (a UTC trap); `mins_since_beneficiary_add` (floor, latest add, same customer only); `account.balance` after holds.
* **Features:** inclusive window edges (exactly 10:00 counts, 10:01 doesn't); include-current vs exclude-current (`agents_90m`, `card_max_120m` vs `card_max_30m`, `senders_15m` vs `payers_60m`, `out_sum_30m_inc`); DECLINED events stay in history; 400 events stay out; key missing on the current event gives null (`dev_big_60m` on CARD_TXN); `last_memo` is null when the latest transfer has no memo; undefined windows (`failed_logins_15m`) are missing; a feature first read after RULES_UPDATE sees earlier history; disabled-rule facts and `event.*` are not echoed.
* **Engine:** priority ties by codepoint (`R-10` < `R-9`, `Z` < `a`); stop / non-matching stop; HOLD default uses capacity; DECLINE default never freezes; strict types (`True` vs `1`, `"7000"` vs 7000, `in [1,0]` vs boolean); `neq`/`not_in` on missing is false and `not` flips it; `contains_any` with NFC (`café` vs `CAFÉ`), `""` element, empty list; empty all/any; integers above 2^53.
* **Pipeline and ledger:** balance == amount is approved; freeze then ACCOUNT_FROZEN; credit into a frozen account; capacity per Dhaka hour (22:59:59 and 23:00:00 are separate hours), capacity 0, capacity not restored by a verdict; FRAUD/LEGIT/repeat verdicts; INTERNAL LEGIT credits the receiver; FRAUD on an approved or funds-declined transfer marks the payee; verdict on a future seq has no effect.
* **Validation:** array/string/empty body; amount 0, 10.5, 10.0, `true`, `"100"`; seq `true`/`"2"`/2.5; absent `first_seen` key; bad enums (rail, entry_mode, verdict, segment, age_band, lowercase rail); 5 malformed timestamps; missing nested field; null required field; unknown account/session/type; an invalid event doesn't take its seq.
* **Ordering, idempotency, isolation, concurrency:** duplicate after RULES_UPDATE; SESSION_START duplicate and mismatch; out-of-order 4,3,2 wave (ledger and features); gap give-up then STALE_SEQ; duplicate of a buffered event; two sessions with identical ids; 30 concurrent debits (exactly 10 approved, never negative); duplicate 422.

## Prioritized bug list (all in `app/fallback_parser.py`)

Severity assumes the deployment has **no API key**, or that the LLM is slower than 3 s and the parser result is used. With a working key, the LLM is primary and these mostly don't apply, but that path is still untested.

| # | Sev | Repro text (abridged) | Got | Expected (spec) |
|---|---|---|---|---|
| B1 | High | `...the memo contains any of these, ignoring case: "gift card", "OTP"...` | `unknown.card` (the word *card* inside a quoted value picks the card feature) | `event.memo` (RL §2). Any quoted value containing card/bill/cash-out/etc. hits this |
| B2 | High | `If the bill category is "GAS"` / `the kind of bill` | `unknown.bills` | `event.biller_category` |
| B3 | High | `the sum of earlier transfers ... to payees never paid before in the 90 minutes...` | `counterparty.is_new eq true`: the amount threshold is dropped and the rule fires on every new payee | `f.out_new_sum_90m gte 50000` |
| B4 | High | `...used for 2 or more transfers or MFS cash-outs of at least 10000 Taka in the 60 minutes...` | split on "or" into garbage `any` | `f.dev_big_60m gte 2` |
| B5 | High (422 kills the whole ruleset) | `the memo of this account's latest earlier transfer or MFS cash-out...`, `...customers used this device for logins or transfers...`, `total amount of this customer's transfers and logins...` | ParseError, so 422 | `f.last_out_memo`, `f.dev_people_60m`, `f.cust_amt_60m` |
| B6 | Med | `If the customer's usual city is "Rajshahi"` | `event.geo` (wrong field, silently) | `event.customer.home_geo` |
| B7 | Med | `the device used is "D-ff02"`, `the card used is "K-1"`, `the payee's account is "X-771"`, `the customer's ID is "C-113"` | `unknown.*`, so the rule never matches | `event.device_id`, `event.card_id`, `event.counterparty.account_id`, `event.customer.id` |
| B8 | Med | `the new device from the customer's latest device change is "D-9"` | `f.mins_since_device_change eq "D-9"` | `f.new_device` |
| B9 | Med | `whether the payee is new equals the number 1` (the RL §1.4 example itself) | `eq true`, so it matches | `eq 1`, which never matches |
| B10 | Low | `For elderly customers, if ... then hold it...` | 422 "cannot locate condition" | compiles (wording is free, RL §1.7). Not fixed by the patch |

**Design risk (not a spec violation):** `compile_ruleset` returns 422 for the *whole* ruleset if any one rule fails. Per RL §1.8 the night then runs on the default (or the previous ruleset), so one odd sentence zeroes out every rule in that ruleset. A 422 is never the expected answer anyway. If you'd rather lose only the one rule, you can compile a rule that fails as `{"any": []}` (never matches) and answer ACK. That's a judgment call for you, and the patch doesn't include it.

## Minimal patch (verified on a copy)

`parser_fix.patch` (about 40 changed lines, `app/fallback_parser.py` only):
1. Feature lookup ignores text inside quotes (B1).
2. A boolean fact keeps "the number N" / "the string" as typed (B9).
3. Card, cash-out and bill feature branches require a window, and `out_new_sum_90m` and `dev_big_60m` are checked before the generic branches (B2, B3, B4, B8).
4. New plain-field mappings: usual city, device used, card used, payee account, customer id (B6, B7).
5. `_split_top` doesn't split "transfers or MFS cash-outs" / "logins or transfers" / "transfers and logins" (B4, B5).

Regression on the patched copy: existing `run_tests.sh` all green (Night 0 7/7 twice, 226/226, 16/16, 28/28, ordering 16/16). Hidden runtime 169/171 (only B10 remains). Parser compile 18/21 (B10 plus 2 ambiguous).

Apply from the repo root: `patch -p1 < parser_fix.patch`, or drop in `patched/fallback_parser.py`.

## Specification ambiguities (not counted as failures)

* **Combining several matched non-stop rules** (E13). The spec says reason_codes come "from the matched rules" in order, but it never states the decision rule. The app uses most severe wins (DECLINE > HOLD > APPROVE) with every matched reason in order. That is the reading I'd also choose, and the test passes on it.
* **Duplicate reason codes** when two matched rules share a family: unspecified. Not tested.
* **"first_seen is null" said as a rule** (C15): `eq null` is never true under §1.4. `is_missing` is the faithful reading, but the desk would more likely say "never paid before".
* **"the login succeeded is false"** (C18): unnatural wording, so not counted.

## Incorrect test assumptions found and fixed
* X14: I first expected `f.bills_20m` = 0 on a CARD_TXN, but the feature is keyed by account, so an earlier bill from the same account counts (= 1). Corrected.

## Environment notes
* Not tested: the LLM compiler path, real-network latency, and the deployed host.
