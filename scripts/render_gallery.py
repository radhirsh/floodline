"""Render the Devpost gallery images (3:2) from docs/gallery.html."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
rows = json.loads((root / "docs" / "backtest.json").read_text(encoding="utf-8"))["rows"]
html = (root / "docs" / "gallery.html").read_text(encoding="utf-8").replace("ROWS", json.dumps(rows))
tmp = root / "docs" / "_gallery_rendered.html"
tmp.write_text(html, encoding="utf-8")
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1500, "height": 1000})
    pg.goto(tmp.as_uri())
    pg.wait_for_timeout(500)
    for sid, name in (("arch", "architecture.png"), ("backtest", "backtest.png")):
        pg.locator(f"#{sid}").screenshot(path=str(root / "docs" / "images" / name))
    b.close()
tmp.unlink()
print("ok")
