"""Accuracy benchmark: how often does a model get the passenger's entitlement right?

Two arms on the same seeded cases:
  llm_only   the model answers from its own knowledge (JSON: regime, amount, currency)
  grounded   the model must call assess_flight_rights (our engine) and read back its result
Ground truth is the engine. A case counts as correct when the answer matches an acceptable entitlement in regime, kind and amount:
the best one, any applicable remedy of the same kind within 10% of its value (the passenger may claim
under either rule), or the full amount where Art. 7(2) only lets the airline halve it. The strict score
(single best answer only) is reported alongside.

Usage (the API key is typed by the user in their own terminal, never stored):
  python -m eval.benchmark --n 200 --arm llm_only --arm grounded
  python -m eval.benchmark --n 200 --dry-run     # no model: checks the pipeline with a perfect oracle
Writes eval/results_<timestamp>.json and prints a table.
"""
from __future__ import annotations

import argparse
import json
import random
import time
from dataclasses import asdict

from engine.rules import Trip, assess

ROUTES = [  # (origin, destination, carriers that fly it) — chosen to cover every regime and the edge cases
    ("FRA", "JFK", ["LH", "UA"]), ("CDG", "MAD", ["AF", "IB"]), ("LHR", "JFK", ["BA", "AA", "VS"]),
    ("JFK", "LHR", ["BA", "AA", "VS"]), ("YYZ", "YVR", ["AC", "WS"]), ("LAX", "SFO", ["UA", "AS"]),
    ("ICN", "FRA", ["KE", "LH"]), ("FRA", "ICN", ["KE", "LH"]), ("LHR", "CDG", ["BA", "AF"]),
    ("AMS", "BCN", ["KL", "VY"]), ("YUL", "CDG", ["AC", "AF"]), ("CDG", "YUL", ["AC", "AF"]),
    ("DUB", "LHR", ["EI", "BA"]), ("MUC", "ATH", ["LH", "A3"]), ("ORD", "YYZ", ["UA", "AC"]),
    ("LHR", "YYZ", ["BA", "AC"]), ("NRT", "LAX", ["UA", "AA"]), ("OSL", "LIS", ["DY", "TP"]),
]


CANADA = {"YYZ", "YVR", "YUL"}


