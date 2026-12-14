"""FastAPI app: TwiML webhook, ConversationRelay WebSocket, live dashboard."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from collections import deque
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from google.genai import types

from .advice import EMERGENCY_LINE, is_emergency
from .agent import Agent, Brain, Call, LANGS, dumps
from .data import replay_date

load_dotenv()
log = logging.getLogger("floodline")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "localhost:8080")
AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
# Unsigned requests are for local testing only: never honoured on a public host.
ALLOW_UNSIGNED = (os.environ.get("ALLOW_UNSIGNED") == "1"
                  and PUBLIC_HOST.split(":")[0] in ("localhost", "127.0.0.1"))
DASHBOARD_TOKEN = os.environ.get("DASHBOARD_TOKEN") or secrets.token_urlsafe(16)

def greeting() -> str:
    rd = replay_date()
    replay = f"This line is replaying {rd:%B %Y} with recorded weather. " if rd else ""
    return (f"Welcome to FloodLine. {replay}Tell me the town or area you want to check, and your state. "
            "For Hindi, press 2. For Tamil, press 3.")
SWITCHED = {
    "en-IN": "Okay, English. Tell me your town and state.",
    "hi-IN": "ठीक है, हिंदी में बात करते हैं। अपना शहर और राज्य बताइए।",
    "ta-IN": "சரி, தமிழில் பேசலாம். உங்கள் ஊர் மற்றும் மாநிலத்தைச் சொல்லுங்கள்.",
}
DTMF_LANG = {"1": "en-IN", "2": "hi-IN", "3": "ta-IN"}

app = FastAPI(title="FloodLine")
brain: Brain | None = None


def get_brain() -> Brain:
    global brain
    if brain is None:
        brain = Brain()
    return brain


# ---------- live event bus for the dashboard ----------
recent: deque[dict] = deque(maxlen=400)
subscribers: set[asyncio.Queue] = set()


def mask(number: str) -> str:
    return ("•••• " + number[-4:]) if number and len(number) > 4 else (number or "unknown")


async def publish(call_sid: str, kind: str, data: dict) -> None:
    ev = {"t": time.time(), "call": call_sid[-6:], "kind": kind, **data}
    recent.append(ev)
    for q in list(subscribers):
        if q.qsize() < 500:
            q.put_nowait(ev)


# ---------- Twilio signature checks ----------
def signature_ok(url: str, params: dict, signature: str | None) -> bool:
    if ALLOW_UNSIGNED and not AUTH_TOKEN:
        return True
    if not AUTH_TOKEN or not signature:
        return False
    from twilio.request_validator import RequestValidator
    return RequestValidator(AUTH_TOKEN).validate(url, params, signature)


# ---------- HTTP ----------
@app.get("/")
async def health():
    return {"ok": True, "service": "FloodLine"}


@app.post("/twiml")
async def twiml(request: Request):
    form = dict(await request.form())
    url = f"https://{PUBLIC_HOST}/twiml" + (f"?{request.url.query}" if request.url.query else "")
    if not signature_ok(url, form, request.headers.get("X-Twilio-Signature")):
        raise HTTPException(403, "bad signature")
    langs = "".join(f"<Language code={quoteattr(c)}/>" for c in LANGS if c != "en-IN")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Connect action={quoteattr(f"https://{PUBLIC_HOST}/connect-action")}>'
        f'<ConversationRelay url={quoteattr(f"wss://{PUBLIC_HOST}/ws")} '
        f'welcomeGreeting={quoteattr(greeting())} language="en-IN" '
        'dtmfDetection="true" interruptible="any">'
        f"{langs}</ConversationRelay></Connect></Response>"
    )
    return Response(xml, media_type="text/xml")


@app.post("/connect-action")
async def connect_action(request: Request):
    form = dict(await request.form())
    url = f"https://{PUBLIC_HOST}/connect-action"
    if not signature_ok(url, form, request.headers.get("X-Twilio-Signature")):
        raise HTTPException(403, "bad signature")
    return Response('<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>',
                    media_type="text/xml")


def _check_dash(token: str | None):
    if not token or not secrets.compare_digest(token, DASHBOARD_TOKEN):
        raise HTTPException(403, "dashboard token required")


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(token: str | None = None):
    _check_dash(token)
    return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")


@app.get("/events")
async def events(token: str | None = None):
    _check_dash(token)
    q: asyncio.Queue = asyncio.Queue()
    subscribers.add(q)

    async def gen():
        try:
            for ev in list(recent):
                yield f"data: {dumps(ev)}\n\n"
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                    yield f"data: {dumps(ev)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            subscribers.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream")


# ---------- SMS ----------
async def send_sms(from_number: str, to: str, body: str) -> str:
    if not (ACCOUNT_SID and AUTH_TOKEN and from_number):
        raise RuntimeError("SMS not configured")
    from twilio.rest import Client

    def _send():
        return Client(ACCOUNT_SID, AUTH_TOKEN).messages.create(to=to, from_=from_number, body=body).sid
    return await asyncio.to_thread(_send)


# ---------- ConversationRelay ----------
def repair_history(history: list[types.Content], heard: str | None = None) -> None:
    """After an interruption: answer dangling tool calls and trim unspoken text."""
    if not history or history[-1].role != "model":
        return
    last = history[-1]
    calls = [p.function_call for p in last.parts or [] if p.function_call]
    if calls:
        history.append(types.Content(role="user", parts=[
            types.Part(function_response=types.FunctionResponse(
                name=c.name, response={"error": "interrupted by caller"})) for c in calls]))
        return
    if heard is not None:
        keep = [p for p in last.parts or [] if not p.text]
        last.parts = keep + [types.Part(text=heard + " (interrupted by caller)")]


class Session:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.call: Call | None = None
        self.agent: Agent | None = None
        self.task: asyncio.Task | None = None
        self.to_number = ""

    async def send(self, msg: dict):
        await self.ws.send_text(json.dumps(msg, ensure_ascii=False))

    async def emit(self, kind: str, data: dict):
        if self.call:
            await publish(self.call.call_sid, kind, data)

    async def set_language(self, code: str):
        await self.send({"type": "language", "ttsLanguage": code, "transcriptionLanguage": code})
        await self.emit("language", {"code": code, "name": LANGS[code]})

    async def speak(self, text: str):
        await self.send({"type": "text", "token": text, "last": True})
        await self.emit("agent", {"text": text})

    async def reply(self, user_text: str):
        spoken, pending, first = [], None, None
        if is_emergency(user_text) and not self.call.warned:
            # Deterministic: the emergency number is the first thing a caller in danger hears.
            self.call.warned = True
            first = EMERGENCY_LINE.get(self.call.lang, EMERGENCY_LINE["en-IN"])
            pending = first + " "
            spoken.append(pending)
        try:
            async for tok in self.agent.respond(user_text, already_said=first):
                if pending is not None:
                    await self.send({"type": "text", "token": pending, "last": False})
                pending = tok
                spoken.append(tok)
            if pending is not None:
                await self.send({"type": "text", "token": pending, "last": True})
            if self.call.ending:
                # Let the goodbye finish playing before handing the call back.
                await asyncio.sleep(min(8.0, 1.0 + len("".join(spoken)) / 14))
                await self.send({"type": "end", "handoffData": json.dumps({"reason": "caller-done"})})
                await self.emit("end", {})
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("reply failed")
            await self.emit("error", {"text": f"{type(e).__name__}: {e}"})
            await self.send({"type": "text", "last": True, "token":
                             "Sorry, I could not get that. If you are in danger, call 112. Please say your town again."})

    async def cancel(self, heard: str | None = None):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
        if self.call:
            repair_history(self.call.history, heard)

    async def handle(self, msg: dict):
        kind = msg.get("type")
        if kind == "setup":
            self.to_number = msg.get("to", "")
            self.call = Call(call_sid=msg.get("callSid", "sim-" + secrets.token_hex(3)),
                             caller=msg.get("from", ""))
            self.agent = Agent(self.call, get_brain(), self.emit, on_language=self.set_language,
                               send_sms=lambda to, body: send_sms(self.to_number, to, body))
            await self.emit("start", {"from": mask(self.call.caller)})
        elif kind == "prompt" and self.agent:
            if msg.get("last") is False:
                return
            text = (msg.get("voicePrompt") or "").strip()
            if not text:
                return
            await self.cancel()
            self.task = asyncio.create_task(self.reply(text))
        elif kind == "interrupt":
            heard = msg.get("utteranceUntilInterrupt", "")
            await self.emit("interrupt", {"heard": heard})
            await self.cancel(heard)
        elif kind == "dtmf" and self.agent:
            code = DTMF_LANG.get(msg.get("digit", ""))
            if code:
                await self.cancel()
                self.call.lang = code
                await self.set_language(code)
                await self.speak(SWITCHED[code])
        elif kind == "error":
            await self.emit("error", {"text": msg.get("description", "")})


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    sig = ws.headers.get("x-twilio-signature")
    ok = any(signature_ok(f"{scheme}://{PUBLIC_HOST}/ws" + (f"?{ws.url.query}" if ws.url.query else ""), {}, sig)
             for scheme in ("wss", "https"))
    if not ok:
        await ws.close(code=1008)
        return
    await ws.accept()
    s = Session(ws)
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            await s.handle(msg)
    except WebSocketDisconnect:
        pass
    finally:
        await s.cancel()
        if s.call:
            await publish(s.call.call_sid, "hangup", {})


def main():
    import uvicorn
    print(f"Dashboard: http://localhost:{os.environ.get('PORT', '8080')}/dashboard?token={DASHBOARD_TOKEN}")
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
