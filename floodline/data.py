"""Live data from Open-Meteo: free, no API key, no account.

* Geocoding: https://open-meteo.com/en/docs/geocoding-api
* Rain forecast: https://open-meteo.com/en/docs
* River discharge (GloFAS): https://open-meteo.com/en/docs/flood-api
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import time

import httpx

from .risk import Assessment, combine

GEO = "https://geocoding-api.open-meteo.com/v1/search"
WX = "https://api.open-meteo.com/v1/forecast"
FLOOD = "https://flood-api.open-meteo.com/v1/flood"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
NOMINATIM = "https://nominatim.openstreetmap.org/search"  # fallback only, well under 1 request/second

_cache: dict[tuple, tuple[float, object]] = {}
CACHE_SEC = 1800


def _cached(key):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SEC:
        return hit[1]
    return None


def _store(key, value):
    _cache[key] = (time.monotonic(), value)
    return value


class PlaceNotFound(Exception):
    pass


# Short waits keep a live call responsive; the backtest raises these.
RETRY_WAITS = [2, 5]


async def _get(client: httpx.AsyncClient, url: str, **kw) -> httpx.Response:
    """GET with retries on rate limits and server errors (Open-Meteo weights long ranges heavily)."""
    for wait in [*RETRY_WAITS, None]:
        try:
            r = await client.get(url, **kw)
            if r.status_code not in (429, 500, 502, 503, 504):
                r.raise_for_status()
                return r
        except httpx.TransportError:
            if wait is None:
                raise
        if wait is None:
            r.raise_for_status()
        await asyncio.sleep(wait)
    raise RuntimeError("unreachable")


async def geocode(client: httpx.AsyncClient, place: str, region: str | None = None,
                  country_code: str | None = "IN") -> dict:
    """Find a place. Tries the caller's country first, then anywhere."""
    key = ("geo", place.lower(), (region or "").lower(), country_code)
    if (hit := _cached(key)) is not None:
        return hit
    names = [place] + [p.strip() for p in place.split(",") if p.strip() and p.strip() != place]
    for cc in ([country_code, None] if country_code else [None]):
        for name in names:
            params = {"name": name, "count": 10, "language": "en", "format": "json"}
            if cc:
                params["countryCode"] = cc
            r = await _get(client, GEO, params=params)
            r.raise_for_status()
            results = r.json().get("results") or []
            if not results:
                continue
            if region:
                reg = region.lower()
                hits = [x for x in results if reg in " ".join(
                    str(x.get(k, "")) for k in ("admin1", "admin2", "admin3", "country")).lower()]
                results = hits or results
            best = max(results, key=lambda x: x.get("population") or 0) if not region else results[0]
            out = {
                "name": best["name"],
                "admin1": best.get("admin1"),
                "country": best.get("country"),
                "country_code": best.get("country_code"),
                "latitude": best["latitude"],
                "longitude": best["longitude"],
                "timezone": best.get("timezone") or "auto",
            }
            return _store(key, out)
    # Districts and neighbourhoods are missing from Open-Meteo's index: ask OpenStreetMap.
    q = ", ".join(x for x in (place, region) if x)
    r = await client.get(NOMINATIM, params={"q": q, "format": "jsonv2", "limit": 1,
                                            "addressdetails": 1, "accept-language": "en"},
                         headers={"User-Agent": "FloodLine/0.1 (voice flood-risk hotline demo)"})
    if r.status_code == 200 and (hits := r.json()):
        h = hits[0]
        addr = h.get("address", {})
        out = {
            "name": h.get("name") or place,
            "admin1": addr.get("state"),
            "country": addr.get("country"),
            "country_code": (addr.get("country_code") or "").upper(),
            "latitude": float(h["lat"]),
            "longitude": float(h["lon"]),
            "timezone": "auto",
        }
        return _store(key, out)
    raise PlaceNotFound(place)


def replay_date() -> dt.date | None:
    """FLOODLINE_AS_OF=2023-12-02 replays a past week from recorded weather."""
    v = os.environ.get("FLOODLINE_AS_OF", "").strip()
    return dt.date.fromisoformat(v) if v else None


