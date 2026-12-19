import json
from app.agent import Conversation, run_tool


def test_run_tool_amount_from_engine():
    out = json.loads(run_tool("assess_flight_rights", {"origin": "FRA", "destination": "JFK", "carrier": "LH",
                                                       "event": "delay", "arrival_delay_min": 300, "bogus": 1}))
    assert "600 EUR" in out["summary"]


def test_unknown_airport_is_a_question_not_a_crash():
    out = json.loads(run_tool("assess_flight_rights", {"origin": "ZZZ", "destination": "JFK", "carrier": "LH", "event": "delay"}))
    assert "error" in out


def test_tool_loop_with_fake_model():
    calls = []

    def fake(system, messages, tools):
        calls.append(messages[-1])
        if len(calls) == 1:
            return {"content": [{"type": "tool_use", "id": "t1", "name": "assess_flight_rights",
                                 "input": {"origin": "YYZ", "destination": "YVR", "carrier": "AC", "event": "delay",
                                           "arrival_delay_min": 420, "within_control": True}}]}
        result = json.loads(messages[-1]["content"][0]["content"])
        return {"content": [{"type": "text", "text": result["summary"]}]}

    c = Conversation("advocate", fake)
    assert "700 CAD" in c.turn("Air Canada Toronto to Vancouver, seven hours late, crew shortage")


CASE = {"origin": "FRA", "destination": "JFK", "carrier": "LH", "event": "delay", "arrival_delay_min": 300}


def test_boss_prompt_hides_the_answer():
    c = Conversation("boss", lambda s, m, t: {"content": [{"type": "text", "text": "voucher?"}]}, CASE)
    assert "600" not in c.system and c.tools[0]["name"] == "check_claim"


def test_referee_verdicts():
    from app.agent import check_claim
    assert check_claim(CASE, "EU261", 600, "EUR")["verdict"] == "correct"
    assert check_claim(CASE, "eu 261", 600)["verdict"] == "correct"
    assert check_claim(CASE, "EU261")["verdict"] == "partial"
    assert check_claim(CASE, "EU261", 400)["verdict"] == "wrong_amount"
    assert check_claim(CASE, "EU261", 600, "USD")["verdict"] == "partial"
    assert check_claim(CASE, "APPR", 400)["verdict"] == "wrong_rule"
    # US DOT covers FRA-JFK but a 5 h delay on an international trip is under the 6 h line
    assert check_claim(CASE, "US DOT", asks_refund=True)["verdict"] == "nothing_owed"


def test_boss_concedes_only_through_referee():
    seen = []

    def fake(system, messages, tools):
        if len(seen) == 0:
            seen.append(1)
            return {"content": [{"type": "tool_use", "id": "c1", "name": "check_claim",
                                 "input": {"regime": "EU261", "amount": 600, "currency": "EUR"}}]}
        verdict = json.loads(messages[-1]["content"][0]["content"])["verdict"]
        return {"content": [{"type": "text", "text": "Fine. Six hundred euros." if verdict == "correct" else "Voucher."}]}

    c = Conversation("boss", fake, CASE)
    assert c.turn("Under EU261 you owe me six hundred euros.") == "Fine. Six hundred euros."


def test_every_scenario_is_winnable():
    from app.agent import SCENARIOS, check_claim
    from engine.rules import Trip, assess
    for case in SCENARIOS:
        wins = []
        for f in assess(Trip(**case)):
            if f.kind == "compensation" and f.amount:
                wins.append(check_claim(case, f.regime.replace("CA_", ""), f.amount, f.currency)["verdict"])
            if f.kind == "refund":
                wins.append(check_claim(case, f.regime.replace("_", " "), asks_refund=True)["verdict"])
        assert "correct" in wins, case


def test_stage_directions_are_not_spoken():
    from app.agent import spoken
    assert spoken("(Continuing to hold…)") == ""
    assert spoken("Hello [smiles] there (pause).") == "Hello there ."
