# Going live (checklist)

Nothing here costs money until step 2. Do steps in order.

## 1. Host (always-on, WebSocket support)
Option A, free: Hugging Face Space (Docker SDK). Port 7860 is already set in the Dockerfile.
Free Spaces sleep after 48 h without traffic, so keep it warm during judging (2027-02-04 to 02-16).
Option B, paid (~a few USD/month): Fly.io or Render paid tier. Same Dockerfile; set PORT if needed.

Set PUBLIC_HOST to the host name only (e.g. `user-hold-the-line.hf.space`).

## 2. Twilio (after the $25 promo code is redeemed: Billing -> Add more funds -> Redeem promo code)
1. Voice -> Settings -> accept the AI/ML features addendum (needed for ConversationRelay).
2. Buy one US local number (~$1.15/month). Use it for all three lines via the browser page, or buy more:
   - Hold the Line   -> Voice webhook POST https://HOST/voice/advocate
   - Gatebound line  -> POST https://HOST/voice/gatebound   (this number = AIRLINE_NUMBER)
   - Refund Boss     -> POST https://HOST/voice/boss
3. Browser calling: create an API key (SK...) and a TwiML App with Voice URL https://HOST/voice/client.
4. Secrets on the host (never in the repo): TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_API_KEY,
   TWILIO_API_SECRET, TWIML_APP_SID, TWILIO_NUMBER, AIRLINE_NUMBER, OUTBOUND_ALLOWLIST (= AIRLINE_NUMBER),
   ANTHROPIC_API_KEY, PUBLIC_HOST, BOARD_TOKEN (optional).

## 3. Smoke test
- GET https://HOST/healthz -> {"ok": true}
- Open https://HOST/call -> "Call the passenger agent" -> describe FRA-JFK LH 5 h late -> say yes
- Watch https://HOST/board : Facts -> Phone menu -> On hold -> Agent -> Connected

## Cost guard
Twilio: ConversationRelay ~$0.07/min plus voice minutes. Rate limits in the server:
MAX_CALLS_PER_HOUR (outbound to the airline line, default 6) and MAX_TOKENS_PER_HOUR per IP (default 20).
Set a usage trigger in Twilio (Monitor -> Usage triggers) so you get an email before the credit runs out.
