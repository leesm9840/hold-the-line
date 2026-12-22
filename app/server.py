"""Phone server for Twilio ConversationRelay.

Inbound
  POST /voice/advocate        passenger calls Hold the Line (Track 1 front door)
  POST /voice/boss            Refund Boss game line (Track 2)
  POST /voice/gatebound       demo airline line: phone menu -> hold -> Margo (the counterparty for Track 1)
Outbound (only to numbers in OUTBOUND_ALLOWLIST: our own demo airline line)
  POST /voice/mission/{id}    TwiML for the agent's call to the airline
  POST /relay/done/{id}       ConversationRelay <Connect action>: agent handed over -> conference
WebSocket
  WS /ws/{persona}            ConversationRelay messages (setup, prompt, dtmf, interrupt, error)

Environment (set by the user, never committed):
  LLM_API_KEY (+ LLM_BASE_URL, LLM_MODEL; free OpenAI-compatible) or ANTHROPIC_API_KEY, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_NUMBER, AIRLINE_NUMBER,
  OUTBOUND_ALLOWLIST (comma separated E.164), PUBLIC_HOST (e.g. abc.ngrok.app), VALIDATE_SIGNATURE=1
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Optional
from xml.sax.saxutils import quoteattr, escape

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from app import board

from app.agent import Conversation, default_llm

app = FastAPI()
log = logging.getLogger("hold-the-line")
HOST = os.environ.get("PUBLIC_HOST", "localhost:8000")
GREETING = {
    "advocate": "Hi, this is Hold the Line, an AI assistant for disrupted flights. What happened to your flight?",
    "boss": "Gatebound Airways customer care, this is Margo. Can I have your booking reference?",
    "mission": "",  # the agent listens first: a menu or a person speaks before it does
}
VOICE = {"advocate": "en-US-Journey-O", "boss": "en-US-Journey-F", "mission": "en-US-Journey-O"}
HOLD_MUSIC = "http://com.twilio.music.classical.s3.amazonaws.com/BusyStrings.mp3"
HOLD_ROUNDS = int(os.environ.get("HOLD_ROUNDS", "2"))

# In-memory state is enough for a single-instance demo server.
MISSIONS: dict[str, dict] = {}       # mission id -> brief, passenger call sid, status
CALLS_PER_NUMBER: dict[str, list[float]] = {}
MAX_CALLS_PER_HOUR = int(os.environ.get("MAX_CALLS_PER_HOUR", "6"))
LLM_FACTORY = default_llm            # tests replace this with a scripted model


# ---------- helpers ----------

def _xml(body: str) -> Response:
    return Response(content=f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>',
                    media_type="text/xml")


def relay(persona: str, query: str = "", action: str = "") -> str:
    url = f"wss://{HOST}/ws/{persona}" + (f"?{query}" if query else "")
    greet = f" welcomeGreeting={quoteattr(GREETING[persona])}" if GREETING[persona] else ""
    act = f" action={quoteattr(action)}" if action else ""
    return (f"<Connect{act}><ConversationRelay url={quoteattr(url)}{greet} ttsProvider=\"Google\" "
            f"voice=\"{VOICE[persona]}\" interruptible=\"true\" dtmfDetection=\"true\" /></Connect>")


def _twilio():
    from twilio.rest import Client
    return Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])


def _allowed_outbound(number: str) -> bool:
    allow = {n.strip() for n in os.environ.get("OUTBOUND_ALLOWLIST", "").split(",") if n.strip()}
    return number in allow


def _rate_ok(number: str) -> bool:
    now = time.time()
    recent = [t for t in CALLS_PER_NUMBER.get(number, []) if now - t < 3600]
    CALLS_PER_NUMBER[number] = recent + [now]
    return len(recent) < MAX_CALLS_PER_HOUR


async def _valid(request: Request) -> bool:
    """X-Twilio-Signature check for webhooks. Off only when VALIDATE_SIGNATURE=0 (local tests)."""
    if os.environ.get("VALIDATE_SIGNATURE", "1") == "0":
        return True
    from twilio.request_validator import RequestValidator
    form = dict(await request.form())
    url = f"https://{HOST}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    return RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(
        url, form, request.headers.get("X-Twilio-Signature", ""))


def _valid_ws(websocket: WebSocket) -> bool:
    if os.environ.get("VALIDATE_SIGNATURE", "1") == "0":
        return True
    from twilio.request_validator import RequestValidator
    url = f"wss://{HOST}{websocket.url.path}" + (f"?{websocket.url.query}" if websocket.url.query else "")
    return RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(
        url, {}, websocket.headers.get("x-twilio-signature", ""))


def summary_text(trip: dict | None, findings_json: str) -> str:
    findings = json.loads(findings_json or "[]")
    route = f"{trip.get('origin')}-{trip.get('destination')} ({trip.get('carrier')})" if trip else "your flight"
    lines = [f"Hold the Line summary for {route}:"]
    for f in findings:
        if f.get("kind") == "compensation" and f.get("amount"):
            lines.append(f"- {f['regime']}: {f['amount']:.0f} {f['currency']} ({f['sources'][-1]})")
        elif f.get("kind") == "refund":
            lines.append(f"- {f['regime']}: refund ({f['sources'][-1]})")
    if len(lines) == 1:
        lines.append("- Nothing owed under the rules we check.")
    lines.append("Not legal advice. Keep your boarding pass and receipts.")
    return "\n".join(lines)[:1500]


def latest_case() -> dict | None:
    """Case file for Margo when our own agent is the one calling the demo airline."""
    live = [m for m in MISSIONS.values() if m["status"] in ("dialing", "on_call")]
    return live[-1]["brief"]["trip"] if live else None


# ---------- webhooks ----------

@app.get("/healthz")
async def healthz():
    return {"ok": True, "missions": len(MISSIONS)}


# ---------- browser calling (judges and testers can call without a phone line) ----------

TOKENS_PER_IP: dict[str, list[float]] = {}


@app.get("/token")
async def token(request: Request):
    """Short-lived Voice SDK token: outgoing calls only, to our own TwiML app."""
    ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0]
    now = time.time()
    recent = [t for t in TOKENS_PER_IP.get(ip, []) if now - t < 3600]
    if len(recent) >= int(os.environ.get("MAX_TOKENS_PER_HOUR", "20")):
        return Response(status_code=429)
    TOKENS_PER_IP[ip] = recent + [now]
    from twilio.jwt.access_token import AccessToken
    from twilio.jwt.access_token.grants import VoiceGrant
    t = AccessToken(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_API_KEY"], os.environ["TWILIO_API_SECRET"],
                    identity="web-" + uuid.uuid4().hex[:8], ttl=600)
    t.add_grant(VoiceGrant(outgoing_application_sid=os.environ["TWIML_APP_SID"], incoming_allow=False))
    return {"token": t.to_jwt()}


@app.post("/voice/client")
async def voice_client(request: Request):
    """TwiML App voice URL: a browser call picks which line it wants via the 'line' parameter."""
    if not await _valid(request):
        return Response(status_code=403)
    line = (await request.form()).get("line", "advocate")
    return _xml(relay(line if line in ("advocate", "boss") else "advocate"))


@app.get("/call")
async def call_page():
    return HTMLResponse(board.CALL_PAGE)


@app.post("/voice/gatebound")
async def gatebound(request: Request):
    """Fictional airline: a real phone menu and hold queue, so the agent's IVR and hold handling is exercised."""
    if not await _valid(request):
        return Response(status_code=403)
    return _xml('<Gather numDigits="1" action="/voice/gatebound/menu" timeout="8">'
                "<Say voice=\"Polly.Joanna\">Thank you for calling Gatebound Airways. For new bookings, press 1. "
                "For refunds, compensation, or a disrupted flight, press 2. For baggage, press 3.</Say></Gather>"
                '<Redirect method="POST">/voice/gatebound</Redirect>')


