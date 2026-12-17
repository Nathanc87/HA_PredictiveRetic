"""Weather fusion and conservative precipitation guard, independent of HA."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from datetime import timedelta
from statistics import mean

HOUR = 3600
FIELDS = ("temperature", "humidity", "wind", "high", "low")
CONDITIONS = {"sunny", "clear-night", "partlycloudy", "cloudy", "fog", "hail",
              "lightning", "lightning-rainy", "pouring", "rainy", "snowy",
              "snowy-rainy", "windy", "windy-variant", "exceptional"}


def condition(value):
    return value if isinstance(value, str) and value in CONDITIONS else None


def combine(rows, mode, fields=FIELDS):
    """One contribution per provider/field. Missing is never a zero."""
    out = {}
    for key in fields:
        values = [r[key] for r in rows if r.get(key) is not None]
        out[key] = round(mean(values) if mode == "average" else values[0], 2) if values else None
    values = [condition(r.get("condition")) for r in rows]
    values = [v for v in values if v]
    # Counter preserves insertion order, so primary provider breaks vote ties.
    out["condition"] = Counter(values).most_common(1)[0][0] if mode == "average" and values else (values[0] if values else None)
    return out


def _indexed(rows):
    rows = sorted(rows, key=lambda r: r["start"])
    return ([r["start"] for r in rows], rows)


def _at(index, t):
    starts, rows = index
    i = bisect_right(starts, t) - 1
    return rows[i] if i >= 0 and t < rows[i]["end"] else {}


def merge_forecasts(providers, mode):
    """Align providers on interval boundaries, using hourly over daily per field.

    Daily-only providers contribute once, not once per repeated daily entry.
    Rain stays out of this fusion; its separate guard compares full totals.
    """
    indexes = []
    boundaries = set()
    for p in providers:
        hourly, daily = p.get("hourly", []), p.get("daily", [])
        indexes.append((_indexed(hourly), _indexed(daily)))
        for r in hourly + daily:
            boundaries.update((r["start"], r["end"]))
    boundaries = sorted(boundaries)
    result = []
    for start, end in zip(boundaries, boundaries[1:]):
        mid = (start + end) / 2
        rows = []
        for hourly, daily in indexes:
            h, d = _at(hourly, mid), _at(daily, mid)
            if h or d:
                rows.append({k: h.get(k) if h.get(k) is not None else d.get(k)
                             for k in (*FIELDS, "condition")})
        if rows:
            result.append({"start": start, "end": end, **combine(rows, mode)})
    return result


def _hourly_rain(rows, start, end):
    """Sum only continuously covered intervals from a single provider."""
    by_start = {r["start"]: r for r in rows if r["start"] < end and r["end"] > start}
    cursor, total = start, 0.0
    for r in sorted(by_start.values(), key=lambda p: p["start"]):
        a, b = max(start, r["start"]), min(end, r["end"])
        if r.get("rain") is None or abs(a-cursor) > 2 or b <= a:
            return None
        total += r["rain"] * (b-a) / (r["end"]-r["start"])
        cursor = b
    return round(total, 2) if by_start and abs(cursor-end) <= 2 else None


def daily_rain(provider, start, end):
    daily = [r["rain"] for r in provider.get("daily", [])
             if r["start"] <= start and r["end"] >= end and r.get("rain") is not None]
    hourly = _hourly_rain(provider.get("hourly", []), start, end)
    values = daily + ([hourly] if hourly is not None else [])
    return max(values) if values else None


def conservative_rain(providers, midnight, next_midnight, slot, sensor=None):
    """Never dilute a wet forecast. Accept only complete per-source totals."""
    values = [sensor] if sensor is not None else []
    for p in providers:
        for v in (daily_rain(p, midnight, next_midnight),
                  _hourly_rain(p.get("hourly", []), slot, slot + 24*HOUR)):
            if v is not None:
                values.append(v)
    return round(max(values), 2) if values else None


def daily_strip(providers, mode, now, days=7):
    """Seven local-day cards; gaps are explicit, not clear/sunny by default."""
    first = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for i in range(days):
        day = first + timedelta(days=i)
        start, end = day.timestamp(), (day+timedelta(days=1)).timestamp()
        rows, rains = [], []
        for p in providers:
            daily = next((r for r in p.get("daily", []) if r["start"] <= start and r["end"] >= end), {})
            hourly = [r for r in p.get("hourly", []) if start <= r["start"] < end]
            if not daily and not hourly:
                continue
            temperatures = [r["temperature"] for r in hourly if r.get("temperature") is not None]
            # If an hourly-only forecast has a partial day, its range describes
            # the forecast hours, not necessarily the full-day high/low.
            r = dict(daily)
            if hourly:
                if r.get("high") is None and temperatures:
                    r["high"] = max(temperatures)
                if r.get("low") is None and temperatures:
                    r["low"] = min(temperatures)
                for key in ("humidity", "wind"):
                    values = [h[key] for h in hourly if h.get(key) is not None]
                    if r.get(key) is None and values:
                        r[key] = mean(values)
                if r.get("condition") is None:
                    daylight = [h for h in hourly if h.get("condition") not in (None, "clear-night")]
                    r["condition"] = combine(daylight or hourly, "average", ())["condition"]
            rows.append(r)
            rain = daily_rain(p, start, end)
            if rain is not None:
                rains.append(rain)
        out.append({"t": start, "date": day.date().isoformat(), **combine(rows, mode),
                    "rain": round(max(rains), 2) if rains else None, "sources": len(rows)})
    return out
