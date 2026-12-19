"""Phone server for Twilio Conversation Relay.

Routes
  POST /voice/advocate  -> TwiML that connects the call to the advocate WebSocket (Track 1)
  POST /voice/boss      -> TwiML that connects the call to the Refund Boss WebSocket (Track 2)
  WS   /ws/{persona}    -> Conversation Relay messages (setup, prompt, dtmf, interrupt)

Environment (set by the user, never committed): ANTHROPIC_API_KEY, TWILIO_AUTH_TOKEN, PUBLIC_HOST
"""
from __future__ import annotations

import asyncio
import json
import os

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import Response

from app.agent import Conversation, anthropic_llm

app = FastAPI()
HOST = os.environ.get("PUBLIC_HOST", "localhost:8000")
GREETING = {
    "advocate": "Hi, this is Hold the Line, an AI assistant for disrupted flights. What happened to your flight?",
    "boss": "Gatebound Airways customer care, this is Margo. How can I help you today?",
}
VOICE = {"advocate": "en-US-Journey-O", "boss": "en-US-Journey-F"}


def twiml(persona: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
        f'<ConversationRelay url="wss://{HOST}/ws/{persona}" welcomeGreeting="{GREETING[persona]}" '
        f'ttsProvider="Google" voice="{VOICE[persona]}" interruptible="true" />'
        "</Connect></Response>"
    )


@app.post("/voice/{persona}")
async def voice(persona: str, request: Request):
    if persona not in GREETING:
        return Response(status_code=404)
    return Response(content=twiml(persona), media_type="text/xml")


@app.websocket("/ws/{persona}")
async def ws(websocket: WebSocket, persona: str):
    # TODO before going live: validate X-Twilio-Signature on the handshake (onboarding step 3).
    await websocket.accept()
    convo = Conversation(persona, anthropic_llm())
    pending: asyncio.Task | None = None

    async def respond(text: str):
        reply = await asyncio.to_thread(convo.turn, text)
        await websocket.send_text(json.dumps({"type": "text", "token": reply, "last": True}))

    while True:
        msg = json.loads(await websocket.receive_text())
        kind = msg.get("type")
        if kind == "prompt" and msg.get("last", True):
            if pending and not pending.done():
                pending.cancel()
            pending = asyncio.create_task(respond(msg["voicePrompt"]))
        elif kind == "interrupt":
            # caller talked over the agent: drop the unfinished reply and keep what was heard
            if pending and not pending.done():
                pending.cancel()
            convo.messages.append({"role": "user", "content": f"[caller interrupted after: {msg.get('utteranceUntilInterrupt', '')}]"})
        elif kind == "error":
            print("relay error:", msg.get("description"))
