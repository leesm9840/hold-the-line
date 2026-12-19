"""Text simulator runs the whole flow end to end with a rule-following fake model."""
import app.simulate as sim


def fake_llm():
    state = {"mission_human": 0}

    def call(system, messages, tools, tool_choice=None):
        last = messages[-1]["content"]
        text = last if isinstance(last, str) else ""
        tool_result = not isinstance(last, str)
        if system.startswith("You are Hold the Line, an AI assistant phoning"):
            if tool_result:
                return {"content": [{"type": "text", "text": ""}]}
            if text.startswith("Thank you for calling"):
                return {"content": [{"type": "tool_use", "id": "k", "name": "press_keys", "input": {"digits": "2"}}]}
            if "hold" in text.lower():
                return {"content": [{"type": "tool_use", "id": "h", "name": "wait_on_hold", "input": {}}]}
            state["mission_human"] += 1
            if state["mission_human"] == 1:
                return {"content": [{"type": "text", "text": "I'm an AI assistant calling for a passenger, booking ABC123."}]}
            return {"content": [{"type": "tool_use", "id": "c", "name": "connect_passenger",
                                 "input": {"note_for_passenger": "Margo is on the line."}}]}
        if system.startswith("You are Margo"):
            return {"content": [{"type": "text", "text": "Gatebound, Margo speaking."}]}
        # advocate
        if tool_result:
            return {"content": [{"type": "text", "text": "You are owed six hundred euros. Shall I call them?"}]}
        if "Frankfurt" in text:
            return {"content": [{"type": "tool_use", "id": "a", "name": "assess_flight_rights", "input": {
                "origin": "FRA", "destination": "JFK", "carrier": "LH", "event": "delay", "arrival_delay_min": 300}}]}
        if "call them" in text:
            return {"content": [{"type": "tool_use", "id": "s", "name": "start_airline_call",
                                 "input": {"caller_agreed": True, "booking_ref": "ABC123"}}]}
        return {"content": [{"type": "text", "text": "Okay."}]}
    return call


def test_auto_run_reaches_handoff(monkeypatch, capsys):
    monkeypatch.setattr(sim, "anthropic_llm", lambda model=None: fake_llm())
    monkeypatch.setattr("sys.argv", ["simulate", "--auto"])
    sim.main()
    out = capsys.readouterr().out
    assert "[pressed: 2]" in out and "waits silently on hold" in out
    assert '"result": "connected"' in out
