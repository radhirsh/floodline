# FloodLine 🌊📞

**A flood-risk hotline anyone can call from any phone, built on Twilio ConversationRelay and Gemini.**

When a flood is coming, the people at most risk are often the least connected: no smartphone, no data, a weak signal, a language other than English. FloodLine needs none of that. You call a number, say where you live in English, Hindi or Tamil, and within seconds you hear:

- your flood risk for the next seven days (none, low, moderate, high or severe),
- why: the rain coming, and whether the nearest river is above normal,
- what to do now, from fixed, vetted safety steps rather than the model's improvisation,
- and, if you are in danger, the emergency number first, before anything else.

It runs on live open data (Open-Meteo weather and the GloFAS river model), so it works for any town, not just a demo list.

▶️ **Demo video (2:32):** https://youtu.be/lStTPWIGc0s

![FloodLine live dashboard during a call](docs/images/dashboard.png)

*The live dashboard during a call, replaying the week of Cyclone Michaung (Chennai, December 2023): the transcript on the left, every model and tool step with its timing, and the evidence behind the risk level on the right.*

---

## What a call sounds like

> **FloodLine:** Welcome to FloodLine. Tell me the town or area you want to check, and your state. For Hindi, press 2. For Tamil, press 3.
>
> **Caller:** Hello, I stay in Velachery in Chennai. Is there any flood danger this week?
>
> **FloodLine:** There is severe flood risk for Velachery. Very heavy rain on Monday, about three hundred millimetres over the week, and the nearby river is well above normal and rising. If anyone is in danger right now, call 112. Your state disaster helpline is 1070. Follow official evacuation orders immediately. Go to higher ground or a relief camp…
>
> **Caller:** We have my old mother at home. Should we leave?
>
> **FloodLine:** With a severe risk, yes, leave early while it is safe. Do not wait for water to reach your home. Take medicines, documents in a plastic bag, a phone charger, water and a torch…

Press 2 and the whole call switches to Hindi: speech recognition, the voice, and the agent's replies.

> **FloodLine:** पटना में अभी बाढ़ का कोई खतरा नहीं है। आने वाले दिनों में भारी बारिश का अनुमान नहीं है और नदी का जलस्तर सामान्य से नीचे है।…

## How it works

```mermaid
flowchart LR
    caller([Caller on any phone]) -->|PSTN| tw[Twilio number]
    tw -->|POST /twiml| app[FloodLine\nFastAPI]
    tw <-->|ConversationRelay\nWebSocket /ws\nspeech-to-text + text-to-speech| app
    app <-->|streamed tokens\nfunction calls| gem[Gemini\n3.5 Flash-Lite]
    app -->|check_flood_risk| om[(Open-Meteo\ngeocoding · rain forecast\nGloFAS river discharge\nERA5 archive)]
    app -->|safety_advice| adv[[Fixed safety steps\nNDMA-style guidance]]
    app -->|text_me_summary| sms[Twilio SMS]
    app -->|server-sent events| dash[Live dashboard]
```

1. **Twilio answers** the call and our `/twiml` webhook connects it to **ConversationRelay**. Twilio does speech-to-text and text-to-speech; we exchange plain text over a WebSocket.
2. Each final `prompt` from the caller goes to **Gemini** with five tools: `check_flood_risk`, `safety_advice`, `text_me_summary`, `set_language` and `end_call`.
3. **Replies stream**: every chunk Gemini produces is forwarded as a `text` token straight away, so the caller hears the first words while the rest is still being written. The last chunk is sent with `last: true`.
4. **Interruptions are handled.** When the caller talks over the agent, Twilio sends `interrupt` with what was actually heard. FloodLine cancels the reply in flight, trims the history to the words the caller heard, and closes any half-finished tool call, so the model never believes it said something the caller never heard.
5. **The agent hangs up** politely: after the goodbye has had time to play, it sends `end` with hand-off data.

### The risk engine

`check_flood_risk` never asks the model to judge risk. It is plain, tested code ([floodline/risk.py](floodline/risk.py)):

| Signal | Source | Scored against |
|---|---|---|
| **Rain** | Open-Meteo 7-day forecast | India Meteorological Department categories: heavy (64.5 mm/day), very heavy (115.6), extremely heavy (204.5), plus 3-day wet spells that saturate drains |
| **River** | GloFAS river discharge via Open-Meteo | *This river's own five-year history*: above the 90th, 95th, 99th percentile or the five-year maximum |

The worse of the two wins, on a 0–4 scale. Rivers are found by scanning a 5 × 5 grid of GloFAS cells around the caller and keeping the largest flow, so Patna is matched to the Ganges and Guwahati to the Brahmaputra, not a nearby stream. Coastal cities with no river cell (Chennai) fall back to rain, which is what floods them.

### Backtest: would FloodLine have warned people?

[scripts/backtest.py](scripts/backtest.py) replays ten real Indian floods. For each, it runs the same assessment a caller would get "as of" the start of that week, using recorded weather (ERA5) and GloFAS river discharge, and also runs a dry-season week at the same place as a control.

