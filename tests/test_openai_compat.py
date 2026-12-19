import json

import httpx

from app.agent import Conversation, openai_compat_llm


class _Resp:
    def __init__(self, msg):
        self._msg = msg
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": self._msg}]}


def test_tool_round_trip(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test")
    sent = []
    replies = [
        {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "assess_flight_rights",
            "arguments": json.dumps({"origin": "FRA", "destination": "JFK", "carrier": "LH",
                                     "delay_hours": 5, "cause": "technical"})}}]},
        {"content": "You are owed 600 euros."},
    ]

    def fake_post(url, json=None, timeout=None, headers=None):
        sent.append(json)
        return _Resp(replies[len(sent) - 1])

    monkeypatch.setattr(httpx, "post", fake_post)
    convo = Conversation("advocate", openai_compat_llm())
    assert convo.turn("Lufthansa FRA to JFK, five hours late") == "You are owed 600 euros."
    second = sent[1]["messages"]
    assert second[0]["role"] == "system"
    assert any(m["role"] == "assistant" and m.get("tool_calls") for m in second)
    assert any(m["role"] == "tool" and m["tool_call_id"] == "c1" for m in second)
    assert sent[0]["tools"][0]["type"] == "function"


def test_rate_limit_falls_back_to_second_model(monkeypatch):
    import httpx
    from app import agent
    monkeypatch.setenv("LLM_API_KEY", "x")
    seen = []

    class R:
        def __init__(self, code, msg=None):
            self.status_code, self._msg, self.text = code, msg, "try again in 0s"
        def json(self):
            return {"choices": [{"message": self._msg}]}

    def fake_post(url, json, timeout, headers):
        seen.append(json["model"])
        return R(429) if len(seen) == 1 else R(200, {"content": "hi"})

    monkeypatch.setattr(httpx, "post", fake_post)
    out = agent.openai_compat_llm("big")("sys", [{"role": "user", "content": "hello"}], [])
    assert seen == ["big", "openai/gpt-oss-20b"]
    assert "hi" in str(out)
