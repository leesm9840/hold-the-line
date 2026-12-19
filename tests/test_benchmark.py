"""The benchmark harness itself: answers come back through final_answer, the grounded arm uses the engine."""
import json

from eval.benchmark import make_cases, run_grounded, run_llm_only, score, truth


def fake_grounded(system, messages, tools, tool_choice=None):
    last = messages[-1]["content"]
    if isinstance(last, str):  # first turn: call the engine with the facts of the case under test
        return {"content": [{"type": "tool_use", "id": "a", "name": "assess_flight_rights", "input": CASE}]}
    findings = json.loads(last[0]["content"])["findings"]
    best = findings[0] if findings else None
    ans = {"regime": best["regime"] if best else "NONE", "kind": best["kind"] if best else "none",
           "amount": best["amount"] or 0 if best else 0, "currency": (best["currency"] or "NONE") if best else "NONE"}
    return {"content": [{"type": "tool_use", "id": "f", "name": "final_answer", "input": ans}]}


def test_grounded_arm_reaches_engine_answer():
    global CASE
    cases = make_cases(60)
    ok = 0
    for c in cases:
        CASE = c
        ok += score(run_grounded(fake_grounded, c), truth(c))
    assert ok == len(cases)


def test_llm_only_reads_final_answer_and_none():
    def fake(system, messages, tools, tool_choice=None):
        assert tool_choice == {"type": "tool", "name": "final_answer"}
        return {"content": [{"type": "tool_use", "id": "f", "name": "final_answer",
                             "input": {"regime": "NONE", "kind": "none", "amount": 0, "currency": "NONE"}}]}
    pred = run_llm_only(fake, make_cases(1)[0])
    assert pred["regime"] is None and pred["kind"] == "none"


def test_missing_facts_do_not_crash():
    from app.agent import run_tool
    out = json.loads(run_tool("assess_flight_rights", {"origin": "FRA"}))
    assert out["error"] == "missing facts" and "event" in out["missing"]


def test_equivalent_answers_accepted():
    from eval.benchmark import acceptable
    # Dublin -> London on BA: EU261 (departs EU) and UK261 (arrives UK on UK carrier) both apply, ~same value
    case = {"origin": "DUB", "destination": "LHR", "carrier": "BA", "event": "delay", "arrival_delay_min": 420}
    regimes = {g["regime"] for g in acceptable(case)}
    assert regimes == {"EU261", "UK261"}
    assert score({"regime": "EU261", "kind": "compensation", "amount": 250, "currency": "EUR"}, truth(case), case)
    assert not score({"regime": "EU261", "kind": "compensation", "amount": 400, "currency": "EUR"}, truth(case), case)
