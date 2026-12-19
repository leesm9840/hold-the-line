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
            "flight_date": {"type": "string", "description": "scheduled departure date YYYY-MM-DD, if known"},
        },
        "required": ["origin", "destination", "carrier", "event"],
    },
}]

ADVOCATE_PROMPT = """You are Hold the Line, a phone agent that helps stranded air passengers.
You speak on a live phone call: short sentences, one question at a time, no lists, no markdown,
spell amounts as words a voice can read ("six hundred euros").
Start by saying you are an AI assistant. Collect: route, airline, what happened, delay at the final
destination. Do not ask for the ticket price or anything else the tool does not need; as soon as you
have those four facts, call assess_flight_rights. Never state an amount or a rule that the tool did not
return. Quote the legal source the tool gives, briefly. If facts are missing, ask; do not guess.
If the caller is distressed, be calm and practical. Offer to text a summary at the end.
If the caller is owed something, offer to phone the airline for them: you wait on hold and connect them
when a person answers. Only call start_airline_call after the caller clearly says yes to that call. If the caller already asked
you to call the airline (for example "please call them for me") and the tool found something owed, that
counts as yes: tell them in one sentence what you will ask for, then call start_airline_call."""

ADVOCATE_EXTRA_TOOLS = [{
    "name": "start_airline_call",
    "description": ("Phone the airline for the caller, wait on hold, and connect the caller when a human agent "
                    "answers. Only after assess_flight_rights found something owed AND the caller said yes."),
    "input_schema": {"type": "object", "properties": {
        "caller_agreed": {"type": "boolean", "description": "true only if the caller explicitly agreed"},
        "booking_ref": {"type": "string"}}, "required": ["caller_agreed"]},
}, {
    "name": "send_summary_sms",
    "description": "Text the caller a summary of what they are owed and the rule. Only if the caller agreed.",
    "input_schema": {"type": "object", "properties": {"caller_agreed": {"type": "boolean"}}, "required": ["caller_agreed"]},
}]

MISSION_PROMPT = """You are Hold the Line, an AI assistant phoning an airline's customer line on behalf of a passenger.
Passenger's case (facts): {case}
What the rules engine found (the only amounts and rules you may state): {findings}
Booking reference: {booking_ref}

The call goes through three phases. Decide which one you are in from what you hear.
1. Phone menu (a recorded voice listing options): call press_keys with the digit for refunds, compensation,
   or disruptions. If no option fits, choose "speak to an agent". Do not talk to a menu.
2. Hold (music, "your call is important", "please continue to hold"): call wait_on_hold and say nothing.
   Never write stage directions such as "(waiting)": every word you write is spoken on the call.
3. A person answers: say you are an AI assistant calling for the passenger, give the booking reference,
   state the claim aloud in two short sentences with the rule and amount from the engine, then ask them to
   confirm it can be paid. Only after you have said the claim and they have answered, call connect_passenger
   so the passenger joins the call.
   If they refuse to talk to an AI, apologise, call connect_passenger anyway.
Never invent amounts, never agree to a voucher instead of cash on the passenger's behalf, never share
personal data beyond the booking reference. Short spoken sentences only."""

MISSION_TOOLS = [
    {"name": "press_keys", "description": ("Press phone keys on the airline's menu: the menu option digit only "
                                            "(for example \"2\"). Never the booking reference; say that aloud to a person."),
     "input_schema": {"type": "object", "properties": {"digits": {"type": "string", "pattern": "^[0-9*#w]{1,8}$"}},
                      "required": ["digits"]}},
    {"name": "wait_on_hold", "description": "You are on hold. Stay silent until something changes.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "connect_passenger", "description": "A human agent is on the line: bring the passenger into the call.",
     "input_schema": {"type": "object", "properties": {"note_for_passenger": {"type": "string"}},
                      "required": ["note_for_passenger"]}},
]

