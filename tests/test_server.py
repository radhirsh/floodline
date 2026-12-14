"""The ConversationRelay protocol, end to end, with a scripted model and no network."""
import json

import pytest
from fastapi.testclient import TestClient
from google.genai import types
from twilio.request_validator import RequestValidator

import floodline.agent as agent_mod
import floodline.server as server
from floodline.risk import combine


def chunk(*parts):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=list(parts)))])


class ScriptedBrain:
    """Plays back model turns in order, recording what it was sent."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.seen = []

    async def stream(self, system, history):
        self.seen.append((system, list(history)))
        for c in self.turns.pop(0):
            yield c


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(server, "ALLOW_UNSIGNED", True)
    monkeypatch.setattr(server, "AUTH_TOKEN", "")

    async def fake_assess(place, region=None, **kw):
        return {}, combine(f"{place}, {region}", [3, 25, 54, 256], ["Fri", "Sat", "Sun", "Mon"], None, None)
    monkeypatch.setattr(agent_mod, "assess", fake_assess)
    server.recent.clear()
    return TestClient(server.app)


def setup_msg():
    return {"type": "setup", "callSid": "CA" + "1" * 32, "from": "+919800001234", "to": "+15550001111"}


def read_until_last(ws):
    msgs = []
    while True:
        m = ws.receive_json()
        msgs.append(m)
        if (m["type"] == "text" and m.get("last")) or m["type"] == "end":
            return msgs


def test_twiml_offers_languages_and_dtmf(app):
    r = app.post("/twiml", data={"CallSid": "CA1"})
    assert r.status_code == 200
    assert "<ConversationRelay" in r.text and 'url="wss://' in r.text
    assert 'dtmfDetection="true"' in r.text
    assert '<Language code="hi-IN"/>' in r.text and '<Language code="ta-IN"/>' in r.text


def test_twiml_rejects_unsigned_when_token_set(app, monkeypatch):
    monkeypatch.setattr(server, "ALLOW_UNSIGNED", False)
    monkeypatch.setattr(server, "AUTH_TOKEN", "secret")
    assert app.post("/twiml", data={"CallSid": "CA1"}).status_code == 403
    url = f"https://{server.PUBLIC_HOST}/twiml"
    sig = RequestValidator("secret").compute_signature(url, {"CallSid": "CA1"})
    assert app.post("/twiml", data={"CallSid": "CA1"}, headers={"X-Twilio-Signature": sig}).status_code == 200


def test_ws_rejects_unsigned_when_token_set(app, monkeypatch):
    monkeypatch.setattr(server, "ALLOW_UNSIGNED", False)
    monkeypatch.setattr(server, "AUTH_TOKEN", "secret")
    with pytest.raises(Exception):
        with app.websocket_connect("/ws") as ws:
            ws.receive_text()


def test_tool_call_then_streamed_answer(app, monkeypatch):
    brain = ScriptedBrain([
        [chunk(types.Part(text="Let me check Chennai. ")),
         chunk(types.Part(function_call=types.FunctionCall(
             name="check_flood_risk", args={"place": "Chennai", "region": "Tamil Nadu"})))],
        [chunk(types.Part(text="Severe flood risk in Chennai. ")),
         chunk(types.Part(text="Monday is the worst day."))],
    ])
    monkeypatch.setattr(server, "brain", brain)
    with app.websocket_connect("/ws") as ws:
        ws.send_json(setup_msg())
        ws.send_json({"type": "prompt", "voicePrompt": "Will Chennai flood?", "lang": "en-IN", "last": True})
        msgs = read_until_last(ws)
    tokens = [m["token"] for m in msgs if m["type"] == "text"]
    assert "".join(tokens) == "Let me check Chennai. Severe flood risk in Chennai. Monday is the worst day."
    assert [m["last"] for m in msgs] == [False, False, True]
    # The second model turn saw the tool result.
    history = brain.seen[1][1]
    resp = history[-1].parts[0].function_response
    assert resp.name == "check_flood_risk"
    assert resp.response["result"]["risk_level"] == "severe"
    kinds = [e["kind"] for e in server.recent]
    assert "tool" in kinds and "caller" in kinds and "agent" in kinds


def test_partial_prompts_are_ignored(app, monkeypatch):
    brain = ScriptedBrain([[chunk(types.Part(text="Which town?"))]])
    monkeypatch.setattr(server, "brain", brain)
    with app.websocket_connect("/ws") as ws:
        ws.send_json(setup_msg())
        ws.send_json({"type": "prompt", "voicePrompt": "Will my", "last": False})
        ws.send_json({"type": "prompt", "voicePrompt": "Will my area flood?", "last": True})
        msgs = read_until_last(ws)
    assert msgs[-1]["token"] == "Which town?"
    assert len(brain.seen) == 1


def test_dtmf_switches_language(app, monkeypatch):
    brain = ScriptedBrain([])
    monkeypatch.setattr(server, "brain", brain)
    with app.websocket_connect("/ws") as ws:
        ws.send_json(setup_msg())
        ws.send_json({"type": "dtmf", "digit": "2"})
        lang = ws.receive_json()
        said = ws.receive_json()
    assert lang == {"type": "language", "ttsLanguage": "hi-IN", "transcriptionLanguage": "hi-IN"}
    assert said["type"] == "text" and said["last"] is True and "हिंदी" in said["token"]


def test_end_call_sends_end(app, monkeypatch):
    monkeypatch.setattr(server.asyncio, "sleep", _no_sleep)
    brain = ScriptedBrain([
        [chunk(types.Part(text="Goodbye, stay safe.")),
         chunk(types.Part(function_call=types.FunctionCall(name="end_call", args={})))],
        [],
    ])
    monkeypatch.setattr(server, "brain", brain)
    with app.websocket_connect("/ws") as ws:
        ws.send_json(setup_msg())
        ws.send_json({"type": "prompt", "voicePrompt": "That's all, thanks", "last": True})
        first = read_until_last(ws)
        end = ws.receive_json()
    assert first[-1]["token"] == "Goodbye, stay safe."
    assert end["type"] == "end" and json.loads(end["handoffData"])["reason"] == "caller-done"


async def _no_sleep(*_a, **_k):
    return None


def test_caller_in_danger_hears_112_before_the_model(app, monkeypatch):
    brain = ScriptedBrain([
        [chunk(types.Part(function_call=types.FunctionCall(
            name="safety_advice", args={"risk_score": 4, "situation": "trapped"})))],
        [chunk(types.Part(text="Move to the highest floor or the roof."))],
    ])
    monkeypatch.setattr(server, "brain", brain)
    with app.websocket_connect("/ws") as ws:
        ws.send_json(setup_msg())
        ws.send_json({"type": "prompt", "voicePrompt": "Help! Water is coming inside my house, it's up to my knees",
                      "last": True})
        msgs = read_until_last(ws)
    assert "112" in msgs[0]["token"] and msgs[0]["last"] is False
    assert msgs[-1]["token"].startswith("Move to the highest floor")
    # The model was told the 112 line was already spoken.
    sent = brain.seen[0][1]
    assert any(p.text and "112" in p.text for c in sent if c.role == "model" for p in c.parts)
    assert any(e["kind"] == "safety" for e in server.recent)


def test_model_going_quiet_after_a_tool_gets_one_nudge(app, monkeypatch):
    brain = ScriptedBrain([
        [chunk(types.Part(function_call=types.FunctionCall(name="check_flood_risk", args={"place": "Chennai"})))],
        [],                                             # silence after the tool result
        [chunk(types.Part(text="Severe flood risk in Chennai."))],
    ])
    monkeypatch.setattr(server, "brain", brain)
    with app.websocket_connect("/ws") as ws:
        ws.send_json(setup_msg())
        ws.send_json({"type": "prompt", "voicePrompt": "Will Chennai flood?", "last": True})
        msgs = read_until_last(ws)
    assert msgs[-1]["token"] == "Severe flood risk in Chennai."
    assert len(brain.seen) == 3


def test_repair_history_answers_dangling_tool_calls():
    h = [types.Content(role="user", parts=[types.Part(text="hi")]),
         types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name="check_flood_risk", args={}))])]
    server.repair_history(h)
    assert h[-1].role == "user" and h[-1].parts[0].function_response.response["error"] == "interrupted by caller"


def test_repair_history_trims_unheard_text():
    h = [types.Content(role="model", parts=[types.Part(text="Severe risk. Move to higher ground now and")])]
    server.repair_history(h, heard="Severe risk.")
    assert h[-1].parts[-1].text.startswith("Severe risk. (interrupted")


def test_dashboard_needs_token(app):
    assert app.get("/dashboard").status_code == 403
    assert app.get(f"/dashboard?token={server.DASHBOARD_TOKEN}").status_code == 200


def test_sms_body_is_short_and_has_numbers():
    body = agent_mod.sms_body({"place": "Chennai", "risk_level": "severe", "reasons": ["extremely heavy rain on Monday"]})
    assert "112" in body and "SEVERE" in body and len(body) <= 600
