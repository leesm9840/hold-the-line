# Going live (checklist)

Nothing here costs money until step 2. Do steps in order.

## 1. Host (always-on, WebSocket support)
Free: Render web service (render.yaml in this repo, Docker runtime, PORT 7860).
Render's free tier sleeps after 15 min idle and takes ~50 s to wake, longer than Twilio's 15 s webhook timeout,
so .github/workflows/keepalive.yml pings /healthz every 10 minutes to keep it awake.
Paid alternative: Cloud Run or Fly.io with the same Dockerfile.

Set PUBLIC_HOST to the host name only (e.g. `hold-the-line-2v5g.onrender.com`).

## 2. Twilio (after the $25 promo code is redeemed: Billing -> Add more funds -> Redeem promo code)
1. Voice -> Settings -> accept the AI/ML features addendum (needed for ConversationRelay).
2. Three US local numbers (about $1.15 each per month). The airline line needs its own number, because
   Twilio refuses a call whose To and From are the same.
   - Hold the Line   -> Voice webhook POST https://HOST/voice/advocate
   - Gatebound line  -> POST https://HOST/voice/gatebound   (this number = AIRLINE_NUMBER)
   - Refund Boss     -> POST https://refund-boss.onrender.com/voice   (separate service)
3. `scripts/twilio_setup.py` does the webhooks, the TwiML App (Voice URL https://HOST/voice/client) and the
   API key: run it without flags to see the plan, then with `--apply --buy`. It writes `twilio.env` for Render.
   Texts from an unregistered US number may be rejected; the call continues and the summary stays on the board.
4. Secrets on the host (never in the repo): TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_API_KEY,
   TWILIO_API_SECRET, TWIML_APP_SID, TWILIO_NUMBER, AIRLINE_NUMBER, OUTBOUND_ALLOWLIST (= AIRLINE_NUMBER),
   PUBLIC_HOST, BOARD_TOKEN (optional), and ONE model key:
   - free: LLM_API_KEY from console.groq.com (OpenAI-compatible; LLM_BASE_URL and LLM_MODEL have Groq defaults), or
   - ANTHROPIC_API_KEY (paid).

## 3. Smoke test
- GET https://HOST/healthz -> {"ok": true}
- Open https://HOST/call -> "Call the passenger agent" -> describe FRA-JFK LH 5 h late -> say yes
- Watch https://HOST/board : Facts -> Phone menu -> On hold -> Agent -> Connected

## Cost guard
Twilio: ConversationRelay ~$0.07/min plus voice minutes. Rate limits in the server:
MAX_CALLS_PER_HOUR (outbound to the airline line, default 6) and MAX_TOKENS_PER_HOUR per IP (default 20).
Set a usage trigger in Twilio (Monitor -> Usage triggers) so you get an email before the credit runs out.
