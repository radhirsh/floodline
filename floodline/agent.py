"""The conversation agent: Gemini with tools, streamed token by token to the call."""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Awaitable, Callable

from google import genai
from google.genai import types

from . import advice as advice_mod
from .data import PlaceNotFound, assess

LANGS = {"en-IN": "English", "hi-IN": "Hindi", "ta-IN": "Tamil"}

SYSTEM = """You are FloodLine, a phone hotline that tells callers their flood risk.
Callers may be scared, outdoors, on a basic phone, with a bad line. Everything you write is spoken aloud.

How to speak:
- Reply in {language} only. Short sentences. Keep every turn under about 60 words: a frightened caller cannot hold more.
- From safety_advice, say say_first if present, then the steps it returns. If more_steps_available is above zero, offer more steps or a text message.
- No lists, symbols, markdown or emoji. Say numbers as words a listener can follow ("about ninety millimetres").
- Say dates as weekdays ("on Wednesday"), not as numbers. Today is {today}.

What to do:
- If the caller says someone is in danger now (trapped, water rising inside, someone swept away), FloodLine has already told them to call 112. Call safety_advice with situation "trapped" straight away and give the steps. Nothing else first.
- Otherwise, find out where they are. A town or neighbourhood plus district or state is enough. Ask once if it is unclear.
- Call check_flood_risk. Never guess or invent rainfall, river levels or risk. If the tool fails, say so honestly.
- Tell them the risk using the say_it_as words, the main reason, and the day it peaks. If there is a nearby river, say whether it is below, near or above normal. Then call safety_advice for that level.
- Safety steps come only from safety_advice, never from your own knowledge. For any follow-up safety question ("what should my family do", "should we leave", "I am driving"), call safety_advice again with the best-fitting situation: evacuating, driving, after_flood, trapped or general.
- Do not repeat what you already said in this call. Each fact once.
- Once per call, briefly: follow official IMD and state disaster authority warnings.
- If they ask for the summary by text message, call text_me_summary.
- If they ask to speak another language (English, Hindi or Tamil), call set_language.
- When they are done, say a short goodbye and call end_call.
"""

TOOLS = types.Tool(function_declarations=[
    types.FunctionDeclaration(
        name="check_flood_risk",
        description="Live flood risk for a place: 7-day rain forecast and nearby river discharge forecast compared with its five-year history.",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "place": {"type": "string", "description": "Town, city or neighbourhood, e.g. 'Velachery' or 'Patna'."},
                "region": {"type": "string", "description": "District or state to disambiguate, e.g. 'Tamil Nadu'."},
            },
            "required": ["place"],
        },
    ),
    types.FunctionDeclaration(
        name="safety_advice",
        description="Approved safety steps. Use these words; do not invent safety steps.",
        parameters_json_schema={
            "type": "object",
            "properties": {
                "risk_score": {"type": "integer", "description": "0 none, 1 low, 2 moderate, 3 high, 4 severe."},
                "situation": {"type": "string", "enum": ["general", "trapped", "driving", "evacuating", "after_flood"]},
                "more": {"type": "boolean", "description": "True only when the caller asks for more steps."},
            },
            "required": ["risk_score"],
        },
    ),
    types.FunctionDeclaration(
        name="text_me_summary",
        description="Send the caller an SMS with their flood risk summary and emergency numbers.",
        parameters_json_schema={"type": "object", "properties": {}},
    ),
    types.FunctionDeclaration(
        name="set_language",
        description="Switch the call to another language.",
        parameters_json_schema={
            "type": "object",
            "properties": {"code": {"type": "string", "enum": list(LANGS)}},
            "required": ["code"],
        },
    ),
    types.FunctionDeclaration(
        name="end_call",
        description="Hang up after your goodbye has been spoken.",
        parameters_json_schema={"type": "object", "properties": {}},
    ),
])

Emit = Callable[[str, dict], Awaitable[None]]


@dataclass
class Call:
    call_sid: str
    caller: str = ""
    lang: str = "en-IN"
    history: list[types.Content] = field(default_factory=list)
    last_assessment: dict | None = None
    ending: bool = False
    warned: bool = False  # the server has already said "call 112" on this call


class Brain:
    """Streams model output. Swappable so tests run without a network."""

    def __init__(self, model: str | None = None):
        self.model = model or os.environ.get("FLOODLINE_MODEL", "gemini-3.5-flash-lite")
        self.client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

    async def stream(self, system: str, history: list[types.Content]) -> AsyncIterator[types.GenerateContentResponse]:
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[TOOLS],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.3,
        )
        stream = await self.client.aio.models.generate_content_stream(
            model=self.model, contents=history, config=config)
        async for chunk in stream:
            yield chunk


