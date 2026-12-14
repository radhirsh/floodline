"""Print a live assessment: python scripts/try_assess.py Patna Bihar"""
import asyncio
import json
import sys
import time

from floodline.data import assess


async def main():
    place = sys.argv[1] if len(sys.argv) > 1 else "Patna"
    region = sys.argv[2] if len(sys.argv) > 2 else None
    t = time.perf_counter()
    _, a = await assess(place, region)
    d = a.to_dict()
    d.pop("rain_by_day_mm", None)
    print(json.dumps(d, indent=1))
    print(f"{time.perf_counter() - t:.2f}s")

asyncio.run(main())
