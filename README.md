# Hold the Line (working title)

Two entries for the Twilio Voice AI Hackathon (deadline 2027-01-25 17:00 PT = 2027-01-26 10:00 KST).

| Track | Entry | One line |
|---|---|---|
| 1 Voice AI Agent | Hold the Line | Call it from the gate. It works out what the law says you are owed, calls the airline for you, waits on hold, makes the case with the citation, then patches you in. |
| 2 Voice-First NPC | [Refund Boss](https://github.com/leesm9840/refund-boss) (separate repo and submission) | A phone game: three airline agents who only pay up when you quote the right rule and amount. |

## Design rule
The language model never produces an amount or an eligibility decision. `engine/rules.py` does,
deterministically, with the legal source attached. The model collects facts, calls the tool, and speaks.

## Engine coverage (v0)
- US DOT automatic refunds (14 CFR 260.2): 3 h domestic / 6 h international, cancellations, accepted alternatives
- EU 261/2004: scope (Art. 3), notice exemptions (Art. 5), amounts and 50% reduction (Art. 7), 3-hour delay rule (CJEU Sturgeon)
- UK retained 261/2004: GBP 220/350/520, UK scope incl. EU and UK carriers inbound
- Canada APPR (SOR/2019-150): large/small carrier tiers, within-control requirement, denied boarding
- EU 2026/2202 (published 2 Oct 2026, in force 22 Oct 2026, applies 12 months later): flights from 22 Oct 2027
  keep the unchanged 250/400/600 EUR amounts but carry a caveat that the new claim rules are not modelled yet
- Not yet: care/assistance, baggage

## Responsible calling
- Outbound AI calls go only to (a) the caller who asked for a callback and (b) demo lines we own.
  The FCC treats AI-generated voices as "artificial" under the TCPA, so consent is required.
- Every call opens with "this is an AI assistant".

## Call flow (Track 1)
```
passenger ──calls──▶ /voice/advocate ──ConversationRelay──▶ advocate (engine via tool)
                                         │ passenger says yes
                                         ▼
                     agent ──calls──▶ airline line (demo: /voice/gatebound)
                                         │ phone menu → press_keys → sendDigits
                                         │ hold music  → wait_on_hold (silent)
                                         │ human (Margo) → states claim with citation
                                         ▼ connect_passenger → end + handoffData
                     /relay/done ──▶ both calls join one Conference; SMS summary to passenger
```
The demo airline is ours (Gatebound Airways, fictional), so judges can run the whole flow with one phone call.

## Accuracy benchmark

Result (2026-12-19, claude-haiku-5-5, 200 seeded cases): **model alone 43.5%, model + engine 97.0%**
(strict single-answer scoring: 36.5% vs 83.5%). The most common error of the model alone: saying
compensation is owed when nothing is (43 of 200). Running the benchmark also surfaced three engine
bugs, fixed before the final run (EU Art. 8 refund missing; US refund kept after accepting a rebooking;
amounts in different currencies compared as raw numbers).

`python -m eval.benchmark --n 200` asks the same 200 seeded passenger cases two ways:
the model alone, and the model with the engine as a tool. Ground truth is the engine.
`--dry-run` checks the pipeline without a model.
Answers come back through a forced `final_answer` tool, so nothing is parsed from prose.
Limit: the grounded arm is scored against the same engine it reads, so it measures whether the model
reports the engine faithfully; whether the engine itself is right rests on the hand-written tests in
`tests/test_rules.py`, each tied to an article of the regulation.

## Try it without a phone line
`python -m app.simulate` (you type as the passenger) or `python -m app.simulate --auto`: the whole flow in text,
including the airline leg (menu, hold, Margo). Needs ANTHROPIC_API_KEY.

## Browser calling
`/call` lets anyone call the agent from a browser (Twilio Voice SDK, outgoing only, rate-limited).
The live board is at `/board`. Deployment steps: DEPLOY.md.

## Run
```
pip install -r requirements.txt
python -m pytest -q
# environment: ANTHROPIC_API_KEY, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_NUMBER,
#              AIRLINE_NUMBER, OUTBOUND_ALLOWLIST, PUBLIC_HOST
uvicorn app.server:app --port 8000
```
Voice webhooks: Hold the Line number → `https://HOST/voice/advocate`, Gatebound number → `https://HOST/voice/gatebound`,
Refund Boss number → `https://HOST/voice/boss`. Webhooks and the WebSocket check `X-Twilio-Signature`.

## Data
Airport coordinates: OurAirports (public domain).
