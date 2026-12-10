#!/bin/sh
# Independent hidden tests (no API key needed). Writes tests/hidden/results.json and parser_results.json.
cd "$(dirname "$0")/../.."
env -u ANTHROPIC_API_KEY python3 -I tests/hidden/test_hidden.py "$@"
python3 -I tests/hidden/test_parser_hidden.py
