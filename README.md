# Hold the Line (working title)

Two entries for the Twilio Voice AI Hackathon (deadline 2027-01-25 17:00 PT = 2027-01-26 10:00 KST).

| Track | Entry | One line |
|---|---|---|
| 1 Voice AI Agent | Hold the Line | Call it from the gate. It works out what the law says you are owed, calls the airline for you, waits on hold, makes the case with the citation, then patches you in. |
| 2 Voice-First NPC | Refund Boss | Margo from Gatebound Airways (fictional) only pays up when you quote the right rule and the right amount. A game that teaches passenger rights. |

## Design rule
The language model never produces an amount or an eligibility decision. `engine/rules.py` does,
deterministically, with the legal source attached. The model collects facts, calls the tool, and speaks.

## Engine coverage (v0)
- US DOT automatic refunds (14 CFR 260.2): 3 h domestic / 6 h international, cancellations, accepted alternatives
- EU 261/2004: scope (Art. 3), notice exemptions (Art. 5), amounts and 50% reduction (Art. 7), 3-hour delay rule (CJEU Sturgeon)
- UK retained 261/2004: GBP 220/350/520, UK scope incl. EU and UK carriers inbound
- Canada APPR (SOR/2019-150): large/small carrier tiers, within-control requirement, denied boarding
- Not yet: EU 2026/2202 amendments (application date to verify in the Official Journal), care/assistance, baggage

## Responsible calling
- Outbound AI calls go only to (a) the caller who asked for a callback and (b) demo lines we own.
  The FCC treats AI-generated voices as "artificial" under the TCPA, so consent is required.
- Every call opens with "this is an AI assistant".

## Run
```
pip install fastapi uvicorn anthropic pytest
python -m pytest -q
ANTHROPIC_API_KEY=... PUBLIC_HOST=your.host uvicorn app.server:app
```
Point the Twilio number's Voice webhook to `https://HOST/voice/advocate` or `/voice/boss`.

## Data
Airport coordinates: OurAirports (public domain).