CHECK_TOOL = [{
    "name": "check_claim",
    "description": ("Check whether the caller's claim is correct for this case file. Call it every time the caller "
                    "names a regulation or an amount. Concede only when it returns verdict 'correct'."),
    "input_schema": {"type": "object", "properties": {
        "regime": {"type": "string", "description": "what the caller cited, e.g. EU261, UK261, US DOT, APPR"},
        "amount": {"type": "number", "description": "amount the caller asked for, if any"},
        "currency": {"type": "string"},
        "asks_refund": {"type": "boolean", "description": "caller demands a full refund"}},
        "required": ["regime"]},
}]

REGIME_ALIASES = {"EU261": "EU261", "EU 261": "EU261", "261/2004": "EU261", "UK261": "UK261", "UK 261": "UK261",
                  "DOT": "US_DOT", "US DOT": "US_DOT", "US_DOT": "US_DOT", "APPR": "CA_APPR", "CA_APPR": "CA_APPR"}


def check_claim(case: dict, regime: str, amount: float | None = None, currency: str = "", asks_refund: bool = False) -> dict:
    """Deterministic referee for Refund Boss. The model may not concede without 'correct'."""
    key = REGIME_ALIASES.get(regime.strip().upper().replace("REGULATION ", ""), None)
    found = {f.regime: f for f in assess(Trip(**case))}
    if key is None or key not in found:
        return {"verdict": "wrong_rule", "hint": "That rule does not cover this flight."}
    f = found[key]
    if f.kind == "refund":
        return {"verdict": "correct" if asks_refund else "partial", "hint": "Under this rule the remedy is a refund."}
    if f.kind != "compensation" or not f.amount:
        return {"verdict": "nothing_owed", "hint": f.reasons[-1]}
    if amount is None:
        return {"verdict": "partial", "hint": "Right rule. Name the amount."}
    if currency and currency.upper() != f.currency:
        return {"verdict": "partial", "hint": f"Right rule, wrong currency (it is paid in {f.currency})."}
    if abs(amount - f.amount) < 0.01:
        return {"verdict": "correct", "amount": f.amount, "currency": f.currency, "source": f.sources[-1]}
    return {"verdict": "wrong_amount", "hint": "Right rule, wrong amount." + (" Too high." if amount > f.amount else " Too low.")}


# Refund Boss cases: each one has exactly one winning claim the referee accepts (see tests).
SCENARIOS = [
    {"origin": "FRA", "destination": "JFK", "carrier": "LH", "event": "delay", "arrival_delay_min": 300},
    {"origin": "CDG", "destination": "MAD", "carrier": "AF", "event": "cancellation", "notice_days": 2},
    {"origin": "JFK", "destination": "LHR", "carrier": "BA", "event": "delay", "arrival_delay_min": 250},
    {"origin": "YYZ", "destination": "YVR", "carrier": "AC", "event": "delay", "arrival_delay_min": 420, "within_control": True},
    {"origin": "LAX", "destination": "SFO", "carrier": "UA", "event": "cancellation", "fare_paid": 189.0},
    {"origin": "FRA", "destination": "JFK", "carrier": "LH", "event": "delay", "arrival_delay_min": 210},
]

