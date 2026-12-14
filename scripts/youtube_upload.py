"""Upload the demo MP4 to YouTube through YouTube Studio (visible browser, you sign in).

Usage: python scripts/youtube_upload.py --profile DIR [--visibility PUBLIC|UNLISTED]
Prints the video URL. Screenshots of each step go to --debug-dir if something fails.
"""
import argparse
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
VIDEO = ROOT / "out" / "floodline-demo-final.mp4"
TITLE = "FloodLine: a flood-risk hotline anyone can call (Twilio ConversationRelay + Gemini)"
DESCRIPTION = """FloodLine is a flood-risk hotline anyone can call from any phone, built for the Twilio Voice AI Hackathon with Twilio ConversationRelay and Google Gemini.

Say your town in English, Hindi or Tamil and hear your 7-day flood risk, the reason (rain and the nearest river against its own 5-year history), and what to do. If anyone is in danger, the server says "call 112" before the model says anything.

In this video: real FloodLine replies over the ConversationRelay WebSocket protocol from a call simulator, with synthesized voices. Replay mode: the week of Cyclone Michaung, Chennai, December 2023, using recorded weather. Pauses while the model and data load are shortened to one second in the edit.

Backtest: 10 of 10 real Indian floods (2015-2024) flagged moderate or worse, 0 false alarms in 10 dry weeks.

Code: https://github.com/radhirsh/floodline
Data: Open-Meteo (CC BY 4.0), GloFAS / Copernicus EMS, OpenStreetMap.
A forecast helper, not an official warning: always follow IMD and your state disaster authority.
#twilio #voiceai #gemini"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--visibility", default="PUBLIC", choices=["PUBLIC", "UNLISTED"])
    ap.add_argument("--debug-dir", default=".")
    args = ap.parse_args()
    dbg = Path(args.debug_dir)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            args.profile, executable_path=EDGE, headless=False, viewport={"width": 1400, "height": 950},
            ignore_default_args=["--enable-automation"], args=["--disable-blink-features=AutomationControlled"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto("https://studio.youtube.com/")
            deadline = time.time() + 20 * 60
            last = ""
            while "studio.youtube.com/channel/UC" not in page.url:
                if page.url != last:
                    last = page.url
                    print("waiting on", last.split("?")[0][:90], flush=True)
                if time.time() > deadline:
                    raise SystemExit("Timed out waiting for YouTube sign-in.")
                if "studio.youtube.com" in page.url and "/channel/" not in page.url and "accounts.google" not in page.url:
                    page.wait_for_timeout(4000)
                    if "/channel/" not in page.url:
                        page.goto("https://studio.youtube.com/")  # re-enter Studio after sign-in
                page.wait_for_timeout(2000)
            channel = page.url.split("/channel/")[1].split("/")[0]
            print("signed in, channel", channel, flush=True)

            page.goto(f"https://studio.youtube.com/channel/{channel}/videos/upload?d=ud")
            page.wait_for_selector("input[type=file]", state="attached", timeout=60_000)
            page.set_input_files("input[type=file]", str(VIDEO))
            print("file selected", flush=True)

            title = page.locator("#title-textarea #textbox")
            title.wait_for(timeout=120_000)
            title.click(); page.keyboard.press("Control+A"); page.keyboard.type(TITLE)
            desc = page.locator("#description-textarea #textbox")
            desc.click(); page.keyboard.type(DESCRIPTION)
            page.locator('tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]').click()
            print("details filled", flush=True)

            for _ in range(3):
                page.locator("#next-button").click()
                page.wait_for_timeout(2500)
            page.locator(f'tp-yt-paper-radio-button[name="{args.visibility}"]').click()
            print("visibility", args.visibility, flush=True)

            link = page.locator("span.video-url-fadeable a, a.ytcp-video-info").first
            link.wait_for(timeout=120_000)
            url = link.get_attribute("href") or link.inner_text()
            # wait for the upload itself to finish before publishing
            done = page.locator("#done-button")
            t0 = time.time()
            while done.get_attribute("aria-disabled") == "true" and time.time() - t0 < 900:
                page.wait_for_timeout(3000)
            done.click()
            page.wait_for_timeout(6000)
            page.screenshot(path=str(dbg / "yt_done.png"))
            print("VIDEO_URL", url, flush=True)
        except Exception as e:
            page.screenshot(path=str(dbg / "yt_error.png"))
            print("ERROR", type(e).__name__, str(e)[:300], flush=True)
            page.wait_for_timeout(5000)
        finally:
            ctx.close()


if __name__ == "__main__":
    main()
