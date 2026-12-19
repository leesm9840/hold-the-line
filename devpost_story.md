## Inspiration

A cancelled flight at 11 p.m. is the worst moment to read regulations. Most travellers never learn that a 4-hour delay from Frankfurt can be worth €600, or that a US airline must refund a cancelled ticket even if it offers a voucher. Airlines know this, and their phone lines are built for waiting.

We wanted the opposite: one phone call, from the gate, that knows the rules better than the agent on the other end.

## What it does

**Hold the Line** is a voice agent you call from any phone.

1. You tell it your flight: route, airline, what happened, how late you arrived.
2. A **deterministic rules engine** works out what you are owed under **US DOT (14 CFR 260)**, **EU261**, **UK261** and **Canada APPR**: refund, compensation amount, or nothing. The LLM never invents an amount; it can only read back what the engine returns, with the article that applies.
3. It then calls the airline's line for you, navigates the phone menu, **waits on hold**, states your claim with the exact rule, and **patches you in** when a human agent picks up.
4. You get an SMS summary: what you are owed, the citation, and what the agent said.

For the demo, the airline is **Gatebound Airways**, a fictional carrier run by our second agent, *Margo*, a tough refund desk supervisor. Margo only gives in when the referee agrees the claim is correct, so you can hear the agent win or lose on the merits.

## How we built it

- **Twilio ConversationRelay** for real-time speech in and out over a WebSocket, with `sendDigits` for phone menus.
- **Python + FastAPI** server that returns TwiML and runs the WebSocket loop.
- **Rules engine** in plain Python: great-circle distance from 4,000+ airports (OurAirports data), regime scope (departure country, carrier region), delay thresholds, the 50% reduction for re-routing, and refund deadlines.
- **An LLM** as the conversation model (Claude Haiku in our accuracy benchmark; the live demo runs Llama 3.3 70B on Groq so it costs nothing to keep up), with the same two tools: `assess_flight_rights` (calls the engine) and `check_claim` (the referee used by Margo).
- Unit tests for every regime and edge case.

## Challenges we ran into

- **Letting the LLM talk without letting it decide.** We measured it: on 200 seeded passenger cases, the model (Claude Haiku) alone named the right remedy **43.5%** of the time; with our engine as a tool, **97.0%**. Its most common mistake alone was promising compensation when nothing is owed. So every number now comes from a tool call.
- **The benchmark caught our own bugs.** It exposed three engine mistakes (a missing EU Art. 8 refund, a US refund kept after the passenger accepted a rebooking, and comparing CAD with EUR as raw numbers). We fixed them before the final run.
- **Regime overlap.** A flight can fall under two regimes at once (London to Toronto on a UK carrier). The engine returns all that apply, sorted by value, and the agent explains the choice.
- **Consent.** Automated AI voice calls are regulated in the US, so the agent only calls the person who asked for help and our own demo line, and says it is an AI at the start of every call.

## Accomplishments that we're proud of

- The amounts are reproducible: the same flight always gets the same answer and the same citation.
- A second agent that pushes back makes the demo honest: you can hear what happens when the claim is weak.

## What we learned

Passenger-rights rules are short but full of edge cases: distance bands, carrier nationality, "extraordinary circumstances", and different refund clocks for cards and cash.

## What's next for Hold the Line

- More regimes (Brazil ANAC, India DGCA, Türkiye SHY).
- End-to-end call simulation: synthetic callers phoning the live agent, scored the same way as the benchmark.
- Letters and claim forms generated from the same result, for when the phone call is not enough.

> Status: work in progress. Sections will be updated as the build is finished.
