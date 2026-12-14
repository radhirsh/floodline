"""Record the demo video: title cards, then real FloodLine calls on the live dashboard.

The calls go over the ConversationRelay WebSocket protocol (as in call_sim.py), and every
FloodLine line in the video is the agent's real reply. Voices are synthesized with edge-tts
for both sides and laid onto the screen recording at the moment each line is "spoken".

Needs the server running locally with ALLOW_UNSIGNED=1 (and FLOODLINE_AS_OF for replay).
    python scripts/make_demo_video.py out/floodline-demo.mp4
"""
import asyncio
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import edge_tts
import imageio_ffmpeg
from dotenv import load_dotenv
from mutagen.mp3 import MP3
from playwright.sync_api import sync_playwright
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "out" / "floodline-demo.mp4")
WORK = OUT.parent / "work"
WORK.mkdir(parents=True, exist_ok=True)
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
W, H = 1600, 900
WS_URL = "ws://127.0.0.1:8080/ws"
DASH = f"http://127.0.0.1:8080/dashboard?token={os.environ['DASHBOARD_TOKEN']}"

VOICE = {"narrator": "en-US-AndrewNeural", "agent-en": "en-IN-NeerjaNeural", "agent-hi": "hi-IN-SwaraNeural",
         "caller-en": "en-IN-PrabhatNeural", "caller-hi": "hi-IN-MadhurNeural"}
RATE = {"agent-en": "+20%", "agent-hi": "+15%", "narrator": "+8%"}
MAX_PAUSE = 1.0  # longer silences (model and data latency) are shortened to this in the edit

clips: list[tuple[float, Path]] = []
_n = 0
T0 = 0.0


def now():
    return time.monotonic() - T0


def tts(voice_key: str, text: str) -> tuple[Path, float]:
    global _n
    _n += 1
    path = WORK / f"c{_n:03d}.mp3"
    comm = edge_tts.Communicate(text, VOICE[voice_key], rate=RATE.get(voice_key, "+0%"))
    # Sync Playwright owns this thread's event loop, so synthesize on another thread.
    with ThreadPoolExecutor(1) as ex:
        ex.submit(lambda: asyncio.run(comm.save(str(path)))).result()
    return path, MP3(str(path)).info.length


def dtmf_tone() -> tuple[Path, float]:
    path = WORK / "dtmf2.mp3"
    if not path.exists():  # DTMF "2" = 697 Hz + 1336 Hz
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "aevalsrc=0.25*sin(2*PI*697*t)+0.25*sin(2*PI*1336*t):d=0.3", str(path)], check=True)
    return path, 0.3


def play(page, path: Path, dur: float, who: str = "", text: str = "", gap: float = 0.35):
    """Place a clip on the timeline now, show a caption, and wait while it 'plays'."""
    clips.append((now(), path))
    if who:
        caption(page, who, text)
    page.wait_for_timeout(int((dur + gap) * 1000))


CAPTION_JS = """([who, text]) => {
  let c = document.getElementById('__cap');
  if (!c) {
    c = document.createElement('div'); c.id = '__cap';
    c.style.cssText = 'position:fixed;left:50%;transform:translateX(-50%);bottom:22px;max-width:1100px;'+
      'background:#000c;color:#fff;font:600 22px/1.35 Segoe UI,sans-serif;padding:12px 20px;border-radius:12px;'+
      'z-index:99;box-shadow:0 8px 30px #0008;text-align:center';
    document.body.append(c);
  }
  c.style.display = who ? 'block' : 'none';
  c.innerHTML = '';
  const w = document.createElement('div'); w.textContent = '🔊 ' + who;
  w.style.cssText = 'font-size:15px;color:#7dd3fc;letter-spacing:1px;text-transform:uppercase;margin-bottom:2px';
  const t = document.createElement('div'); t.textContent = text.length > 160 ? text.slice(0, 157) + '…' : text;
  c.append(w, t);
}"""


def caption(page, who, text):
    try:
        page.evaluate(CAPTION_JS, [who, text])
    except Exception:
        pass


def card(page, html: str, narration: str, min_sec: float = 0):
    page.set_content(html)
    page.wait_for_timeout(300)
    path, dur = tts("narrator", narration)
    play(page, path, max(dur, min_sec), gap=0.6)


def image_card(name: str) -> str:
    uri = (ROOT / "docs" / "images" / name).as_uri()
    return (f"<html><body style='margin:0;background:#0b1220;display:flex;align-items:center;justify-content:center;"
            f"height:100vh'><img src='{uri}' style='height:100vh'></body></html>")


TEXT_CARD = """<html><body style="margin:0;height:100vh;background:#0b1220;color:#e6edf7;font-family:Segoe UI,sans-serif;
display:flex;flex-direction:column;justify-content:center;padding:0 120px;box-sizing:border-box">
<div style="color:#38bdf8;font-size:26px;letter-spacing:3px;font-weight:600">{kicker}</div>
<div style="font-size:64px;font-weight:800;margin:14px 0 26px">{title}</div>
<div style="font-size:30px;line-height:1.5;color:#cbd5e1">{body}</div></body></html>"""


