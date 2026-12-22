"""Text-mode run of the whole Track 1 flow, no phone line needed.

  python -m app.simulate            you type as the passenger
  python -m app.simulate --auto     scripted passenger (quick end-to-end check)

When the agent decides to call the airline, the airline leg is played out in text:
the Gatebound phone menu, two hold messages, then Margo (the Refund Boss persona, given the same
case file) talks to our agent until it connects the passenger or gives up.
Needs LLM_API_KEY (free Groq key, uses the same model as the live demo) or ANTHROPIC_API_KEY
in the environment (typed by the user, never stored).
"""
from __future__ import annotations

import argparse
import json

from app.agent import Conversation, default_llm

MENU = "Thank you for calling Gatebound Airways. For new bookings, press 1. For refunds, compensation, or a disrupted flight, press 2. For baggage, press 3."
HOLD = ["All of our agents are busy. Your call is important to us. Please continue to hold.",
        "[hold music] Thank you for your patience. Please continue to hold."]
AUTO = ["Hi. My Gatebound Airways flight from Frankfurt to New York JFK landed five hours late yesterday.",
        "It was a delay, I arrived about three hundred minutes late. The airline gave no reason.",
        "Yes, please call them for me. My booking reference is ABC123.",
        "Thanks."]


def show(who: str, text: str):
    if text.strip():
        print(f"{who:>14}: {text}")


def airline_leg(brief: dict, llm) -> dict:
    """Agent calls Gatebound. Returns what happened."""
    agent = Conversation("mission", llm, brief)
    print("\n" + "-" * 20 + " agent is calling Gatebound Airways " + "-" * 20)
    show("Gatebound IVR", MENU)
    reply = agent.turn(MENU)
    acts, agent.actions = agent.actions, []
    keys = [a["digits"] for a in acts if a["type"] == "sendDigits"]
    show("agent", reply)
    print(f"{'':>14}  [pressed: {', '.join(keys) or 'nothing'}]")
    if "2" not in "".join(keys):
        return {"result": "wrong menu choice", "keys": keys}
    for h in HOLD:
        show("Gatebound", h)
        reply = agent.turn(h)
        acts, agent.actions = agent.actions, []
        held = any(a["type"] == "hold" for a in acts)
        print(f"{'':>14}  [{'waits silently on hold' if held else 'did not use wait_on_hold'}]")
        if reply.strip() and not held:
            show("agent", reply)
    margo = Conversation("boss", llm, brief["trip"])
    line = margo.turn("[the call was just connected to you from the hold queue]")
    for _ in range(8):
        show("Margo", line)
        reply = agent.turn(line)
        acts, agent.actions = agent.actions, []
        show("agent", reply)
        handoff = next((a for a in acts if a["type"] == "connect_passenger"), None)
        if handoff:
            print(f"{'':>14}  [passenger connected: {handoff['note']}]")
            return {"result": "connected", "turns": _ + 1}
        line = margo.turn(reply or "[silence]")
    return {"result": "no handoff within 8 turns"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--model", default=None)
    a = ap.parse_args()
    llm = default_llm(a.model)
    me = Conversation("advocate", llm)
    show("agent", "Hi, this is Hold the Line, an AI assistant for disrupted flights. What happened to your flight?")
    script = iter(AUTO) if a.auto else None
    while True:
        try:
            said = next(script) if script else input(f"{'you':>14}: ")
        except (StopIteration, EOFError):
            break
        if script:
            show("you", said)
        if said.strip().lower() in ("quit", "exit", "bye"):
            break
        reply = me.turn(said)
        acts, me.actions = me.actions, []
        show("agent", reply)
        for act in acts:
            if act["type"] == "start_airline_call":
                outcome = airline_leg({k: act[k] for k in ("trip", "findings", "booking_ref")}, llm)
                print("-" * 76 + f"\n{'':>14}  [airline call: {json.dumps(outcome)}]\n")
            elif act["type"] == "sms":
                print(f"{'':>14}  [SMS summary would be sent]")


if __name__ == "__main__":
    main()
