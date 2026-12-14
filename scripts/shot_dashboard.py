"""Open the dashboard, run a simulated call, screenshot the result.

    python scripts/shot_dashboard.py docs/images/dashboard.png "turn one" "turn two"
"""
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
load_dotenv(root / ".env")
out = Path(sys.argv[1])
turns = sys.argv[2:]
out.parent.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    page = b.new_page(viewport={"width": 1440, "height": 860}, device_scale_factor=1.5)
    page.goto(f"http://127.0.0.1:8080/dashboard?token={os.environ['DASHBOARD_TOKEN']}")
    page.wait_for_timeout(1000)
    subprocess.run([sys.executable, str(root / "scripts" / "call_sim.py"), *turns],
                   check=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    page.wait_for_timeout(1500)
    page.screenshot(path=str(out))
    b.close()
print(out)
