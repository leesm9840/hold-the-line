"""End-to-end call flow with a scripted model and a fake Twilio client (no network, no keys).

Passenger calls -> advocate assesses -> passenger agrees -> agent phones the demo airline ->
phone menu (press 2) -> hold (silent) -> Margo answers -> agent connects passenger -> conference.
"""
import json
import os

os.environ["VALIDATE_SIGNATURE"] = "0"
os.environ["PUBLIC_HOST"] = "test.example"
os.environ["AIRLINE_NUMBER"] = "+15550000001"
os.environ["OUTBOUND_ALLOWLIST"] = "+15550000001"
os.environ["TWILIO_NUMBER"] = "+15550000002"

from fastapi.testclient import TestClient  # noqa: E402

import app.server as server  # noqa: E402


def tool(name, **inp):
    return {"content": [{"type": "tool_use", "id": f"t_{name}", "name": name, "input": inp}]}


def say(text):
    return {"content": [{"type": "text", "text": text}]}


class Script:
    """Model stand-in: returns canned responses in order, per conversation."""
    def __init__(self, steps):
        self.steps = list(steps)

    def __call__(self, system, messages, tools):
        return self.steps.pop(0)


class FakeTwilio:
    def __init__(self):
        self.created, self.updated, self.sms = [], [], []
        outer = self

        class Calls:
            def create(self, **kw):
                outer.created.append(kw)

            def __call__(self, sid):
                class One:
                    def update(self, **kw):
                        outer.updated.append((sid, kw))
                return One()

        class Messages:
            def create(self, **kw):
                outer.sms.append(kw)

                class M:
                    sid = "SM1"
                return M()
        self.calls, self.messages = Calls(), Messages()


def test_full_flow(monkeypatch):
    fake = FakeTwilio()
    monkeypatch.setattr(server, "_twilio", lambda: fake)
    scripts = iter([
        Script([  # advocate
            tool("assess_flight_rights", origin="FRA", destination="JFK", carrier="LH", event="delay",
                 arrival_delay_min=300),
            say("You are owed six hundred euros under EU261. Shall I call Lufthansa for you?"),
            tool("start_airline_call", caller_agreed=True, booking_ref="ABC123"),
            say("Calling them now. Stay on the line."),
        ]),
        Script([  # mission (agent calling the airline)
            tool("press_keys", digits="2"), say(""),
            tool("wait_on_hold"), say(""),
            say("Hi, I am an AI assistant calling for a passenger, booking ABC123. Under EU261 article 7 "
                "the passenger is owed six hundred euros."),
            tool("connect_passenger", note_for_passenger="Margo from Gatebound is on the line."),
            say("The passenger is joining now."),
        ]),
    ])
    monkeypatch.setattr(server, "LLM_FACTORY", lambda: next(scripts))
    client = TestClient(server.app)

    with client.websocket_connect("/ws/advocate") as ws:
        ws.send_text(json.dumps({"type": "setup", "from": "+821000000000", "callSid": "CApassenger"}))
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "My Lufthansa flight FRA to JFK was five hours late",
                                 "last": True}))
        first = json.loads(ws.receive_text())
        assert first["type"] == "text" and "six hundred" in first["token"]
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Yes please call them", "last": True}))
        second = json.loads(ws.receive_text())
        assert second["type"] == "text"

    assert len(fake.created) == 1 and fake.created[0]["to"] == "+15550000001"
    mid = next(iter(server.MISSIONS))
    assert server.MISSIONS[mid]["passenger_call"] == "CApassenger"

    twiml = client.post(f"/voice/mission/{mid}").text
    assert "ConversationRelay" in twiml and f"/relay/done/{mid}" in twiml

    with client.websocket_connect(f"/ws/mission?mid={mid}") as ws:
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "For refunds or compensation press 2.", "last": True}))
        assert json.loads(ws.receive_text()) == {"type": "sendDigits", "digits": "2"}
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Your call is important to us. Please hold.", "last": True}))
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Gatebound, this is Margo.", "last": True}))
        msg = json.loads(ws.receive_text())   # nothing was said during hold, so the next message is the claim
        assert msg["type"] == "text" and "AI assistant" in msg["token"]
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Okay, I can look at that.", "last": True}))
        assert json.loads(ws.receive_text())["type"] == "text"
        end = json.loads(ws.receive_text())
        assert end["type"] == "end" and json.loads(end["handoffData"])["reason"] == "connect_passenger"

    done = client.post(f"/relay/done/{mid}", data={"HandoffData": end["handoffData"]}).text
    assert f"htl-{mid}" in done and "<Conference" in done
    assert fake.updated and fake.updated[0][0] == "CApassenger"