def call(page, turns, lang="en", greet=True):
    """One call. turns: caller text, or '#2' for a key press (switches to Hindi)."""
    with connect(WS_URL) as ws:
        ws.send(json.dumps({"type": "setup", "callSid": f"CAdemo{int(time.time()*1000)%10**8:08d}",
                            "from": "+919800001234", "to": "+15550001111", "direction": "inbound"}))
        page.wait_for_timeout(700)
        if greet:
            p, d = PRE[GREETING]
            play(page, p, d, "FloodLine", GREETING)
        for turn in turns:
            if turn.startswith("#"):
                p, d = dtmf_tone()
                caption(page, "Caller presses", "2 (Hindi)")
                clips.append((now(), p))
                page.wait_for_timeout(600)
                ws.send(json.dumps({"type": "dtmf", "digit": turn[1:]}))
                lang = "hi"
            else:
                p, d = PRE[turn]
                play(page, p, d, "Caller", turn, gap=0.2)
                ws.send(json.dumps({"type": "prompt", "voicePrompt": turn, "lang": f"{lang}-IN", "last": True}))
            reply = []
            while True:
                m = json.loads(ws.recv(timeout=120))
                if m["type"] == "text":
                    reply.append(m["token"])
                    if m.get("last"):
                        break
                elif m["type"] == "end":
                    break
            text = "".join(reply).strip()
            if text:
                # Start the audio when the reply arrived; synthesis time is not part of the call.
                arrived = now()
                caption(page, "FloodLine", text)
                p, d = tts(f"agent-{lang}", text)
                clips.append((arrived, p))
                page.wait_for_timeout(int(max(0.0, arrived + d + 0.35 - now()) * 1000))
        caption(page, "", "")
    page.wait_for_timeout(900)


GREETING = ("Welcome to FloodLine. This line is replaying December 2023 with recorded weather. "
            "Tell me the town or area you want to check, and your state. For Hindi, press 2. For Tamil, press 3.")
CALL1 = ["Hello, I stay in Velachery in Chennai. Is there any flood danger this week?"]
CALL2 = ["#2", "मैं पटना, बिहार में रहता हूँ। क्या इस हफ्ते बाढ़ का खतरा है?"]
CALL3 = ["Help! Water is coming inside my house in Velachery, it's up to my knees!"]
PRE: dict[str, tuple[Path, float]] = {}


def main():
    global T0
    # Lines known in advance are synthesized before recording, so they add no dead air.
    PRE[GREETING] = tts("agent-en", GREETING)
    for t in CALL1 + CALL3:
        PRE[t] = tts("caller-en", t)
    PRE[CALL2[1]] = tts("caller-hi", CALL2[1])
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge")
        ctx = b.new_context(viewport={"width": W, "height": H}, record_video_dir=str(WORK),
                            record_video_size={"width": W, "height": H})
        page = ctx.new_page()
        T0 = time.monotonic()

        page.goto((ROOT / "docs" / "thumbnail.html").as_uri())
        page.evaluate("""() => { const d = document.createElement('div');
          d.style.cssText = 'position:absolute;left:92px;top:640px;font-size:24px;color:#fde68a;max-width:880px;line-height:1.4';
          d.textContent = 'In this video: real FloodLine replies over the ConversationRelay WebSocket protocol, from a ' +
            'call simulator, with synthesized voices. Replay mode: the week of Cyclone Michaung, Chennai, December 2023.';
          document.body.append(d); }""")
        path, dur = tts("narrator",
                        "In a flood, the people most at risk often have no smartphone and no data. "
                        "FloodLine is a flood-risk hotline anyone can call, built on Twilio Conversation Relay and Gemini. "
                        "The replies you'll hear are real. The voices are synthesized.")
        play(page, path, dur, gap=0.5)

        page.goto(DASH)
        page.wait_for_timeout(1200)
        call(page, CALL1)
        call(page, CALL2, greet=False)
        call(page, CALL3, greet=False)

        card(page, image_card("backtest.png"),
             "The risk is scored by tested code, not the model. Replaying ten real Indian floods, "
             "FloodLine flagged all ten, with no false alarms in dry weeks.")
        page.set_content(TEXT_CARD.format(
            kicker="FLOODLINE", title="Any phone. Any town. In seconds.",
            body="English · हिंदी · தமிழ்<br>Open source: github.com/radhirsh/floodline<br><br>"
                 "Built by Sridhar Sukumar"))
        page.wait_for_timeout(3500)

        total = now()
        video_path = Path(page.video.path())
        ctx.close()
        b.close()

    # Keep every spoken moment; shorten silences longer than MAX_PAUSE.
    spans = sorted((s, s + MP3(str(p)).info.length) for s, p in clips)
    keep: list[list[float]] = [[0.0, spans[0][0]]]
    for s, e in spans:
        if s <= keep[-1][1] + MAX_PAUSE:
            keep[-1][1] = max(keep[-1][1], e)
        else:
            keep[-1][1] += MAX_PAUSE
            keep.append([s - 0.2, e])
    keep[-1][1] = total  # the closing card plays in full

    def shift(t: float) -> float:
        out = 0.0
        for a, b in keep:
            if t < b:
                return out + max(0.0, t - a)
            out += b - a
        return out

    inputs = ["-i", str(video_path)]
    filters = [f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{k}]" for k, (a, b) in enumerate(keep)]
    filters.append("".join(f"[v{k}]" for k in range(len(keep))) + f"concat=n={len(keep)}:v=1:a=0[vout]")
    labels = []
    for i, (start, p) in enumerate(clips, start=1):
        inputs += ["-i", str(p)]
        ms = int(shift(start) * 1000)
        filters.append(f"[{i}:a]adelay={ms}|{ms}[a{i}]")
        labels.append(f"[a{i}]")
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:dropout_transition=0[aout]")
    length = sum(b - a for a, b in keep)
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filters),
                    "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-crf", "20", "-preset", "medium",
                    "-pix_fmt", "yuv420p", "-r", "25", "-c:a", "aac", "-b:a", "160k", "-t", f"{length:.2f}", str(OUT)],
                   check=True)
    print(f"{OUT}  recorded {total:.1f}s -> edited {length:.1f}s  {len(clips)} clips")
    for start, p in clips:
        d = MP3(str(p)).info.length
        print(f"  {shift(start):6.1f} -> {shift(start) + d:6.1f}  {p.name}")


if __name__ == "__main__":
    main()
