"""Talk to FloodLine over the ConversationRelay protocol, without a phone.

Behaves like Twilio: sends setup, then each line you type as a final "prompt".
Lines starting with "#" send a key press (e.g. "#2" for Hindi).

    python scripts/call_sim.py                      # interactive
    python scripts/call_sim.py "I live in Patna"    # scripted turns
Needs the server running with ALLOW_UNSIGNED=1 and no TWILIO_AUTH_TOKEN.
"""
import asyncio
import json
import sys

import websockets

URL = "ws://127.0.0.1:8080/ws"


async def read_reply(ws, timeout=90):
    out = []
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if msg["type"] == "text":
            out.append(msg["token"])
            print(msg["token"], end="", flush=True)
            if msg.get("last"):
                print()
                return "".join(out), False
        elif msg["type"] == "end":
            print(f"\n[agent ended the call: {msg.get('handoffData')}]")
            return "".join(out), True
        else:
            print(f"\n[{msg['type']}: {json.dumps({k: v for k, v in msg.items() if k != 'type'}, ensure_ascii=False)}]")


async def main(turns):
    async with websockets.connect(URL) as ws:
        await ws.send(json.dumps({"type": "setup", "callSid": "CAsim" + "0" * 26, "from": "+919800001234",
                                  "to": "+15550001111", "direction": "inbound", "customParameters": {}}))
        print("FloodLine: Welcome to FloodLine. Tell me the town or area you want to check, and your state.")
        scripted = list(turns)
        while True:
            if scripted:
                line = scripted.pop(0)
                print(f"\nYou: {line}")
            elif turns:
                # scripted run: wait for a possible goodbye, then stop
                try:
                    await read_reply(ws, timeout=12)
                except asyncio.TimeoutError:
                    pass
                return
            else:
                line = input("\nYou: ").strip()
                if not line:
                    continue
            if line.startswith("#"):
                await ws.send(json.dumps({"type": "dtmf", "digit": line[1:2]}))
            else:
                await ws.send(json.dumps({"type": "prompt", "voicePrompt": line, "lang": "en-IN", "last": True}))
            print("FloodLine: ", end="", flush=True)
            _, ended = await read_reply(ws)
            if ended:
                return

asyncio.run(main(sys.argv[1:]))
