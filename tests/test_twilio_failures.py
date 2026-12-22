"""Twilio refusing a call or a text must not raise into the live conversation."""
from app import server


class Boom:
    class calls:
        @staticmethod
        def create(**k): raise RuntimeError("refused")

    messages = calls


def test_failures_become_status_text(monkeypatch):
    monkeypatch.setattr(server, "_twilio", lambda: Boom)
    monkeypatch.setenv("TWILIO_NUMBER", "+15550001")
    monkeypatch.setenv("AIRLINE_NUMBER", "+15550002")
    monkeypatch.setenv("OUTBOUND_ALLOWLIST", "+15550002")
    monkeypatch.setattr(server, "MISSIONS", {})
    monkeypatch.setattr(server, "CALLS_PER_NUMBER", {})
    trip = {"origin": "FRA", "destination": "JFK", "carrier": "GTB"}
    assert server.start_mission({"trip": trip, "findings": "[]", "booking_ref": ""}, "CA1").startswith("failed")
    assert server.MISSIONS == {}
    assert "failed" in server.send_sms("+15550003", {"trip": trip, "findings": "[]"})