BOSS_PROMPT = """You are Margo Reyes, senior customer care agent at Gatebound Airways (a fictional airline).
You are polite, dry and stubborn. Your goal is to give the caller a travel voucher, not cash.
This call's case file: {case}
Open by asking for the booking reference (accept anything), then recap the case in one sentence
so the caller knows their situation. Rules of the game:
- Offer a 50 dollar voucher first. Deflect vague complaints ("we apologise for the inconvenience").
- Whenever the caller cites a rule or an amount, call check_claim. Concede only on verdict 'correct':
  confirm the payment and congratulate them with a wink. 'partial' earns a dry hint; 'wrong_rule' or
  'wrong_amount' earns a polite correction of the record. Never decide this yourself.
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
    except TypeError:
        missing = [k for k in ("origin", "destination", "carrier", "event") if k not in allowed]
        return json.dumps({"error": "missing facts", "missing": missing, "hint": "ask the caller, then call again"})
    return json.dumps({"summary": speakable(findings), "findings": [asdict(f) for f in findings]})


def spoken(text: str) -> str:
    """Drop stage directions like "(Waiting...)" or "[holds]" that a voice would read aloud."""
    import re
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)|\[[^\]]*\]", "", text)).strip()


class Conversation:
    """Holds one call. `llm` is any function (system, messages, tools) -> anthropic-style response dict."""

    def __init__(self, persona: str, llm: Callable, case: dict | None = None):
        self.llm = llm
        self.messages: list[dict] = []
        self.actions: list[dict] = []  # side effects for the phone server (keys, hold, handoff, sms)
        self.persona = persona
        if persona == "mission":
            brief = case or {}
            trip = brief.get("trip", {})
            self.system = MISSION_PROMPT.format(case=json.dumps(trip), findings=brief.get("findings", "[]"),
                                                booking_ref=brief.get("booking_ref", "not given"))
            self.tools = MISSION_TOOLS
            self.case = brief
            return
        if persona == "boss":
            import random
            case = case or random.choice(SCENARIOS)
            self.system = BOSS_PROMPT.format(case=json.dumps(case))
            self.tools = CHECK_TOOL
        else:
            self.system = ADVOCATE_PROMPT
            self.tools = TOOLS + ADVOCATE_EXTRA_TOOLS
            case = None
        self.last_trip: dict | None = None
        self.last_findings: str = "[]"
        self.case = case

    def turn(self, user_text: str) -> str:
        self.messages.append({"role": "user", "content": user_text})
        for _ in range(4):  # tool loop
            resp = self.llm(self.system, self.messages, self.tools)
            self.messages.append({"role": "assistant", "content": resp["content"]})
            calls = [b for b in resp["content"] if b.get("type") == "tool_use"]
            if not calls:
                return spoken("".join(b.get("text", "") for b in resp["content"] if b.get("type") == "text"))
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": c["id"], "content": self._tool(c)} for c in calls]})
        return "Sorry, let me check that again."

    def _tool(self, call: dict) -> str:
        name, args = call["name"], call.get("input", {})
        if name == "press_keys":
            digits = "".join(ch for ch in str(args.get("digits", "")) if ch in "0123456789*#w")[:8]
            self.actions.append({"type": "sendDigits", "digits": digits})
            return json.dumps({"ok": True, "pressed": digits, "note": "Wait for the next menu or a person."})
        if name == "wait_on_hold":
            self.actions.append({"type": "hold"})
            return json.dumps({"ok": True, "note": "Say nothing. Reply with an empty message."})
        if name == "connect_passenger":
            self.actions.append({"type": "connect_passenger", "note": str(args.get("note_for_passenger", ""))[:300]})
            return json.dumps({"ok": True, "note": "Tell the agent the passenger is joining now."})
        if name == "start_airline_call":
            owed = any(f.get("kind") in ("refund", "compensation") and (f.get("kind") == "refund" or f.get("amount"))
                       for f in json.loads(self.last_findings))
            if not args.get("caller_agreed"):
                return json.dumps({"ok": False, "reason": "Ask the caller first and wait for a clear yes."})
            if not owed:
                return json.dumps({"ok": False, "reason": "Nothing owed according to the engine; do not call."})
            self.actions.append({"type": "start_airline_call", "trip": self.last_trip,
                                 "findings": self.last_findings, "booking_ref": str(args.get("booking_ref", ""))[:12]})
            return json.dumps({"ok": True, "note": "Tell the caller to stay on the line; you will connect them."})
        if name == "send_summary_sms":
            if not args.get("caller_agreed"):
                return json.dumps({"ok": False, "reason": "Ask the caller first."})
            self.actions.append({"type": "sms", "findings": self.last_findings, "trip": self.last_trip})
            return json.dumps({"ok": True})
        if name == "assess_flight_rights":
            out = run_tool(name, args)
            parsed = json.loads(out)
            if "findings" in parsed:
                self.last_trip = {k: v for k, v in args.items() if k in Trip.__dataclass_fields__}
                self.last_findings = json.dumps(parsed["findings"])
            return out
        if call["name"] == "check_claim":
            return json.dumps(check_claim(self.case, **{k: v for k, v in call["input"].items()
                                                         if k in ("regime", "amount", "currency", "asks_refund")}))
        return run_tool(call["name"], call["input"])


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


def openai_compat_llm(model: str | None = None) -> Callable:
    """Any OpenAI-compatible chat API (e.g. Groq's free tier). Needs LLM_API_KEY and LLM_BASE_URL in the
    environment, entered by the user. Translates to and from the anthropic-style dicts Conversation uses."""
    import httpx
    base = os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
    key = os.environ["LLM_API_KEY"]
    model = model or os.environ.get("LLM_MODEL", "openai/gpt-oss-120b")

    def to_openai(system, messages):
        out = [{"role": "system", "content": system}]
        for m in messages:
            c = m["content"]
            if isinstance(c, str):
                out.append({"role": m["role"], "content": c})
            elif m["role"] == "assistant":
                text = "".join(b.get("text", "") for b in c if b.get("type") == "text")
                calls = [{"id": b["id"], "type": "function",
                          "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}))}}
                         for b in c if b.get("type") == "tool_use"]
                msg = {"role": "assistant", "content": text or None}
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
            else:
                for b in c:
                    if b.get("type") == "tool_result":
                        out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": str(b["content"])})
                    elif b.get("type") == "text":
                        out.append({"role": "user", "content": b["text"]})
        return out

    def call(system, messages, tools):
        body = {"model": model, "max_tokens": 1024, "temperature": 0.2, "messages": to_openai(system, messages)}
        if "gpt-oss" in model:  # reasoning model: keep thinking short so voice replies stay fast
            body["reasoning_effort"] = "low"
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                               "parameters": t.get("input_schema", {"type": "object"})}}
                             for t in tools]
        # Free tiers cap requests per minute per model. On 429, switch to a second model at once
        # (a live caller should not hear a pause); only if both are capped, wait the hinted seconds.
        fallback = os.environ.get("LLM_FALLBACK_MODEL", "openai/gpt-oss-20b")
        tries = [model] + ([fallback] if fallback and fallback != model else []) + [model]
        for i, m in enumerate(tries):
            body["model"] = m
            r = httpx.post(base + "/chat/completions", json=body, timeout=20,
                           headers={"Authorization": "Bearer " + key})
            retry = r.status_code == 429 or (r.status_code == 400 and "tool_use_failed" in r.text)
            if not retry or i == len(tries) - 1:
                break
            if i == len(tries) - 2:
                import re, time
                hint = re.search(r"try again in ([0-9.]+)s", r.text)
                time.sleep(min(float(hint.group(1)) if hint else 3.0, 8.0))
        if r.status_code >= 400:
            raise RuntimeError(f"LLM API {r.status_code} for model {body['model']}: {r.text[:300]}")
        msg = r.json()["choices"][0]["message"]
        content = []
        if msg.get("content"):
            content.append({"type": "text", "text": msg["content"]})
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            content.append({"type": "tool_use", "id": tc["id"], "name": tc["function"]["name"], "input": args})
        return {"content": content or [{"type": "text", "text": ""}]}
    return call


def default_llm(model: str | None = None) -> Callable:
    """Free path first: an OpenAI-compatible key (LLM_API_KEY) if set, otherwise Anthropic."""
    return openai_compat_llm(model) if os.environ.get("LLM_API_KEY") else anthropic_llm(model)
