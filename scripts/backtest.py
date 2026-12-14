"""Backtest the risk engine on real Indian floods, plus dry control weeks.

For each event, run the same assessment FloodLine runs on a call, "as of" the
start of the flood week, using recorded weather (Open-Meteo ERA5 archive) and
GloFAS river discharge. A control week at the same place in the dry season
checks that the line does not cry wolf.

    python scripts/backtest.py            # prints a table, writes docs/backtest.json
"""
import asyncio
import datetime as dt
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import floodline.data as data  # noqa: E402
from floodline.data import assess  # noqa: E402

data.RETRY_WAITS = [20, 40, 60, 120, 180]  # Open-Meteo free tier: be patient, not fast

EVENTS = [
    # (name, place, region, flood week start, dry control week start)
    ("Chennai floods, Dec 2015", "Chennai", "Tamil Nadu", "2015-11-28", "2016-03-01"),
    ("Kerala floods, Aug 2018", "Kochi", "Kerala", "2018-08-12", "2019-02-10"),
    ("Patna urban flood, Sep 2019", "Patna", "Bihar", "2019-09-25", "2020-02-01"),
    ("Assam floods, Jun 2022", "Guwahati", "Assam", "2022-06-12", "2023-01-15"),
    ("Silchar floods, Jun 2022", "Silchar", "Assam", "2022-06-15", "2023-01-15"),
    ("Bengaluru floods, Sep 2022", "Bengaluru", "Karnataka", "2022-09-01", "2023-02-01"),
    ("Himachal floods, Jul 2023", "Mandi", "Himachal Pradesh", "2023-07-07", "2023-11-20"),
    ("Cyclone Michaung, Dec 2023", "Chennai", "Tamil Nadu", "2023-12-01", "2024-03-01"),
    ("Wayanad landslides, Jul 2024", "Wayanad", "Kerala", "2024-07-26", "2025-01-20"),
    ("Vijayawada floods, Sep 2024", "Vijayawada", "Andhra Pradesh", "2024-08-29", "2025-02-01"),
]


async def run_one(client, place, region, day):
    _, a = await assess(place, region, client=client, as_of=dt.date.fromisoformat(day))
    d = a.to_dict()
    return {"level": d["risk_level"], "score": d["risk_score_0_to_4"], "rain": d["rain_score"],
            "river": d["river_score"], "wettest_mm": d.get("wettest_day_mm"),
            "wettest_day": d.get("wettest_day"), "river_peak": d.get("river_peak_m3s"),
            "river_typical": d.get("river_typical_m3s"), "reasons": d["reasons"],
            "river_note": d.get("river")}


async def main():
    rows = []
    async with httpx.AsyncClient(timeout=60) as client:
        for name, place, region, flood, dry in EVENTS:
            f = await run_one(client, place, region, flood)
            await asyncio.sleep(15)
            c = await run_one(client, place, region, dry)
            await asyncio.sleep(15)
            rows.append({"event": name, "place": f"{place}, {region}", "flood_week": flood,
                         "control_week": dry, "flood": f, "control": c})
            print(f"{name:32s} flood={f['level']:8s} (rain {f['rain']}, river {f['river']}, "
                  f"max {f['wettest_mm']} mm)   control={c['level']}"
                  + ("   [river unavailable]" if "unavailable" in str(f["river_note"]) + str(c["river_note"]) else ""),
                  flush=True)
    hits = sum(r["flood"]["score"] >= 2 for r in rows)
    false_alarms = sum(r["control"]["score"] >= 2 for r in rows)
    summary = {"events": len(rows), "flagged_moderate_or_worse": hits,
               "control_false_alarms": false_alarms}
    print(json.dumps(summary))
    out = Path(__file__).resolve().parents[1] / "docs" / "backtest.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")

asyncio.run(main())
