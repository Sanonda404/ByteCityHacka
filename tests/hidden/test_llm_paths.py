"""LLM-path behaviour with a mocked LLM (no network, no real key). Checks the fallback wiring in
app/compiler.py: what the service does when the LLM is slow, fails, returns bad JSON, or invents a fact.
Run: python -I tests/hidden/test_llm_paths.py"""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import logging; logging.disable(logging.CRITICAL)
from app import compiler
GOOD = 'If the amount is 1000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.'
BAD = 'zzzz qqqq wibble'
fails = 0
def check(name, got, exp):
    global fails
    ok = got == exp; fails += not ok
    print("ok  " if ok else "FAIL", name, "" if ok else f"got {got!r} exp {exp!r}")
def reset(): compiler._cache.clear(); compiler._llm_tasks.clear()
async def run(text, llm, soft=0.3, hard=0.6):
    reset(); compiler._llm_compile = llm
    compiler.SOFT_BUDGET, compiler.HARD_BUDGET = soft, hard
    os.environ["ANTHROPIC_API_KEY"] = "test-not-a-real-key"
    loop = asyncio.get_running_loop()
    try: return await compiler.compile_text(text, loop.time())
    except Exception as e: return type(e).__name__
async def main():
    parser_rule = compiler._fallback(GOOD)
    llm_rule = {"when": {"fact": "event.amount", "op": "gte", "value": 1000}, "decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False, "stop": False}
    async def ok(t): return llm_rule
    async def boom(t): raise compiler.CompileError("llm failed: invalid json")
    async def slow(t): await asyncio.sleep(5); return llm_rule
    async def invent(t): return compiler._validate({"when": {"fact": "f.risk_score", "op": "gt", "value": 80}, "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "stop": True})
    check("LLM ok -> LLM result", await run(GOOD, ok), llm_rule)
    check("LLM error/invalid JSON -> parser result", await run(GOOD, boom), parser_rule)
    check("LLM slower than soft budget -> parser result", await run(GOOD, slow), parser_rule)
    check("parser fails + LLM fails -> CompileError (422)", await run(BAD, boom), "CompileError")
    check("parser fails + LLM too slow -> timeout (422)", await run(BAD, slow), "TimeoutError")
    r = await run(BAD, invent)
    check("LLM invents an undefined fact -> accepted, reads as missing at runtime", r["when"]["fact"], "f.risk_score")
    os.environ.pop("ANTHROPIC_API_KEY", None); reset()
    check("no key -> parser only", await compiler.compile_text(GOOD, asyncio.get_running_loop().time()), parser_rule)
    print("failures:", fails)
asyncio.run(main())