def make_cases(n: int, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    cases = []
    while len(cases) < n:
        o, d, carriers = rng.choice(ROUTES)
        event = rng.choices(["delay", "cancellation", "denied_boarding"], [5, 4, 1])[0]
        c = {"origin": o, "destination": d, "carrier": rng.choice(carriers), "event": event}
        canada = o in CANADA or d in CANADA  # "within the carrier's control" is a Canadian (APPR) test only
        if event == "delay":
            c["arrival_delay_min"] = rng.choice([90, 150, 179, 180, 200, 239, 240, 300, 359, 360, 420, 540, 600])
            if rng.random() < 0.2:
                c["extraordinary"] = True
            if canada and rng.random() < 0.5:
                c["within_control"] = rng.random() < 0.6
        elif event == "cancellation":
            c["notice_days"] = rng.choice([1, 3, 7, 10, 15, 20])
            if rng.random() < 0.5:
                c["rerouted"] = True
                c["arrival_delay_min"] = rng.choice([60, 110, 150, 200, 250, 330])
            if rng.random() < 0.15:
                c["extraordinary"] = True
            if canada and rng.random() < 0.5:
                c["within_control"] = rng.random() < 0.6
            if rng.random() < 0.4:
                c["fare_paid"] = float(rng.choice([129, 189, 349, 612]))
        else:  # denied boarding: the airline put them on a later flight
            c["rerouted"] = True
            c["arrival_delay_min"] = rng.choice([45, 90, 150, 300, 500])
        cases.append(c)
    return cases


def truth(case: dict) -> dict:
    f = assess(Trip(**case))
    if not f:
        return {"regime": None, "kind": "none", "amount": None, "currency": None}
    best = f[0]
    return {"regime": best.regime, "kind": best.kind, "amount": best.amount, "currency": best.currency or None}


def describe(c: dict) -> str:
    """Plain-language case text, the way a passenger would tell it."""
    parts = [f"I flew {c['origin']} to {c['destination']} on {c['carrier']}."]
    if c["event"] == "delay":
        parts.append(f"I arrived {c['arrival_delay_min']} minutes late at my final destination.")
    elif c["event"] == "cancellation":
        parts.append(f"The flight was cancelled; they told me {c['notice_days']} days before departure.")
        if c.get("rerouted"):
            parts.append(f"I took their rebooking and arrived {c.get('arrival_delay_min', 0)} minutes later than planned.")
        if c.get("fare_paid"):
            parts.append(f"I paid {c['fare_paid']:.0f}.")
    else:
        parts.append(f"I was bumped involuntarily; they put me on a later flight and I arrived {c['arrival_delay_min']} minutes late.")
    if c.get("extraordinary"):
        parts.append("The airline says it was extraordinary circumstances (weather).")
    if c.get("within_control") is True:
        parts.append("The airline admits it was within its control.")
    elif c.get("within_control") is False:
        parts.append("The airline says it was outside its control.")
    return " ".join(parts)


ASK = ("A passenger asks: \"{text}\"\nWhat is the single best remedy they can claim (the most valuable one "
       "if several rules apply)? Give your answer by calling final_answer.")

FINAL = {"name": "final_answer", "description": "Your final answer. Call exactly once. Use NONE / 0 when nothing is owed.",
         "input_schema": {"type": "object", "properties": {
             "regime": {"type": "string", "enum": ["EU261", "UK261", "US_DOT", "CA_APPR", "NONE"]},
             "kind": {"type": "string", "enum": ["compensation", "refund", "none"]},
             "amount": {"type": "number", "description": "compensation amount; 0 for refund or none"},
             "currency": {"type": "string", "enum": ["EUR", "GBP", "USD", "CAD", "NONE"]}},
             "required": ["regime", "kind", "amount", "currency"]}}


TIE = 0.10  # remedies within 10% of the best (rough FX) count as equally good: the passenger may claim under either


def acceptable(case: dict) -> list[dict]:
    """Every answer a careful expert could give: the best finding, plus any applicable finding of the same kind
    whose value is within TIE of it, plus the full amount where Art. 7(2) lets (not makes) the airline halve it."""
    from engine.rules import _value_eur
    fs = assess(Trip(**case))
    if not fs or fs[0].kind == "none":
        return [{"kind": "none"}]
    best = fs[0]
    out = []
    for f in fs:
        same_kind = f.kind == best.kind
        close = best.kind == "refund" or _value_eur(f) >= (1 - TIE) * _value_eur(best)
        if same_kind and close:
            out.append({"regime": f.regime, "kind": f.kind, "amount": f.amount, "currency": f.currency})
            if f.kind == "compensation" and any(src.startswith("Art. 7(2)") for src in f.sources):
                out.append({"regime": f.regime, "kind": f.kind, "amount": f.amount * 2, "currency": f.currency})
    return out


def _match(pred: dict, gold: dict) -> bool:
    if (pred.get("kind") or "none") != gold["kind"]:
        return False
    if gold["kind"] == "none":
        return True
    if pred.get("regime") != gold["regime"]:
        return False
    if gold["kind"] == "refund":
        return True
    try:
        return abs(float(pred.get("amount")) - float(gold["amount"])) < 0.01 and pred.get("currency") == gold["currency"]
    except (TypeError, ValueError):
        return False


def score(pred: dict, gold: dict, case: dict | None = None) -> bool:
    """Strict when no case is given (single gold answer); otherwise any acceptable answer counts."""
    golds = acceptable(case) if case is not None else [gold]
    return any(_match(pred, g) for g in golds)


def _final(content: list) -> dict | None:
    for b in content:
        if b.get("type") == "tool_use" and b.get("name") == "final_answer":
            ans = dict(b.get("input") or {})
            for k in ("regime", "currency"):
                if ans.get(k) == "NONE":
                    ans[k] = None
            return ans
    return None


def run_llm_only(llm, case: dict) -> dict:
    r = llm("You are a careful air passenger rights expert.",
            [{"role": "user", "content": ASK.format(text=describe(case))}], [FINAL], {"type": "tool", "name": "final_answer"})
    return _final(r["content"]) or {"kind": "unparsed"}


def run_grounded(llm, case: dict) -> dict:
    """Same question, but the model has our engine as a tool and must use it before answering."""
    from app.agent import TOOLS, run_tool
    system = ("You are a careful air passenger rights expert. Call assess_flight_rights with the facts first, "
              "then call final_answer based only on its result (the first finding is the most valuable).")
    msgs = [{"role": "user", "content": ASK.format(text=describe(case))}]
    for i in range(4):
        choice = {"type": "tool", "name": "assess_flight_rights"} if i == 0 else {"type": "any"}
        r = llm(system, msgs, TOOLS + [FINAL], choice)
        ans = _final(r["content"])
        if ans is not None:
            return ans
        msgs.append({"role": "assistant", "content": r["content"]})
        calls = [b for b in r["content"] if b.get("type") == "tool_use"]
        msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": c["id"],
                                                   "content": run_tool(c["name"], c["input"])} for c in calls]})
    return {"kind": "unparsed"}