@app.post("/voice/gatebound/menu")
async def gatebound_menu(request: Request):
    if not await _valid(request):
        return Response(status_code=403)
    digit = (await request.form()).get("Digits", "")
    if digit != "2":
        return _xml("<Say voice=\"Polly.Joanna\">Sorry, that line is closed today.</Say>"
                    '<Redirect method="POST">/voice/gatebound</Redirect>')
    return _xml('<Redirect method="POST">/voice/gatebound/hold?n=0</Redirect>')


@app.post("/voice/gatebound/hold")
async def gatebound_hold(request: Request, n: int = 0):
    if not await _valid(request):
        return Response(status_code=403)
    if n >= HOLD_ROUNDS:
        case = latest_case()
        query = "case=" + uuid.uuid4().hex if case is None else "mission=1"
        return _xml(relay("boss", query))
    return _xml("<Say voice=\"Polly.Joanna\">All of our agents are busy. Your call is important to us. "
                f"Please continue to hold.</Say><Play>{HOLD_MUSIC}</Play>"
                f'<Redirect method="POST">/voice/gatebound/hold?n={n + 1}</Redirect>')


@app.post("/voice/mission/{mid}")
async def mission_twiml(mid: str, request: Request):
    if not await _valid(request) or mid not in MISSIONS:
        return Response(status_code=403)
    MISSIONS[mid]["status"] = "on_call"
    return _xml(relay("mission", f"mid={mid}", action=f"https://{HOST}/relay/done/{mid}"))