def test_outbound_blocked_when_not_allowlisted(monkeypatch):
    monkeypatch.setenv("AIRLINE_NUMBER", "+15559999999")
    result = server.start_mission({"trip": {}, "findings": "[]", "booking_ref": ""}, "CA1")
    assert result.startswith("blocked")


def test_no_airline_call_without_consent_or_entitlement():
    from app.agent import Conversation
    convo = Conversation("advocate", Script([]))
    out = json.loads(convo._tool({"name": "start_airline_call", "input": {"caller_agreed": False}}))
    assert out["ok"] is False
    out = json.loads(convo._tool({"name": "start_airline_call", "input": {"caller_agreed": True}}))
    assert out["ok"] is False and "Nothing owed" in out["reason"]
    assert convo.actions == []


def test_gatebound_menu_and_hold():
    client = TestClient(server.app)
    assert "press 2" in client.post("/voice/gatebound").text
    assert "hold" in client.post("/voice/gatebound/menu", data={"Digits": "2"}).text
    held = client.post("/voice/gatebound/hold?n=0").text
    assert "<Play>" in held and "n=1" in held
    final = client.post(f"/voice/gatebound/hold?n={server.HOLD_ROUNDS}").text
    assert "/ws/boss" in final


def test_summary_sms_text():
    findings = json.dumps([{"regime": "EU261", "kind": "compensation", "amount": 600.0, "currency": "EUR",
                            "sources": ["Reg. 261/2004 Art. 7(1)(c)"]}])
    text = server.summary_text({"origin": "FRA", "destination": "JFK", "carrier": "LH"}, findings)
    assert "600 EUR" in text and "Not legal advice" in text


def test_board_records_phases_in_order(monkeypatch):
    from app import board
    board.EVENTS.clear()
    test_full_flow(monkeypatch)
    phases = [e["phase"] for e in board.EVENTS if e["kind"] == "phase"]
    assert phases == ["menu", "hold", "human", "connected", "connected"]  # last one: conference bridged
    assert any(e["kind"] == "engine" and e["findings"] for e in board.EVENTS)
    assert all("+8210" not in json.dumps(e) for e in board.EVENTS)  # numbers are masked


def test_board_token(monkeypatch):
    monkeypatch.setenv("BOARD_TOKEN", "s3cret")
    client = TestClient(server.app)
    assert client.get("/board").status_code == 403
    assert "live call board" in client.get("/board?k=s3cret").text


def test_browser_call_routes(monkeypatch):
    client = TestClient(server.app)
    assert "/ws/boss" in client.post("/voice/client", data={"line": "boss"}).text
    assert "/ws/advocate" in client.post("/voice/client", data={"line": "evil"}).text
    assert "Call the passenger agent" in client.get("/call").text
    assert client.get("/healthz").json()["ok"] is True
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC" + "0" * 32)
    monkeypatch.setenv("TWILIO_API_KEY", "SK" + "0" * 32)
    monkeypatch.setenv("TWILIO_API_SECRET", "x" * 32)
    monkeypatch.setenv("TWIML_APP_SID", "AP" + "0" * 32)
    monkeypatch.setenv("MAX_TOKENS_PER_HOUR", "2")
    server.TOKENS_PER_IP.clear()
    assert client.get("/token").status_code == 200
    assert client.get("/token").status_code == 200
    assert client.get("/token").status_code == 429


def test_no_sms_to_browser_callers():
    assert server.send_sms("client:web-1234", {}).startswith("no phone number")