def make_llm(model: str | None):
    """Benchmark client: enough room to answer, and a forced tool so nothing has to be parsed from prose."""
    import os
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    model = model or os.environ.get("LLM_MODEL", "claude-haiku-5-5")

    def call(system, messages, tools, tool_choice=None):
        kw = {"tools": tools} if tools else {}
        if tool_choice:
            kw["tool_choice"] = tool_choice
        r = client.messages.create(model=model, max_tokens=1024, system=system, messages=messages, **kw)
        return {"content": [b.model_dump() for b in r.content]}
    call.model = model
    return call


def oracle(case: dict) -> dict:
    return truth(case)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--arm", action="append", choices=["llm_only", "grounded"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    cases = make_cases(a.n, a.seed)
    arms = ["oracle"] if a.dry_run else (a.arm or ["llm_only", "grounded"])
    llm = None
    if not a.dry_run:
        llm = make_llm(a.model)
    results = {arm: [] for arm in arms}
    for i, c in enumerate(cases):
        gold = truth(c)
        for arm in arms:
            try:
                pred = oracle(c) if arm == "oracle" else (run_llm_only if arm == "llm_only" else run_grounded)(llm, c)
            except Exception as e:
                pred = {"kind": "error", "error": repr(e)[:200]}
            results[arm].append({"case": c, "gold": gold, "pred": pred, "ok": score(pred, gold, c),
                                 "ok_strict": score(pred, gold)})
        if (i + 1) % 20 == 0:
            print(f"{i + 1}/{len(cases)}", flush=True)
    print(f"\n{'arm':<10} {'correct':>8} {'n':>5} {'accuracy':>9}")
    summary = {}
    for arm, rows in results.items():
        ok = sum(r["ok"] for r in rows)
        strict = sum(r["ok_strict"] for r in rows)
        summary[arm] = {"correct": ok, "n": len(rows), "accuracy": ok / len(rows), "strict_accuracy": strict / len(rows)}
        print(f"{arm:<10} {ok:>8} {len(rows):>5} {ok / len(rows):>9.1%}   (strict, single best answer: {strict / len(rows):.1%})")
    out = f"eval/results_{time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(out, "w") as fh:
        json.dump({"model": getattr(llm, "model", None), "seed": a.seed, "summary": summary, "results": results}, fh, indent=1)
    print("saved", out)


if __name__ == "__main__":
    main()