class Agent:
    """One per call. respond() yields text to speak; side effects go through hooks."""

    def __init__(self, call: Call, brain: Brain, emit: Emit,
                 on_language: Callable[[str], Awaitable[None]] | None = None,
                 send_sms: Callable[[str, str], Awaitable[str]] | None = None):
        self.call, self.brain, self.emit = call, brain, emit
        self.on_language, self.send_sms = on_language, send_sms

    def system(self) -> str:
        from .data import replay_date
        rd = replay_date()
        today = rd.strftime("%A, %d %B %Y") if rd else time.strftime("%A, %d %B %Y")
        text = SYSTEM.format(language=LANGS.get(self.call.lang, "English"), today=today)
        if rd:
            text += (f"\nREPLAY MODE: this line replays the week of {today} from recorded weather. "
                     "The greeting already told the caller, so do not announce it again. "
                     "Describe the rain as recorded that week, not as a forecast.\n")
        return text

    async def respond(self, user_text: str, already_said: str | None = None) -> AsyncIterator[str]:
        """Yield text to speak. already_said: a line the server spoke first (the 112 line)."""
        self.call.history.append(types.Content(role="user", parts=[types.Part(text=user_text)]))
        await self.emit("caller", {"text": user_text})
        if already_said:
            await self.emit("safety", {"text": "emergency words heard: 112 spoken before the model"})
            await self.emit("agent", {"text": already_said})
            self.call.history.append(types.Content(role="model", parts=[types.Part(text=already_said)]))
            self.call.history.append(types.Content(role="user", parts=[types.Part(
                text="(FloodLine already said that. Continue now with the safety steps.)")]))
        nudged = False
        for _round in range(6):
            parts: list[types.Part] = []
            calls: list[types.FunctionCall] = []
            spoken = []
            t0 = time.perf_counter()
            async for chunk in self.brain.stream(self.system(), self.call.history):
                cand = (chunk.candidates or [None])[0]
                if not cand or not cand.content or not cand.content.parts:
                    continue
                for p in cand.content.parts:
                    parts.append(p)
                    if p.function_call:
                        calls.append(p.function_call)
                    elif p.text and not p.thought:
                        spoken.append(p.text)
                        yield p.text
            await self.emit("llm", {"ms": round((time.perf_counter() - t0) * 1000),
                                    "tools": [c.name for c in calls]})
            if parts:
                self.call.history.append(types.Content(role="model", parts=parts))
            if spoken:
                await self.emit("agent", {"text": "".join(spoken)})
            if not calls:
                after_tool = len(self.call.history) >= 2 and any(
                    p.function_response for p in (self.call.history[-1 if not parts else -2].parts or []))
                if not spoken and after_tool and not nudged and not self.call.ending:
                    # The model went quiet after a tool result: one nudge to finish the answer.
                    nudged = True
                    self.call.history.append(types.Content(role="user", parts=[types.Part(
                        text="(Now tell the caller the result and the steps.)")]))
                    continue
                return
            responses = []
            for fc in calls:
                result = await self.run_tool(fc.name, dict(fc.args or {}))
                responses.append(types.Part(function_response=types.FunctionResponse(
                    name=fc.name, response={"result": result})))
            self.call.history.append(types.Content(role="user", parts=responses))
        yield " Sorry, I am having trouble right now. If you are in danger, call 112."

    async def run_tool(self, name: str, args: dict) -> dict:
        t0 = time.perf_counter()
        try:
            result = await self._tool(name, args)
            ok = "error" not in result
        except Exception as e:  # tool failures are told to the model, never crash the call
            result, ok = {"error": f"{type(e).__name__}: {e}"}, False
        await self.emit("tool", {"name": name, "args": args, "ok": ok,
                                 "ms": round((time.perf_counter() - t0) * 1000),
                                 "result": result})
        return result

    async def _tool(self, name: str, args: dict) -> dict:
        if name == "check_flood_risk":
            try:
                _, a = await assess(str(args.get("place", "")), args.get("region"))
            except PlaceNotFound:
                return {"error": "place not found; ask the caller for a nearby town and their state"}
            d = a.to_dict()
            d.pop("rain_by_day_mm", None)
            d["data_source"] = "Open-Meteo forecast and GloFAS river model"
            self.call.last_assessment = d
            return d
        if name == "safety_advice":
            in_india = (self.call.last_assessment or {}).get("country", "India") == "India"
            result = advice_mod.advice(args.get("risk_score", 0), args.get("situation"), in_india,
                                       more=bool(args.get("more")))
            if self.call.warned and result.get("say_first"):
                # 112 was already spoken by the server this call; keep only the helpline.
                result["say_first"] = "Your state disaster helpline is 1070." if in_india else None
            return result
        if name == "text_me_summary":
            if not self.send_sms or not self.call.caller:
                return {"error": "text messages are not available on this line"}
            body = sms_body(self.call.last_assessment)
            sid = await self.send_sms(self.call.caller, body)
            return {"sent": True, "message_id": sid}
        if name == "set_language":
            code = args.get("code")
            if code not in LANGS:
                return {"error": f"unsupported language {code}"}
            self.call.lang = code
            if self.on_language:
                await self.on_language(code)
            return {"language": LANGS[code], "now_reply_in": LANGS[code]}
        if name == "end_call":
            self.call.ending = True
            return {"ending": True}
        return {"error": f"unknown tool {name}"}


def sms_body(a: dict | None) -> str:
    if not a:
        return ("FloodLine: no area checked yet. Emergency: 112. "
                "State disaster helpline: 1070.")
    reasons = "; ".join(a.get("reasons", []))
    return (f"FloodLine {a['place']}: risk {a['risk_level'].upper()}. {reasons}. "
            f"Forecast only; follow IMD and state alerts. Emergency 112, disaster helpline 1070.")[:600]


def dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False, default=str)
