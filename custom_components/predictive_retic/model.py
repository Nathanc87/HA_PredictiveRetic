"""Pure-Python learning and planning. No Home Assistant imports."""
from __future__ import annotations

import csv
import io
import math
from bisect import bisect_left
from datetime import datetime, timedelta
from statistics import median, mean

DAY = 86400
HOUR = 3600
FEATURES = ("temperature", "humidity", "wind")
SCALES = (5.0, 20.0, 10.0)
MAX_ROWS = 3 * 366 * 24
MAX_ZONE_MINUTES = 30


def number(value, low=None, high=None):
    """Never coerce unavailable measurements to zero."""
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
        return None
    return value


def stamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def average(values):
    valid = [v for v in values if v is not None]
    return mean(valid) if valid else None


def defaults():
    return {
        "name": "Garden", "weather": "", "weather_sources": [], "weather_mode": "average", "rain_forecast": "", "rain_actual": "",
        "interlock": "", "master": "", "enabled": False, "predictive": True, "evening_enabled": False, "evening_time": "19:00", "evening_minutes": 10, "default_minutes": 15,
        "days": [2, 5], "time": "06:30", "rain_limit": 4.0,
        "stale_hours": 48, "settle_hours": 12, "areas": [], "zones": [],
    }


def validate_config(config):
    """Bound every actuator-bearing setting, even if the UI is bypassed."""
    c = defaults()
    c.update(config)
    if not isinstance(c["name"], str) or not c["name"].strip():
        raise ValueError("Enter a controller name")
    if not isinstance(c["enabled"], bool) or not isinstance(c["predictive"], bool) or not isinstance(c["evening_enabled"], bool):
        raise ValueError("Invalid control or predictive mode")
    if not isinstance(c["days"], list) or not c["days"] or any(type(d) is not int or d not in range(7) for d in c["days"]):
        raise ValueError("Select at least one watering day")
    c["days"] = sorted(set(c["days"]))
    try:
        if len(c["time"]) != 5 or datetime.strptime(c["time"], "%H:%M").strftime("%H:%M") != c["time"]:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Watering time must be HH:MM") from None
    try:
        if datetime.strptime(c["evening_time"], "%H:%M").strftime("%H:%M") != c["evening_time"] or c["evening_time"] <= c["time"]:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Evening check must be HH:MM after morning time") from None
    for key, low, high in (("evening_minutes", 1, MAX_ZONE_MINUTES), ("rain_limit", 0.1, 100), ("stale_hours", 1, 168), ("settle_hours", 0, 48), ("default_minutes", 1, MAX_ZONE_MINUTES)):
        value = number(c[key], low, high)
        if value is None:
            raise ValueError(f"Invalid {key}")
        c[key] = value
    def entity(value, domains, optional=False):
        if optional and not value:
            return ""
        if not isinstance(value, str) or "." not in value or value.split(".", 1)[0] not in domains or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789_." for ch in value):
            raise ValueError(f"Select a valid {'/'.join(domains)} entity")
        return value
    # Existing 0.1.0 configurations stored a single weather entity.
    # An explicitly empty new list must not resurrect a removed provider.
    sources = config.get("weather_sources", [config["weather"]] if config.get("weather") else [])
    if not isinstance(sources, list) or len(sources) > 5:
        raise ValueError("Select up to five weather providers")
    c["weather_sources"] = list(dict.fromkeys(entity(s, ("weather",)) for s in sources if s))
    if c["weather_mode"] not in ("average", "priority"):
        raise ValueError("Choose average or priority weather mode")
    c["weather"] = c["weather_sources"][0] if c["weather_sources"] else ""
    c["rain_forecast"] = entity(c["rain_forecast"], ("sensor",), optional=True)
    c["rain_actual"] = entity(c["rain_actual"], ("sensor",), optional=True)
    c["interlock"] = entity(c["interlock"], ("binary_sensor", "switch", "input_boolean"), optional=True)
    c["master"] = entity(c["master"], ("switch",), optional=True)
    if not isinstance(c["areas"], list) or len(c["areas"]) > 12 or not isinstance(c["zones"], list) or len(c["zones"]) > 16:
        raise ValueError("Maximum 12 moisture areas and 16 valves")
    ids, valves = set(), set()
    for a in c["areas"]:
        if not isinstance(a.get("id"), str) or not a["id"] or a["id"] in ids:
            raise ValueError("Area IDs must be unique")
        ids.add(a["id"])
        if not isinstance(a.get("name"), str) or not a["name"].strip():
            raise ValueError("Name every moisture area")
        sensors = a.get("sensors")
        if not isinstance(sensors, list) or not sensors or len(sensors) > 8:
            raise ValueError("Assign 1–8 moisture sensors per area")
        a["sensors"] = list(dict.fromkeys(entity(s, ("sensor",)) for s in sensors))
        a["evening_threshold"] = number(a.get("evening_threshold", a["minimum"]), 0, 100)
        if a["evening_threshold"] is None:
            raise ValueError("Invalid evening moisture threshold")
        for key, low, high in (("minimum", 0, 100), ("fallback_rate", 0, 50)):
            a[key] = number(a.get(key), low, high)
            if a[key] is None:
                raise ValueError(f"Invalid {key} for {a['name']}")
    zone_ids = set()
    for z in c["zones"]:
        if not isinstance(z.get("id"), str) or not z["id"] or z["id"] in zone_ids:
            raise ValueError("Zone IDs must be unique")
        zone_ids.add(z["id"])
        if not isinstance(z.get("name"), str) or not z["name"].strip() or z.get("area") not in ids:
            raise ValueError("Each valve needs a name and moisture area")
        z["valve"] = entity(z.get("valve"), ("switch",))
        if z["valve"] in valves or z["valve"] == c["master"]:
            raise ValueError("Valves and master switch must be distinct")
        valves.add(z["valve"])
        for key, low, high in (("minimum_minutes", 1, MAX_ZONE_MINUTES), ("maximum_minutes", 1, MAX_ZONE_MINUTES), ("gain", 0.1, 20)):
            z[key] = number(z.get(key), low, high)
            if z[key] is None:
                raise ValueError(f"Invalid {key} for {z['name']}")
        z["fixed_minutes"] = number(z.get("fixed_minutes", 0), 0, MAX_ZONE_MINUTES)
        if z["fixed_minutes"] is None:
            raise ValueError(f"Invalid fixed runtime override for {z['name']}")
        if z["minimum_minutes"] > z["maximum_minutes"]:
            raise ValueError("Minimum runtime exceeds maximum")
    if c["enabled"] and (not c["weather_sources"] or not c["zones"]):
        raise ValueError("Configure weather and valves before enabling automatic watering")
    return c