@app.post("/relay/done/{mid}")
async def relay_done(mid: str, request: Request):
    """Agent ended its ConversationRelay session with handoffData: put both calls in one conference."""
    if not await _valid(request) or mid not in MISSIONS:
        return Response(status_code=403)
    form = await request.form()
    handoff = json.loads(form.get("HandoffData") or "{}")
    m = MISSIONS[mid]
    if handoff.get("reason") != "connect_passenger":
        m["status"] = "ended"
        return _xml("<Hangup/>")
    m["status"] = "bridged"
    board.emit(m.get("passenger_call") or mid, "phase", phase="connected", note="Passenger joined the airline agent.")
    room = escape(f"htl-{mid}")
    if m.get("passenger_call"):
        note = escape(handoff.get("note", "A person from the airline is on the line."))
        _twilio().calls(m["passenger_call"]).update(
            twiml=f'<Response><Say>{note} Connecting you now.</Say>'
                  f'<Dial><Conference beep="false" endConferenceOnExit="true">{room}</Conference></Dial></Response>')
    return _xml(f'<Dial><Conference beep="false">{room}</Conference></Dial>')


@app.post("/voice/{persona}")  # declared after the fixed /voice/... routes
async def voice(persona: str, request: Request):
    if not await _valid(request):
        return Response(status_code=403)
    if persona not in ("advocate", "boss"):
        return Response(status_code=404)
    return _xml(relay(persona))


@app.get("/board")
async def board_page(k: Optional[str] = None):
    if not board.allowed(k):
        return Response(status_code=403)
    return HTMLResponse(board.PAGE)


