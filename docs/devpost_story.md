## Inspiration

Every monsoon, the same story plays out in India. Chennai in 2015 and again with Cyclone Michaung in 2023, Kerala in 2018, Assam almost every June. The warnings exist: the India Meteorological Department issues them and river models forecast them days ahead. But they live in apps, websites and English-language bulletins. The people most at risk often have a basic phone, little data, a weak signal at the worst moment, and speak Hindi, Tamil or another language.

A phone call needs none of that. So I asked a simple question: **what if anyone could call a number, say where they live, and hear their flood risk and what to do, in their own language, in seconds?**

## What it does

FloodLine is a voice hotline. You call, say your town or neighbourhood, and FloodLine tells you:

- your **flood risk for the next seven days**, from none to severe;
- **why**: the rain coming, and whether the nearest river is above its normal level;
- **what to do**, from a fixed set of vetted safety steps;
- and, if anyone is in danger, **to call 112 first**, before anything else.

Press 2 for Hindi or 3 for Tamil, or just ask, and the whole call switches: speech recognition, voice and answers. Ask "should we leave?" or "I'm driving", and FloodLine gives the steps for that situation. Ask for a text and it sends you the summary and emergency numbers by SMS.

It runs on **live open data** for any town: Open-Meteo forecasts and the GloFAS river model. Behind it is a **live dashboard** that shows every call as it happens: the transcript, each model and tool step with its timing, and the evidence behind the risk level.

## How I built it

- **Twilio ConversationRelay** does the voice: speech-to-text, text-to-speech, barge-in and keypad presses. My `/twiml` webhook connects each call to a WebSocket, and from there it is all text.
- **FastAPI** serves the webhook, the ConversationRelay WebSocket, and the dashboard over server-sent events.
- **Gemini (3.5 Flash-Lite)** runs the conversation with five tools: `check_flood_risk`, `safety_advice`, `text_me_summary`, `set_language` and `end_call`. Replies **stream**: every chunk is sent to Twilio as a `text` token straight away, so the caller hears the first words while the rest is still being written.
- **The risk engine is plain, tested Python, not the model.**
  - **Rain** is scored with IMD's own categories: heavy is 64.5 mm a day, very heavy 115.6, extremely heavy 204.5. Three-day wet spells count too.
  - **Rivers** are scored against *their own* five-year history, using the 90th, 95th and 99th percentiles and the five-year maximum.
  - To find the right river, FloodLine scans a 5 × 5 grid of GloFAS cells and keeps the biggest flow. Patna gets the Ganges and Guwahati the Brahmaputra, not a nearby ditch.
- **Interruptions are handled properly.** When a caller talks over FloodLine, Twilio reports exactly what they heard. I cancel the reply in flight, trim the conversation history to the words the caller actually heard, and close any half-finished tool call. The model never believes it said something the caller didn't hear.
- **Security:** every webhook and the WebSocket handshake are verified with `X-Twilio-Signature`. The dashboard needs a token, and phone numbers are masked.

### Would it have warned people? A backtest

I didn't want to just claim it works. FloodLine has a **replay mode**: it answers "as of" any past date using recorded weather. I replayed **ten real Indian floods** from 2015 to 2024, each next to a dry week at the same place:

- **10 of 10 floods were flagged moderate or worse.** Cyclone Michaung's 256 mm day in Chennai came out *severe*.
- **0 of 10 dry weeks raised a false alarm.**

I'm careful with this result. Ten events is a small sample. Dry weeks are the easy control. And replaying recorded rain tests my rules, not forecast accuracy. It is still the honest first test, and it is in the repo for anyone to rerun.

## Challenges I ran into

- **Keeping the model from improvising safety advice.** In testing, Gemini once answered "what should my family do?" with its own tips. They sounded fine, but they weren't vetted. I changed the design so safety steps can *only* come from the `safety_advice` tool, and every follow-up question goes back through it.
- **"Call 112" first, every time.** At first I asked the model to put the emergency number first. In testing it sometimes opened with something else, once with only a replay notice. A prompt is not a guarantee, so the server now listens for danger words itself (trapped, water inside the house, "help me", and the same in Hindi and Tamil) and says "call 112 right now" *before* Gemini answers. The dashboard marks every time this rule fires.
- **Finding the right river.** The nearest river cell to a city is often a small stream. The grid scan fixed it.
- **Free-tier limits.** Open-Meteo weights long history requests heavily, and my first backtest run silently lost river data to rate limits. Now FloodLine retries, and if river data is still missing it tells the caller ("this answer uses rain only") instead of pretending.
- **Writing for the ear.** No lists, no symbols, numbers said as words, dates as weekdays, and the most urgent thing first.

## Accomplishments I'm proud of

- A caller in danger hears **"call 112"** in the first sentence, enforced by code, not by the prompt.
- **English, Hindi and Tamil** in one call, switched by voice or keypad.
- **Risk you can audit**: every level comes with its evidence, and the rules are unit-tested.
- **22 automated tests** covering the full ConversationRelay protocol with a scripted model: streaming and `last`, partial prompts, keypad presses, `end`, interruption repair and signature checks.

## What I learned

Voice changes everything about agent design. Latency is felt, so streaming matters. Interruptions are normal, so the history has to match what was actually heard. Above all, in a safety setting the model should **talk**, and tested code and vetted text should **decide**.

## What's next

- More languages: Bengali, Telugu, Marathi and Assamese cover most flood-prone regions.
- **Outbound alerts**: call back registered numbers when their area turns high or severe.
- Official IMD district warnings and shelter locations as extra tools.
- A wet-season backtest: weeks with heavy rain that did *not* flood, to measure false alarms honestly.

*Built solo by Sridhar Sukumar, Senior AI Automation Engineer.*