def next_slots(now, days, clock, count=2, inclusive=False):
    hh, mm = map(int, clock.split(":"))
    slots = []
    for offset in range(22):
        dt = (now + timedelta(days=offset)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if dt.weekday() in days and (dt >= now if inclusive else dt > now):
            slots.append(dt)
            if len(slots) == count:
                return slots
    return slots


LEGACY_COLUMNS = ("timestamp", "temperature", "humidity", "wind_speed", "front_moisture",
                  "front_drying_rate", "front_watering", "backyard_moisture",
                  "backyard_drying_rate", "backyard_watering")


def import_legacy(text, front_id, back_id, local_tz=None):
    """Read the original hourly CSV, including copied logs without a header."""
    text = text.strip().lstrip("\ufeff")
    if not text:
        raise ValueError("The CSV is empty")
    lines = [line for line in text.splitlines() if line.strip()]
    first = lines[0]
    delimiter = max((",", ";", "\t"), key=lambda d: first.count(d))
    reader = csv.reader(io.StringIO(text), delimiter=delimiter, skipinitialspace=True)

    def normalized(fields):
        return [str(v).strip().lstrip("\ufeff").lower() for v in fields]

    def parse_time(value):
        value = str(value or "").strip()
        t = stamp(value)
        if t is None and local_tz:
            try:
                dt = datetime.fromisoformat(value)
                if dt.tzinfo is None:
                    t = dt.replace(tzinfo=local_tz).timestamp()
            except (ValueError, OverflowError):
                pass
        return t

    def watering(value):
        value = str(value or "").strip().lower()
        if value in ("true", "on", "1", "yes"):
            return True
        if value in ("false", "off", "0", "no"):
            return False
        # Unknown is not proof that irrigation was off.
        return None

    rows, rejected = [], 0
    required = {"timestamp", "front_moisture", "backyard_moisture", "front_watering", "backyard_watering"}
    columns = None
    for fields in reader:
        if not fields or not any(v.strip() for v in fields):
            continue
        header = normalized(fields)
        if required.issubset(header):
            columns = header
            continue
        if columns is None:
            if len(fields) == len(LEGACY_COLUMNS) and parse_time(fields[0]) is not None:
                columns = LEGACY_COLUMNS
            else:
                missing = sorted(required-set(header))
                raise ValueError("CSV header not recognised. Missing: " + ", ".join(missing) +
                                 ". Paste the original hourly log or its ten-column data rows.")
        if len(fields) != len(columns):
            rejected += 1
            continue
        row = dict(zip(columns, fields))
        t = parse_time(row.get("timestamp"))
        if t is None:
            rejected += 1
            continue
        w = {"temperature": number(row.get("temperature"), -50, 70),
             "humidity": number(row.get("humidity"), 0, 100),
             "wind": number(row.get("wind_speed"), 0, 200), "rain": None}
        if w["temperature"] == w["humidity"] == w["wind"] == 0:
            w = dict.fromkeys(w)
        areas = {}
        for zone, key in ((front_id, "front"), (back_id, "backyard")):
            m = number(row.get(key + "_moisture"), 0, 100)
            # The old YAML used float(0) for missing data; these zeros are ambiguous.
            areas[zone] = {"moisture": m if m != 0 else None, "sources": ["legacy"],
                           "probes": {}, "watering": watering(row.get(key + "_watering"))}
        rows.append({"t": t, "weather": w, "areas": areas, "source": "legacy"})
    return rows, rejected


def training_examples(rows, area_id, events=(), settle_hours=12):
    """Independent ~24h observations, excluding suspected wetting and handling.

    We cannot reconstruct actual irrigation durations from legacy hourly flags.
    Changes of contributor set invalidate an interval. Large changes are flagged
    conservatively, not asserted to be faults. Preserve original rows.
    """
    points = sorted((r for r in rows if area_id in r.get("areas", {})), key=lambda r: r["t"])
    if not points:
        return []
    event_times = sorted(e["t"] for e in events if e.get("area") == area_id)
    blocked_until = -math.inf
    examples = []
    chunk = []
    previous = None
    for r in points:
        a = r["areas"][area_id]
        t, m = r["t"], a.get("moisture")
        j = bisect_left(event_times, t-settle_hours*HOUR)
        recent_event = j < len(event_times) and event_times[j] <= t
        prev_a = previous["areas"][area_id] if previous else {}
        prev_m = prev_a.get("moisture")
        dt = t-previous["t"] if previous else 0
        rain = r.get("weather", {}).get("rain")
        wet = a.get("watering") is True or (rain is not None and rain > 0.2)
        disrupted = previous is not None and (dt > 2.5*HOUR or a.get("sources") != prev_a.get("sources"))
        if m is not None and prev_m is not None and 0 < dt <= 2.5*HOUR:
            # Sensor reporting is sparse, so these are quality gates, not physical limits.
            if m-prev_m >= 6 or prev_m-m >= 12:
                wet = True
        if wet:
            blocked_until = max(blocked_until, t+settle_hours*HOUR)
        if m is None or a.get("watering") is not False or wet or recent_event or disrupted or t < blocked_until:
            chunk = []
            previous = r
            continue
        chunk.append(r)
        previous = r
        if t-chunk[0]["t"] < DAY:
            continue
        span = (t-chunk[0]["t"])/DAY
        if len(chunk) >= 18 and span <= 1.2:
            # Medians of the first/last three samples suppress single-hour spikes.
            start = median(p["areas"][area_id]["moisture"] for p in chunk[:3])
            end = median(p["areas"][area_id]["moisture"] for p in chunk[-3:])
            start_t = median(p["t"] for p in chunk[:3])
            end_t = median(p["t"] for p in chunk[-3:])
            loss = (start-end)*DAY/(end_t-start_t)
            if 0 <= loss <= 35:
                features = {}
                for f in FEATURES:
                    values = [p["weather"].get(f) for p in chunk if p.get("weather", {}).get(f) is not None]
                    features[f] = mean(values) if len(values) >= len(chunk)*0.7 else None
                examples.append({"t": t, "rate": loss, "moisture": start, **features})
        chunk = [r]
    return examples



def effective_gains(config, rows, runs, events):
    """Learn effective gain per moisture area from complete watering sessions.

    All valves sharing an area are treated as one session; the observed response
    is attributed to their combined runtime, never to one particular valve.
    """
    result = {}
    points = sorted(rows, key=lambda r: r["t"])
    for area in config["areas"]:
        aid = area["id"]
        zone_ids = {z["id"] for z in config["zones"] if z["area"] == aid}
        relevant = sorted((r for r in runs if r.get("zone") in zone_ids
                           and number(r.get("minutes"), 0.1, MAX_ZONE_MINUTES) is not None
                           and number(r.get("t")) is not None), key=lambda r: r["t"])
        sessions = []
        for run in relevant:
            start = run["t"] - run["minutes"] * 60
            if sessions and start - sessions[-1]["end"] <= 45 * 60:
                sessions[-1]["end"] = max(sessions[-1]["end"], run["t"])
                sessions[-1]["minutes"] += run["minutes"]
            else:
                sessions.append({"start": start, "end": run["t"], "minutes": run["minutes"]})
        gains = []
        for session in sessions:
            start, end = session["start"], session["end"]
            before = [r for r in points if start - 2*HOUR <= r["t"] <= start
                      and aid in r.get("areas", {})]
            after = [r for r in points if end + 2*HOUR <= r["t"] <= end + 12*HOUR
                     and aid in r.get("areas", {})]
            if not before or not after:
                continue
            pre, post = before[-1], after[0]
            a, b = pre["areas"][aid], post["areas"][aid]
            initial, final = number(a.get("moisture"), 0, 100), number(b.get("moisture"), 0, 100)
            if initial is None or final is None or initial >= 98 or not a.get("sources") or a.get("sources") != b.get("sources"):
                continue
            if any(r.get("weather", {}).get("rain") is not None and r["weather"]["rain"] > 0.2
                   for r in points if pre["t"] <= r["t"] <= post["t"]):
                continue
            # Other watering during the observation period makes attribution unsafe.
            if any(e.get("area") == aid and end < e.get("t", 0) <= post["t"]
                   for e in events):
                continue
            rise = final - initial
            gain = rise / session["minutes"]
            if 0.5 <= rise <= 30 and 0.1 <= gain <= 20:
                gains.append(gain)
        recent = gains[-20:]
        if len(recent) >= 3:
            centre = median(recent)
            mad = median(abs(x-centre) for x in recent)
            clean = [x for x in recent if abs(x-centre) <= max(0.2, 3*1.4826*mad)]
        else:
            clean = recent
        for zone in config["zones"]:
            if zone["area"] != aid:
                continue
            learned = len(clean) >= 3
            result[zone["id"]] = {
                "gain": round(median(clean), 3) if learned else zone["gain"],
                "configured": zone["gain"], "learned": learned,
                "samples": len(clean), "confidence": "Moderate" if len(clean) >= 6 else ("Low" if learned else "Learning"),
                "scope": "Area (shared probes)" if len(zone_ids) > 1 else "Zone",
            }
    return result


def estimate(examples, weather, moisture, now, fallback):
    """Weather analogue prediction with robust rate and recency weighting."""
    if not examples:
        return {"rate": fallback, "matches": 0, "confidence": "Learning", "method": "Configured fallback"}
    # Keep older seasons available; recent examples have only a mild advantage.
    ranked = []
    for e in examples:
        ds = [((weather[f]-e[f])/s)**2 for f,s in zip(FEATURES,SCALES) if weather.get(f) is not None and e.get(f) is not None]
        if len(ds) < 2:
            continue
        if moisture is not None:
            ds.append(((moisture-e["moisture"])/25)**2)
        distance = math.sqrt(mean(ds))
        if distance <= 1.8:
            recency = 0.65 + 0.35*math.exp(-max(0,now-e["t"])/(180*DAY))
            ranked.append((distance, recency/(0.15+distance**2), e["rate"]))
    ranked.sort()
    nearest = ranked[:12]
    if len(nearest) < 3:
        recent = sorted(examples,key=lambda e:e["t"])[-12:]
        return {"rate": round(median(e["rate"] for e in recent),2), "matches": len(nearest), "confidence": "Low", "method": "Recent median"}
    centre = median(x[2] for x in nearest)
    mad = median(abs(x[2]-centre) for x in nearest)
    kept = [x for x in nearest if abs(x[2]-centre) <= max(3, 3*1.4826*mad)]
    rate = sum(x[1]*x[2] for x in kept)/sum(x[1] for x in kept)
    return {"rate": round(rate,2), "matches": len(kept), "confidence": "Moderate" if len(kept)>=6 else "Low", "method": "Similar weather days"}


def forecast_features(forecast, t, fallback):
    # Forecast rows describe intervals and have normalized weather values.
    for row in forecast:
        if row["start"] <= t < row["end"]:
            return {f: row.get(f) if row.get(f) is not None else fallback.get(f) for f in FEATURES}
    return fallback


def project(start, end, moisture, examples, forecast, current_weather, fallback):
    """No-irrigation curve in 6-hour steps, with no uncalibrated rain credit."""
    points = [{"t": start, "moisture": moisture}]
    t, m = start, moisture
    rates = []
    while t < end:
        stop = min(end, t+6*HOUR)
        weather = {f: average(forecast_features(forecast, t+(h+0.5)*HOUR,current_weather).get(f) for h in range(24)) for f in FEATURES}
        est = estimate(examples, weather, m, t, fallback)
        m = max(0.0, m-est["rate"]*(stop-t)/DAY)
        t = stop
        points.append({"t": t, "moisture": round(m,2)})
        rates.append({**est, "loss": est["rate"]*(stop-points[-2]["t"])/DAY})
    return points, rates


def make_plan(config, now, live, examples, forecast, rain, gains=None):
    """Recommend runtimes based on moisture requirement over the next gap.

    Gain (points per minute) is a user-calibrated effective response; the data
    does not identify independent gains for valves that share moisture probes.
    """
    slots = next_slots(now.replace(second=0,microsecond=0), config["days"], config["time"], inclusive=True)
    first, following = (s.timestamp() for s in slots[:2])
    ts = now.timestamp()
    first = max(first, ts)
    areas = {}
    for a in config["areas"]:
        aid = a["id"]
        m = live["areas"].get(aid, {}).get("moisture")
        ex = examples.get(aid, [])
        est = estimate(ex, live["weather"], m, ts, a["fallback_rate"])
        info = {"moisture": m, **est, "examples": len(ex), "predicted": None, "at_watering": None, "deficit": None, "curve": []}
        if m is not None:
            curve, _ = project(ts, first, m, ex, forecast, live["weather"], a["fallback_rate"])
            start_m = curve[-1]["moisture"]
            after, rates = project(first, following, start_m, ex, forecast, live["weather"], a["fallback_rate"])
            predicted = after[-1]["moisture"]
            info.update({"at_watering": start_m, "predicted": predicted, "deficit": round(max(0, min(100,a["minimum"]+sum(r["loss"] for r in rates))-start_m),2), "curve": curve+after[1:]})
        areas[aid] = info
    zones = []
    for z in config["zones"]:
        a = areas[z["area"]]
        deficit = a["deficit"]
        runtime, reason = 0, "Moisture unavailable"
        if deficit is not None:
            if deficit <= 0:
                reason = "Above minimum through next watering day"
            else:
                runtime = min(z["maximum_minutes"], max(z["minimum_minutes"], round(deficit/(gains or {}).get(z["id"], {}).get("gain", z["gain"]))))
                reason = "Estimated moisture deficit"
                if deficit/(gains or {}).get(z["id"], {}).get("gain", z["gain"]) > z["maximum_minutes"]:
                    reason = "Maximum runtime reached"
        predicted_runtime = runtime if deficit is not None else None
        estimate_reason = reason
        fixed_setting = z.get("fixed_minutes", 0) or config.get("default_minutes", 15)
        fixed_runtime = min(fixed_setting, z["maximum_minutes"])
        predictive = config.get("predictive", True)
        selected_runtime = predicted_runtime if predictive else fixed_runtime
        if not predictive:
            runtime = fixed_runtime
            reason = "Fixed runtime (maximum capped)" if fixed_runtime < fixed_setting else "Fixed schedule runtime"
        if rain is None:
            runtime, reason = 0, "Rain forecast unavailable"
        elif rain >= config["rain_limit"]:
            runtime, reason = 0, "Rain forecast above limit"
        eligible = runtime if not predictive or a["examples"] >= 3 else 0
        if selected_runtime is None:
            eligibility = "Moisture unavailable"
        elif selected_runtime == 0:
            eligibility = "No watering required"
        elif runtime == 0:
            eligibility = reason
        elif predictive and a["examples"] < 3:
            eligibility = f"Learning: {a['examples']}/3 accepted intervals"
        else:
            eligibility = "Eligible at next window"
        zones.append({**z, "gain_learning": (gains or {}).get(z["id"], {"gain":z["gain"],"configured":z["gain"],"learned":False,"samples":0,"confidence":"Learning","scope":"Zone"}), "minutes": runtime, "reason": reason,
                      "estimated_minutes": predicted_runtime, "estimate_reason": estimate_reason,
                      "fixed_runtime": fixed_runtime, "selected_minutes": selected_runtime,
                      "eligible_minutes": eligible, "eligibility": eligibility})
    # Shared with the scheduler so fixed mode cannot exceed the same hard limit.
    runtime_limit_exceeded = sum(z["eligible_minutes"] for z in zones) > 120
    if runtime_limit_exceeded:
        for z in zones:
            if z["eligible_minutes"]:
                z["eligible_minutes"] = 0
                z["eligibility"] = "Blocked: combined runtime exceeds 120 min"
    return {"areas": areas, "zones": zones, "next": first, "following": following, "rain": rain, "runtime_limit_exceeded": runtime_limit_exceeded, "mode": "predictive" if config.get("predictive",True) else "fixed", "forecast_until": max((r["end"] for r in forecast), default=None)}
