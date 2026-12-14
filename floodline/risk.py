"""Pure flood-risk scoring. No network here, so every rule is unit-tested.

Two independent signals are scored on the same 0-4 scale and the worse one wins:

* Rain, using the India Meteorological Department's daily rainfall categories
  (heavy 64.5 mm, very heavy 115.6 mm, extremely heavy 204.5 mm in 24 hours).
* River, comparing the forecast peak discharge (GloFAS, via Open-Meteo) with
  the same river cell's own history over the past five years.
"""
from __future__ import annotations

from dataclasses import dataclass, field

LEVELS = ["none", "low", "moderate", "high", "severe"]
SPOKEN = ["no flood risk expected", "low flood risk", "moderate flood risk",
          "high flood risk", "severe flood risk"]

# IMD 24-hour rainfall categories, in mm.
RAIN_MODERATE = 15.6
RAIN_RATHER_HEAVY = 35.6
RAIN_HEAVY = 64.5
RAIN_VERY_HEAVY = 115.6
RAIN_EXTREMELY_HEAVY = 204.5


def rain_category(mm: float) -> str:
    if mm >= RAIN_EXTREMELY_HEAVY:
        return "extremely heavy"
    if mm >= RAIN_VERY_HEAVY:
        return "very heavy"
    if mm >= RAIN_HEAVY:
        return "heavy"
    if mm >= RAIN_RATHER_HEAVY:
        return "rather heavy"
    if mm >= RAIN_MODERATE:
        return "moderate"
    if mm >= 2.5:
        return "light"
    return "dry"


def rain_level(daily_mm: list[float]) -> int:
    """Score the next few days of forecast rain on the 0-4 scale."""
    days = [d for d in daily_mm if d is not None]
    if not days:
        return 0
    peak = max(days)
    three_day = max(sum(days[i:i + 3]) for i in range(max(1, len(days) - 2)))
    if peak >= RAIN_EXTREMELY_HEAVY:
        level = 4
    elif peak >= RAIN_VERY_HEAVY:
        level = 3
    elif peak >= RAIN_HEAVY:
        level = 2
    elif peak >= RAIN_RATHER_HEAVY:
        level = 1
    else:
        level = 0
    # Several wet days in a row saturate the ground and drains.
    if three_day >= 250:
        level = max(level, 4)
    elif three_day >= 150:
        level = max(level, 3)
    elif three_day >= 90:
        level = max(level, 2)
    return level


def percentile(values: list[float], q: float) -> float:
    xs = sorted(v for v in values if v is not None)
    if not xs:
        raise ValueError("no values")
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def river_level(forecast: list[float], history: list[float]) -> int:
    """Score a forecast peak against this river cell's own history."""
    fc = [v for v in forecast if v is not None]
    hist = [v for v in history if v is not None]
    if not fc or len(hist) < 180:
        return 0
    peak = max(fc)
    if peak <= 0:
        return 0
    if peak >= max(hist):
        return 4
    if peak >= percentile(hist, 0.99):
        return 3
    if peak >= percentile(hist, 0.95):
        return 2
    if peak >= percentile(hist, 0.90):
        return 1
    return 0


@dataclass
class Assessment:
    place: str
    level: int
    rain_level: int
    river_level: int
    reasons: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    @property
    def level_name(self) -> str:
        return LEVELS[self.level]

    def to_dict(self) -> dict:
        return {
            "place": self.place,
            "risk_level": self.level_name,
            "say_it_as": SPOKEN[self.level],
            "risk_score_0_to_4": self.level,
            "rain_score": self.rain_level,
            "river_score": self.river_level,
            "reasons": self.reasons,
            **self.facts,
        }


def combine(place: str, rain_days: list[float], rain_dates: list[str],
            river_fc: list[float] | None, river_hist: list[float] | None,
            river_dates: list[str] | None = None) -> Assessment:
    r = rain_level(rain_days)
    v = river_level(river_fc or [], river_hist or [])
    reasons: list[str] = []
    facts: dict = {}

    days = [(d, mm) for d, mm in zip(rain_dates, rain_days) if mm is not None]
    if days:
        wettest = max(days, key=lambda x: x[1])
        facts["wettest_day"] = wettest[0]
        facts["wettest_day_mm"] = round(wettest[1], 1)
        facts["wettest_day_category"] = rain_category(wettest[1])
        facts["rain_total_next_days_mm"] = round(sum(mm for _, mm in days), 1)
        if r:
            reasons.append(f"{rain_category(wettest[1])} rain on {wettest[0]} "
                           f"({wettest[1]:.0f} mm)")

    fc = [x for x in (river_fc or []) if x is not None]
    hist = [x for x in (river_hist or []) if x is not None]
    if fc and len(hist) >= 180:
        peak = max(fc)
        facts["river_peak_m3s"] = round(peak, 1)
        facts["river_typical_m3s"] = round(percentile(hist, 0.5), 1)
        facts["river_5yr_max_m3s"] = round(max(hist), 1)
        typical = percentile(hist, 0.5)
        facts["river_vs_normal"] = ("well above normal" if peak > 2 * typical else
                                    "above normal" if peak > 1.2 * typical else
                                    "below normal" if peak < 0.8 * typical else "near normal")
        facts["river_trend"] = "rising" if fc[-1] > fc[0] * 1.05 else (
            "falling" if fc[-1] < fc[0] * 0.95 else "steady")
        if river_dates:
            facts["river_peak_day"] = river_dates[fc.index(peak)] if len(river_dates) == len(fc) else None
        if v:
            reasons.append(f"nearby river peaking at {peak:.0f} cubic metres per second, "
                           f"against a typical {percentile(hist, 0.5):.0f}")
    else:
        facts["river"] = "no river gauge cell nearby; rain is the main signal"

    if not reasons:
        reasons.append("no heavy rain and no unusual river levels in the forecast")
    return Assessment(place, max(r, v), r, v, reasons, facts)
