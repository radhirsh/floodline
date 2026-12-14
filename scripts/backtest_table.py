"""Render docs/backtest.json as a Markdown table (pasted into the README)."""
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
d = json.loads((root / "docs" / "backtest.json").read_text(encoding="utf-8"))
lines = ["| Flood | Week of | FloodLine said | Rain score | River score | Wettest day | Dry control week |",
         "|---|---|---|---|---|---|---|"]
for r in d["rows"]:
    f, c = r["flood"], r["control"]
    lines.append(f"| {r['event']} | {r['flood_week']} | **{f['level']}** | {f['rain']} | {f['river']} "
                 f"| {f['wettest_mm']} mm | {c['level']} |")
s = d["summary"]
lines += ["", f"**{s['flagged_moderate_or_worse']} of {s['events']} floods flagged moderate or worse; "
              f"{s['control_false_alarms']} false alarms in {s['events']} dry control weeks.** "
              "Scores run from 0 to 4, and the higher of rain and river sets the level."]
table = "\n".join(lines)
readme = root / "README.md"
text = readme.read_text(encoding="utf-8")
if "BACKTEST_TABLE" in text:
    readme.write_text(text.replace("BACKTEST_TABLE", table), encoding="utf-8")
print(table)
