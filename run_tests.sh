#!/bin/sh
# Runs every test. No API key needed (rules compile with the built-in parser).
set -e
cd "$(dirname "$0")"
python tests/replay_night0.py problem_set/Night_Watch_Night_0.json | grep -E "ok=|MISMATCH"
python tests/replay_night0.py problem_set/Night_Watch_Night_0.json --fake | grep -E "ok=|MISMATCH"
python tests/edge_cases.py | tail -1
python tests/test_suite.py | tail -1
python tests/parser_cases.py
python tests/parser_cases2.py
python tests/ordering_http.py | tail -1
# Independent hidden suites (spec-derived expectations)
python -I tests/hidden/test_hidden.py | tail -1
python -I tests/hidden/test_parser_hidden.py | tail -1
python -I tests/hidden/test_parser_sweep2.py | tail -1
python -I tests/hidden/test_llm_paths.py | tail -1