@app.get("/board/events")
async def board_events(k: Optional[str] = None):
    if not board.allowed(k):
        return Response(status_code=403)
    return StreamingResponse(board.stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- side effects requested by the model ----------

def start_mission(action: dict, passenger_call: str | None) -> str:
    """Our agent phones the airline line. Only allowlisted numbers (our demo airline) are ever dialled."""
    airline = os.environ.get("AIRLINE_NUMBER", "")
    if not _allowed_outbound(airline):
        return "blocked: airline number is not on the allowlist"
    if not _rate_ok(airline):
        return "blocked: rate limit"
    mid = uuid.uuid4().hex[:12]
    MISSIONS[mid] = {"brief": {k: action[k] for k in ("trip", "findings", "booking_ref")},
                     "passenger_call": passenger_call, "status": "dialing"}
    try:
        _twilio().calls.create(to=airline, from_=os.environ["TWILIO_NUMBER"],
                               url=f"https://{HOST}/voice/mission/{mid}")
    except Exception as e:  # a refused outbound call must not drop the passenger's own call
        log.warning("outbound call failed: %s", type(e).__name__)
        MISSIONS.pop(mid, None)
        return "failed: the airline line could not be reached; apologise and offer the claim details instead"
    board.emit(passenger_call or mid, "mission", note="Calling the airline for you. Stay on the line.")
    return mid


def send_sms(to: str | None, action: dict) -> str:
    if not to or not to.startswith("+"):
        return "no phone number (browser call): summary shown on the board instead"
    try:
        msg = _twilio().messages.create(to=to, from_=os.environ["TWILIO_NUMBER"],
                                        body=summary_text(action.get("trip"), action.get("findings", "[]")))
    except Exception as e:  # unregistered US numbers and unsupported countries reject SMS; keep the call alive
        log.warning("sms failed: %s", type(e).__name__)
        return "text message failed: summary shown on the board instead"
    return msg.sid


# ---------- ConversationRelay WebSocket ----------

@app.websocket("/ws/{persona}")
async def ws(websocket: WebSocket, persona: str):
    if persona not in GREETING or not _valid_ws(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    q = websocket.query_params
    case = None
    if persona == "mission":
        case = MISSIONS.get(q.get("mid", ""), {}).get("brief")
        if case is None:
            await websocket.close(code=1008)
            return
    elif persona == "boss" and q.get("mission"):
        case = latest_case()
    convo = Conversation(persona, LLM_FACTORY(), case)
    caller = {"from": None, "callSid": None}
    tracked = persona in ("advocate", "mission")
    call_id = q.get("mid", "") if persona == "mission" else ""
    state = {"findings": None, "phase": "intake" if persona == "advocate" else None}

    def track(kind: str, **data):
        if tracked:
            board.emit(call_id or caller["callSid"] or "-", kind, **data)

    if persona == "mission":
        track("engine", findings=json.loads(case.get("findings") or "[]"))
    # Turns run one at a time, in order. A model call already in flight cannot be stopped, so
    # cancelling it would let two turns edit the same history; a queue keeps the history consistent.
    queue: asyncio.Queue[str] = asyncio.Queue()

    async def send(obj: dict):
        await websocket.send_text(json.dumps(obj))

    def set_phase(phase: str, note: str = ""):
        if state["phase"] != phase:
            state["phase"] = phase
            track("phase", phase=phase, note=note)

    async def respond(text: str):
        track("heard", text=text, speaker="Airline line" if persona == "mission" else "Caller")
        reply = await asyncio.to_thread(convo.turn, text)
        actions, convo.actions = convo.actions, []
        if persona == "advocate" and convo.last_findings != state["findings"]:
            state["findings"] = convo.last_findings
            track("engine", findings=json.loads(convo.last_findings))
        for a in actions:
            if a["type"] == "sendDigits":
                set_phase("menu", f"Pressed {a['digits']} on the airline's phone menu")
                await send({"type": "sendDigits", "digits": a["digits"]})
            elif a["type"] == "hold":
                set_phase("hold", "On hold. The agent waits so you don't have to.")
            elif a["type"] == "start_airline_call":
                result = await asyncio.to_thread(start_mission, a, caller["callSid"])
                convo.messages.append({"role": "user", "content": f"[system: airline call status: {result}]"})
            elif a["type"] == "sms":
                result = await asyncio.to_thread(send_sms, caller["from"], a)
                convo.messages.append({"role": "user", "content": f"[system: text message status: {result}]"})
        if reply.strip() and not any(a["type"] == "hold" for a in actions):
            if persona == "mission" and state["phase"] in (None, "menu", "hold"):
                set_phase("human", "A person answered.")
            track("said", text=reply)
            await send({"type": "text", "token": reply, "last": True})
        handoff = next((a for a in actions if a["type"] == "connect_passenger"), None)
        if handoff:
            set_phase("connected", handoff["note"])
            await send({"type": "end", "handoffData": json.dumps({"reason": "connect_passenger", "note": handoff["note"]})})

    async def worker():
        while True:
            text = await queue.get()
            try:
                await respond(text)
            except Exception as e:  # keep the call alive; say something neutral
                print("turn failed:", repr(e))
                await send({"type": "text", "token": "Sorry, one moment please.", "last": True})

    runner = asyncio.create_task(worker())
    try:
        while True:
            msg = json.loads(await websocket.receive_text())
            kind = msg.get("type")
            if kind == "setup":
                caller.update({"from": msg.get("from"), "callSid": msg.get("callSid")})
                if persona == "advocate":
                    track("call_start", **{"from": board.mask(msg.get("from")), "line": "Hold the Line"})
            elif kind == "prompt" and msg.get("last", True):
                await queue.put(msg["voicePrompt"])
            elif kind == "dtmf":
                await queue.put(f"[caller pressed {msg.get('digit')}]")
            elif kind == "interrupt":
                convo.messages.append({"role": "user", "content":
                                       f"[interrupted after: {msg.get('utteranceUntilInterrupt', '')}]"})
            elif kind == "error":
                print("relay error:", msg.get("description"))
    except WebSocketDisconnect:
        pass
    finally:
        track("end")
        runner.cancel()