| Flood | Week of | FloodLine said | Rain score | River score | Wettest day | Dry control week |
|---|---|---|---|---|---|---|
| Chennai floods, Dec 2015 | 2015-11-28 | **high** | 2 | 3 | 57.9 mm | none |
| Kerala floods, Aug 2018 | 2018-08-12 | **severe** | 3 | 4 | 104.9 mm | none |
| Patna urban flood, Sep 2019 | 2019-09-25 | **severe** | 4 | 3 | 147.5 mm | none |
| Assam floods, Jun 2022 | 2022-06-12 | **high** | 2 | 3 | 71.9 mm | none |
| Silchar floods, Jun 2022 | 2022-06-15 | **high** | 3 | 0 | 58.4 mm | none |
| Bengaluru floods, Sep 2022 | 2022-09-01 | **moderate** | 0 | 2 | 12.7 mm | none |
| Himachal floods, Jul 2023 | 2023-07-07 | **high** | 3 | 2 | 86.8 mm | none |
| Cyclone Michaung, Dec 2023 | 2023-12-01 | **severe** | 4 | 4 | 255.8 mm | none |
| Wayanad landslides, Jul 2024 | 2024-07-26 | **moderate** | 2 | 2 | 55.3 mm | none |
| Vijayawada floods, Sep 2024 | 2024-08-29 | **severe** | 4 | 2 | 186.0 mm | none |

**10 of 10 floods flagged moderate or worse; 0 false alarms in 10 dry control weeks.** Scores run from 0 to 4, and the higher of rain and river sets the level.

Read this honestly. Ten events is a small sample, and dry-season controls are the easy case: a fair next test is wet-season weeks that did *not* flood. Two rows show the limits. In Bengaluru the coarse reanalysis saw only 12.7 mm of a local cloudburst, and only the river signal caught it. Wayanad's landslides came out as moderate, not severe. The replay uses weather that was actually recorded, so it tests the risk rules, not forecast skill: in real use the rain numbers come from a forecast, which can be wrong. Coarse reanalysis rain also under-counts very local cloudbursts.

You can put the whole hotline in replay mode (`FLOODLINE_AS_OF=2023-12-01`) to demo a real flood week on a dry day. The agent then says once, at the start, that it is a replay, and the dashboard shows a replay badge.

## Safety by design

- **The emergency number comes first, guaranteed by code.** If the caller's words signal danger (trapped, water inside the house, "help me", and the same in Hindi and Tamil), the *server* says "call 112 right now" before Gemini says anything. Asking the model to do this was not reliable enough: in testing it once opened with a replay notice instead.
- **No improvised safety advice.** Safety steps come only from the `safety_advice` tool ([floodline/advice.py](floodline/advice.py)), and the system prompt forbids inventing them. This was a real failure in testing: Gemini once answered "what should my family do?" with its own tips. The prompt now routes every follow-up safety question back through the tool.
- **No invented numbers.** Rain, river levels and risk come from tools. If data is missing, the agent says so ("river data unavailable; this answer uses rain only").
- **Always "a forecast, follow IMD and your state authority".** FloodLine supports official warnings; it does not replace them.
- **Every request is verified as Twilio's.** `/twiml`, `/connect-action` and the `/ws` handshake check `X-Twilio-Signature`. Unsigned mode exists only for the local simulator, and the server ignores it on any public host.
- **Privacy.** Phone numbers are masked on the dashboard (`•••• 1234`), the dashboard requires a token, and no call content is written to disk.

## Run it

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows; use bin/activate elsewhere
pip install -r requirements.txt
cp .env.example .env                                 # add GEMINI_API_KEY (free from Google AI Studio)
```

### Without a phone: the call simulator

[scripts/call_sim.py](scripts/call_sim.py) speaks the ConversationRelay protocol exactly as Twilio does (`setup`, `prompt`, `dtmf`), so the whole agent runs locally:

```bash
# .env: ALLOW_UNSIGNED=1   (local only)
uvicorn floodline.server:app --port 8080
python scripts/call_sim.py                                # type your side of the call
python scripts/call_sim.py "#2" "मैं पटना में रहता हूँ"      # "#2" presses 2 (Hindi)
```

Open `http://localhost:8080/dashboard?token=<DASHBOARD_TOKEN>` to watch the call live.

### With a real phone number

1. Get a Twilio phone number. ConversationRelay needs an upgraded account: see Twilio's hackathon promo code.
2. Expose the server over HTTPS, for example with a free Cloudflare quick tunnel: `cloudflared tunnel --url http://localhost:8080`.
3. In `.env` set `PUBLIC_HOST` to the tunnel host (no `https://`), `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN`, and `ALLOW_UNSIGNED=0`.
4. In the Twilio console, under the number's voice configuration, set **A call comes in** to `https://<PUBLIC_HOST>/twiml` (HTTP POST).
5. Call the number.

### Tests

```bash
pytest -q
```

22 tests, no network: the IMD rain thresholds, the river percentiles, the safety rules, and the full ConversationRelay protocol with a scripted model (streamed tokens and `last`, tool calls, partial prompts ignored, DTMF language switch, `end`, interruption repair, and signature checks on `/twiml` and `/ws`).

## Project layout

```
floodline/
  server.py      FastAPI: /twiml, /ws (ConversationRelay), /dashboard, /events
  agent.py       Gemini streaming + tool loop, system prompt, tools
  data.py        Open-Meteo geocoding, rain, GloFAS rivers, replay mode
  risk.py        pure scoring rules (IMD rain categories, river percentiles)
  advice.py      fixed safety steps
  dashboard.html live call view
scripts/
  call_sim.py    talk to FloodLine without a phone
  backtest.py    replay ten real floods plus control weeks
tests/           pytest
```

## Data and credits

- Weather, geocoding and ERA5 archive: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
- River discharge: [GloFAS](https://www.globalfloods.eu/), Copernicus Emergency Management Service, via the Open-Meteo Flood API.
- Fallback geocoding: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (Nominatim).
- Rainfall categories: India Meteorological Department.

## Limits

FloodLine is a forecast-based helper, not an official warning system. GloFAS cells are about 5 km wide, so small urban streams and drains are invisible to it. Rain forecasts at a single point can miss local cloudbursts. Hindi and Tamil depend on Twilio's speech providers for those languages.

## License

MIT
