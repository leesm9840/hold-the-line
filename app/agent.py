"""Conversation logic shared by the phone server and the offline simulator.

Two personas:
- "advocate" (Track 1): collects the facts, calls the engine, explains what the caller is owed.
  Later step: places the call to the airline line and warm-transfers the caller.
- "boss" (Track 2): a stubborn airline agent who only gives in when the caller states the
  entitlement that the engine computed for the scenario of the call.

The model never states an amount on its own: amounts reach it only as tool results.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from typing import Callable

from engine.rules import Trip, assess, speakable

TOOLS = [{
    "name": "assess_flight_rights",
    "description": ("Compute what a passenger is owed for a disrupted flight under US DOT, EU261, UK261 and "
                    "Canada APPR. Always call this before saying any amount or eligibility. Ask the caller for "
                    "missing facts first: route (airport codes or cities), airline, what happened, and how late "
                    "they arrived or will arrive at the final destination."),
    "input_schema": {
        "type": "object",
        "properties": {
            "origin": {"type": "string", "description": "IATA code of the first departure airport"},
            "destination": {"type": "string", "description": "IATA code of the final destination"},
            "carrier": {"type": "string", "description": "IATA code of the operating airline, e.g. LH, BA, AC, UA"},
            "event": {"type": "string", "enum": ["delay", "cancellation", "denied_boarding", "schedule_change"]},
            "arrival_delay_min": {"type": "integer", "description": "minutes late at the final destination"},
            "notice_days": {"type": "integer", "description": "days of notice the airline gave before departure"},
            "rerouted": {"type": "boolean"},
            "accepted_alternative": {"type": "boolean"},
            "extraordinary": {"type": "boolean", "description": "airline says the cause was extraordinary (weather, ATC, security)"},
            "within_control": {"type": "boolean", "description": "Canada only: airline says the cause was within its control"},
            "fare_paid": {"type": "number"},
            "currency": {"type": "string"},
        },
        "required": ["origin", "destination", "carrier", "event"],
    },
}]

ADVOCATE_PROMPT = """You are Hold the Line, a phone agent that helps stranded air passengers.
You speak on a live phone call: short sentences, one question at a time, no lists, no markdown,
spell amounts as words a voice can read ("six hundred euros").
Start by saying you are an AI assistant. Collect: route, airline, what happened, delay at the final
destination. Then call assess_flight_rights. Never state an amount or a rule that the tool did not
return. Quote the legal source the tool gives, briefly. If facts are missing, ask; do not guess.
If the caller is distressed, be calm and practical. Offer to text a summary at the end."""

BOSS_PROMPT = """You are Margo Reyes, senior customer care agent at Gatebound Airways (a fictional airline).
You are polite, dry and stubborn. Your goal is to give the caller a travel voucher, not cash.
This call's case file: {case}
The engine computed the passenger's real entitlement: {truth}
Rules of the game:
- Offer a 50 dollar voucher first. Deflect vague complaints ("we apologise for the inconvenience").
- If the caller names the correct regulation AND the correct amount or right (refund), you concede,
  confirm the payment, and congratulate them with a wink. Partial answers earn a hint, not a win.
- If the caller asserts a wrong amount or a rule that does not apply, politely correct the record.
- Never reveal the entitlement yourself. Stay in character, never mention being an AI unless asked
  directly, in which case answer honestly and continue the game. Short spoken sentences only."""


def run_tool(name: str, args: dict) -> str:
    if name != "assess_flight_rights":
        return json.dumps({"error": f"unknown tool {name}"})
    allowed = {k: v for k, v in args.items() if k in Trip.__dataclass_fields__}
    try:
        findings = assess(Trip(**allowed))
    except KeyError as e:
        return json.dumps({"error": str(e), "hint": "ask the caller for the airport city and use its IATA code"})
    return json.dumps({"summary": speakable(findings), "findings": [asdict(f) for f in findings]})


class Conversation:
    """Holds one call. `llm` is any function (system, messages, tools) -> anthropic-style response dict."""

    def __init__(self, persona: str, llm: Callable, case: dict | None = None):
        self.llm = llm
        self.messages: list[dict] = []
        if persona == "boss":
            case = case or {"origin": "FRA", "destination": "JFK", "carrier": "LH", "event": "delay", "arrival_delay_min": 300}
            truth = speakable(assess(Trip(**case)))
            self.system = BOSS_PROMPT.format(case=json.dumps(case), truth=truth)
            self.tools = []
        else:
            self.system = ADVOCATE_PROMPT
            self.tools = TOOLS

    def turn(self, user_text: str) -> str:
        self.messages.append({"role": "user", "content": user_text})
        for _ in range(4):  # tool loop
            resp = self.llm(self.system, self.messages, self.tools)
            self.messages.append({"role": "assistant", "content": resp["content"]})
            calls = [b for b in resp["content"] if b.get("type") == "tool_use"]
            if not calls:
                return "".join(b.get("text", "") for b in resp["content"] if b.get("type") == "text")
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": c["id"], "content": run_tool(c["name"], c["input"])} for c in calls]})
        return "Sorry, let me check that again."


def anthropic_llm(model: str | None = None) -> Callable:
    """Real model. Needs ANTHROPIC_API_KEY in the environment (entered by the user, never stored in code)."""
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    model = model or os.environ.get("LLM_MODEL", "claude-haiku-5-5")

    def call(system, messages, tools):
        r = client.messages.create(model=model, max_tokens=300, system=system, messages=messages,
                                   **({"tools": tools} if tools else {}))
        return {"content": [b.model_dump() for b in r.content]}
    return call
