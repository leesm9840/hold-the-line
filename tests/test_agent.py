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


def test_boss_knows_truth_but_has_no_tools():
    c = Conversation("boss", lambda s, m, t: {"content": [{"type": "text", "text": "voucher?"}]})
    assert "600 EUR" in c.system and c.tools == []