async def rain_forecast(client: httpx.AsyncClient, lat: float, lon: float,
                        as_of: dt.date | None = None) -> dict:
    key = ("wx", round(lat, 2), round(lon, 2), as_of)
    if (hit := _cached(key)) is not None:
        return hit
    if as_of:
        r = await _get(client, ARCHIVE, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "daily": "precipitation_sum",
            "start_date": as_of.isoformat(), "end_date": (as_of + dt.timedelta(days=6)).isoformat(),
        })
    else:
        r = await _get(client, WX, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 7,
            "daily": "precipitation_sum",
        })
    r.raise_for_status()
    d = r.json()["daily"]
    return _store(key, {"dates": d["time"], "mm": d["precipitation_sum"]})


async def river(client: httpx.AsyncClient, lat: float, lon: float,
                as_of: dt.date | None = None) -> dict | None:
    """Forecast and five-year history for the main river channel near a point.

    GloFAS cells are 0.05 degrees. The nearest cell is often a small stream, so
    scan a 5 x 5 neighbourhood and keep the cell with the largest flow.
    """
    key = ("river", round(lat, 2), round(lon, 2), as_of)
    if (hit := _cached(key)) is not None:
        return hit
    step = 0.05
    lats, lons = [], []
    for i in range(-2, 3):
        for j in range(-2, 3):
            lats.append(round(lat + i * step, 4))
            lons.append(round(lon + j * step, 4))
    window = ({"start_date": as_of.isoformat(), "end_date": (as_of + dt.timedelta(days=6)).isoformat()}
              if as_of else {"forecast_days": 7})
    r = await _get(client, FLOOD, params={
        "latitude": ",".join(map(str, lats)), "longitude": ",".join(map(str, lons)),
        "daily": "river_discharge", "cell_selection": "land", **window,
    })
    r.raise_for_status()
    data = r.json()
    cells = data if isinstance(data, list) else [data]
    best, best_mean = None, 0.0
    for c in cells:
        vals = [v for v in c.get("daily", {}).get("river_discharge", []) if v is not None]
        if vals and (m := sum(vals) / len(vals)) > best_mean:
            best, best_mean = c, m
    if best is None or best_mean < 1.0:
        return _store(key, None)

    blat, blon = best["latitude"], best["longitude"]
    end = (as_of or dt.date.today()) - dt.timedelta(days=1)
    start = end - dt.timedelta(days=5 * 365)
    h = await _get(client, FLOOD, params={
        "latitude": blat, "longitude": blon, "daily": "river_discharge",
        "start_date": start.isoformat(), "end_date": end.isoformat(),
    })
    h.raise_for_status()
    hist = h.json()["daily"]["river_discharge"]
    return _store(key, {
        "latitude": blat, "longitude": blon,
        "dates": best["daily"]["time"], "forecast": best["daily"]["river_discharge"],
        "history": hist,
    })


async def assess(place: str, region: str | None = None,
                 client: httpx.AsyncClient | None = None,
                 as_of: dt.date | None = None) -> tuple[dict, Assessment]:
    own = client is None
    client = client or httpx.AsyncClient(timeout=30)
    as_of = as_of or replay_date()
    try:
        geo = await geocode(client, place, region)
        rain, riv = await asyncio.gather(
            rain_forecast(client, geo["latitude"], geo["longitude"], as_of),
            river(client, geo["latitude"], geo["longitude"], as_of),
            return_exceptions=True,
        )
        if isinstance(rain, Exception):
            raise rain
        river_failed = isinstance(riv, Exception)
        if river_failed:
            riv = None
        label = ", ".join(x for x in (geo["name"], geo.get("admin1")) if x)
        a = combine(label, rain["mm"], rain["dates"],
                    riv["forecast"] if riv else None,
                    riv["history"] if riv else None,
                    riv["dates"] if riv else None)
        a.facts["latitude"] = geo["latitude"]
        a.facts["longitude"] = geo["longitude"]
        a.facts["country"] = geo.get("country")
        a.facts["rain_by_day_mm"] = dict(zip(rain["dates"], rain["mm"]))
        if river_failed:
            a.facts["river"] = "river data unavailable right now; this answer uses rain only"
        if as_of:
            a.facts["replay_of_week_starting"] = as_of.isoformat()
            a.facts["replay_note"] = "replay of recorded weather for a past week, not a live forecast"
        return geo, a
    finally:
        if own:
            await client.aclose()
