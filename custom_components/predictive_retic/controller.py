"""Persistent sampling, weather forecasts and supervised valve sequencing."""
from __future__ import annotations

import asyncio
import copy
import csv
import json
import os
import tempfile
import logging
from datetime import datetime, timedelta, timezone

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_change, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .model import (DAY, HOUR, MAX_ROWS, average, defaults, import_legacy, make_plan,
                    next_slots, number, stamp, training_examples, effective_gains, validate_config)

from .weather import combine, condition, merge_forecasts, conservative_rain, daily_strip

_LOG = logging.getLogger(__name__)
DOMAIN = "predictive_retic"
CSV_FILENAME = "predictive_retic_integration.csv"
CSV_HEADERS = ("record_type", "timestamp_utc", "source", "area_id", "zone_id", "zone_name",
               "valve_entity", "valve_state", "runtime_minutes", "moisture_percent",
               "watering_active", "moisture_sensor_entities", "moisture_sensor_values_json",
               "weather_temperature_c", "weather_humidity_percent", "weather_wind_kmh",
               "weather_rain_mm", "weather_condition")


def export_learning_csv(path, data):
    """Atomically export the retained training history, events and completed runs.

    The CSV is a backup/inspection copy. HA .storage remains authoritative.
    """
    from datetime import datetime as _datetime, timezone as _timezone

    def utc(t):
        return _datetime.fromtimestamp(t, _timezone.utc).isoformat() if t is not None else ""

    directory = os.path.dirname(path)
    fd, temporary = tempfile.mkstemp(prefix=".predictive_retic_", suffix=".csv", dir=directory)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_HEADERS)
            writer.writeheader()
            for sample in data.get("samples", []):
                weather = sample.get("weather") or {}
                for area_id, area in (sample.get("areas") or {}).items():
                    writer.writerow({"record_type": "moisture_weather_sample",
                        "timestamp_utc": utc(sample.get("t")), "source": sample.get("source", ""),
                        "area_id": area_id, "moisture_percent": area.get("moisture"),
                        "watering_active": area.get("watering"),
                        "moisture_sensor_entities": ";".join(area.get("sources") or []),
                        "moisture_sensor_values_json": json.dumps(area.get("probes") or {}, sort_keys=True),
                        "weather_temperature_c": weather.get("temperature"),
                        "weather_humidity_percent": weather.get("humidity"),
                        "weather_wind_kmh": weather.get("wind"),
                        "weather_rain_mm": weather.get("rain"),
                        "weather_condition": weather.get("condition")})
            for event in data.get("events", []):
                writer.writerow({"record_type": "valve_event", "timestamp_utc": utc(event.get("t")),
                    "area_id": event.get("area"), "zone_id": event.get("zone"),
                    "valve_entity": event.get("valve"), "valve_state": event.get("state")})
            for run in data.get("runs", []):
                writer.writerow({"record_type": "completed_run", "timestamp_utc": utc(run.get("t")),
                    "zone_id": run.get("zone"), "zone_name": run.get("name"),
                    "runtime_minutes": run.get("minutes")})
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)



def convert(value, unit, kind):
    n = number(value)
    if n is None:
        return None
    unit = str(unit or "").lower().replace(" ", "")
    if kind == "temperature":
        return number((n-32)*5/9 if unit in ("°f","f") else n, -50, 70)
    if kind == "wind":
        factor = {"m/s":3.6, "mph":1.609344, "mi/h":1.609344, "kn":1.852, "kt":1.852, "ft/s":1.09728}.get(unit,1)
        return number(n*factor, 0, 200)
    if kind == "rain":
        factor = {"in":25.4,"inch":25.4,"cm":10,"m":1000}.get(unit,1)
        return number(n*factor,0,1000)
    return n


class ReticController:
    def __init__(self, hass, entry):
        self.hass, self.entry = hass, entry
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.data = {"config": {**defaults(), "name": entry.title}, "samples": [], "events": [], "runs": [], "active": [], "starts": {}, "last_slot": "", "last_evening_slot": "", "morning_completed": "", "legacy_imports": 0, "prediction_history": []}
        self.lock = asyncio.Lock()
        self.update_lock = asyncio.Lock()
        self.mode_lock = asyncio.Lock()
        self.mode_listeners = set()
        self.mode_entities = {}
        self.task = None
        self.refresh_task = None
        self.unsubs = []
        self.valve_unsub = None
        self.forecast = []
        self.providers = []
        self.forecast_key = None
        self.forecast_time = 0
        self.examples = {}
        self.gains = {}
        self.plan = {}
        self.status = "Initializing"
        self.error = ""
        self.closed = False
        self.configuring = False

    @property
    def config(self):
        return self.data["config"]

    @callback
    def notify_modes(self):
        for listener in tuple(self.mode_listeners):
            try:
                listener()
            except Exception:
                _LOG.exception("Unable to refresh a Retic mode entity")

    @callback
    def subscribe_mode(self, name, entity):
        self.mode_entities[name] = entity.entity_id
        self.mode_listeners.add(entity.async_write_ha_state)

        def remove():
            self.mode_listeners.discard(entity.async_write_ha_state)
            self.mode_entities.pop(name, None)
        return remove

    def validate_mappings(self, cfg, include_probes=True, check_exists=True):
        entities = list(cfg["weather_sources"]) + [cfg[x] for x in ("rain_forecast","rain_actual","interlock","master") if cfg[x]]
        if include_probes:
            entities.extend(s for a in cfg["areas"] for s in a["sensors"])
        entities.extend(z["valve"] for z in cfg["zones"])
        missing = [s for s in entities if not self.hass.states.get(s)]
        if check_exists and missing:
            raise ValueError("Unknown entities: " + ", ".join(missing))
        registry = er.async_get(self.hass)
        for s in [z["valve"] for z in cfg["zones"]] + [cfg["master"], cfg["interlock"]]:
            entry = registry.async_get(s) if s else None
            if s and (s in self.mode_entities.values() or (entry and entry.platform == DOMAIN)):
                raise ValueError("The integration's mode switches cannot be used as valve, master or interlock")

    async def set_mode(self, key, enabled):
        """Native HA switches and the panel share these persisted settings.

        OFF takes precedence over edits and interrupts owned watering. Changing
        predictive mode during a run affects the next plan, not open valves.
        """
        if key not in ("enabled", "predictive", "evening_enabled") or type(enabled) is not bool:
            raise ValueError("Invalid retic mode")
        async with self.mode_lock:
            if self.closed:
                raise ValueError("Predictive Retic is not loaded")
            if key == "enabled" and not enabled:
                # Change the live permission before waiting for storage.
                self.config["enabled"] = False
                self.notify_modes()
                try:
                    async with self.lock:
                        self.config["enabled"] = False
                        await self.save()
                finally:
                    await self.stop(return_snapshot=False)
                    if not self.data["active"]:
                        self.status = "Monitoring"
                if self.data["active"]:
                    raise ValueError("Control disabled, but valve shutdown is not confirmed. Check the valves locally.")
                return
            if self.config[key] == enabled:
                return
            if self.configuring:
                raise ValueError("Wait for the current settings save to finish")
            if key == "enabled" and enabled and self.data["active"]:
                raise ValueError("Resolve the pending valve shutdown first")
            async with self.lock:
                cfg = copy.deepcopy(self.config)
                cfg[key] = enabled
                cfg = validate_config(cfg)
                if key == "enabled" and enabled:
                    self.validate_mappings(cfg, include_probes=cfg["predictive"])
                # Only the selected mode is changed. A running plan keeps
                # its original selected runtime and the live master permission.
                old = self.config[key]
                self.config[key] = enabled
                try:
                    await self.save()
                except Exception:
                    self.config[key] = old
                    raise
            self.notify_modes()
            if not self.task or self.task.done():
                self.status = "Scheduled" if self.config["enabled"] else "Monitoring"

    def state(self, entity):
        obj = self.hass.states.get(entity) if entity else None
        return obj.state if obj else "unknown"

    def read_sensor(self, entity, kind=None):
        obj = self.hass.states.get(entity) if entity else None
        if not obj:
            return None
        if kind:
            unit = str(obj.attributes.get("unit_of_measurement") or "").strip().lower()
            if kind == "rain" and unit not in ("mm", "cm", "in"):
                _LOG.warning("Ignoring non-rainfall sensor %s with unit %r", entity, unit)
                return None
            return convert(obj.state, obj.attributes.get("unit_of_measurement"), kind)
        return number(obj.state)

    def live(self):
        now = dt_util.utcnow()
        observations = []
        sources = []
        for entity in self.config["weather_sources"]:
            obj = self.hass.states.get(entity)
            available = bool(obj and obj.state not in ("unknown", "unavailable"))
            attrs = obj.attributes if available else {}
            row = {
                "temperature": convert(attrs.get("temperature"), attrs.get("temperature_unit"), "temperature"),
                "humidity": number(attrs.get("humidity"), 0, 100),
                "wind": convert(attrs.get("wind_speed"), attrs.get("wind_speed_unit"), "wind"),
                "condition": condition(obj.state) if available else None,
            }
            # Check each measurement separately; a provider can lack humidity.
            valid = available and any(v is not None for v in row.values())
            sources.append({"entity": entity, "available": valid, **row})
            if valid:
                observations.append(row)
        w = combine(observations, self.config["weather_mode"], ("temperature","humidity","wind"))
        w["rain"] = self.read_sensor(self.config["rain_actual"], "rain")
        w["sources"] = sources
        areas = {}
        for a in self.config["areas"]:
            probes = {}
            ages = {}
            for s in a["sensors"]:
                obj = self.hass.states.get(s)
                last = getattr(obj,"last_reported",None) or getattr(obj,"last_updated",None)
                age = (now-last).total_seconds()/HOUR if last else None
                ages[s] = round(max(0,age),2) if age is not None else None
                v = number(obj.state,0,100) if obj and age is not None and age <= self.config["stale_hours"] else None
                probes[s] = v
            sources = sorted(s for s,v in probes.items() if v is not None)
            states = [self.state(z["valve"]) for z in self.config["zones"] if z["area"] == a["id"]]
            watering = True if "on" in states else (False if all(s=="off" for s in states) else None)
            areas[a["id"]] = {"moisture": round(average(probes.values()),2) if sources else None, "sources": sources, "probes": probes, "ages": ages, "watering": watering}
        return {"t": now.timestamp(), "weather": w, "areas": areas, "source": "live"}

    async def save(self):
        await self.store.async_save(self.data)
        # Snapshot while callers hold self.lock. Never block HA event loop with disk I/O.
        snapshot = {"samples": copy.deepcopy(self.data.get("samples", [])),
                    "events": copy.deepcopy(self.data.get("events", [])),
                    "runs": copy.deepcopy(self.data.get("runs", []))}
        try:
            await self.hass.async_add_executor_job(
                export_learning_csv, self.hass.config.path(CSV_FILENAME), snapshot)
        except OSError:
            _LOG.exception("Unable to update /config/%s; HA storage is still saved", CSV_FILENAME)

    async def start(self):
        saved = await self.store.async_load()
        if saved:
            self.data.update(saved)
        self.data["config"] = validate_config(self.data["config"])
        # Ensure a header-bearing CSV exists even before the first hourly sample.
        try:
            await self.hass.async_add_executor_job(
                export_learning_csv, self.hass.config.path(CSV_FILENAME),
                {"samples": self.data.get("samples", []), "events": self.data.get("events", []),
                 "runs": self.data.get("runs", [])})
        except OSError:
            _LOG.exception("Unable to initialize /config/%s", CSV_FILENAME)
        # Only recover switches that the integration itself recorded owning.
        if self.data["active"]:
            self.status = "Recovering interrupted run"
            await self.stop_owned()
        self.bind_valves()
        self.unsubs.append(async_track_time_change(self.hass, self.tick, second=0))
        self.refresh_task = self.hass.async_create_task(self.refresh(sample=True), name="retic_initial_refresh")

    def bind_valves(self):
        if self.valve_unsub:
            self.valve_unsub()
            self.valve_unsub = None
        ids = [z["valve"] for z in self.config["zones"]]
        if ids:
            self.valve_unsub = async_track_state_change_event(self.hass, ids, self.valve_changed)

    @callback
    def valve_changed(self, event):
        if self.closed:
            return
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if not old or not new or old.state not in ("on","off") or new.state not in ("on","off") or old.state==new.state:
            return
        z = next((z for z in self.config["zones"] if z["valve"] == new.entity_id),None)
        if z:
            self.hass.async_create_task(self.record_valve(z.copy(), new.state, new.last_changed.timestamp()), name="retic_record_valve")

    async def record_valve(self,z,state,t):
        async with self.lock:
            self.data["events"].append({"t":t,"area":z["area"],"zone":z["id"],"valve":z["valve"],"state":state})
            if state=="on":
                self.data["starts"][z["id"]]=t
            else:
                start=self.data["starts"].pop(z["id"],None)
                if start is not None and 0 < t-start <= DAY:
                    self.data["runs"].append({"t":t,"zone":z["id"],"name":z["name"],"minutes":round((t-start)/60,2)})
            self.data["events"]=self.data["events"][-40000:]
            self.data["runs"]=self.data["runs"][-4000:]
            await self.save()

    @callback
    def tick(self, now):
        if self.closed or self.configuring:
            return
        now=dt_util.as_local(now)
        if now.weekday() in self.config["days"]:
            evening = self.config["evening_enabled"] and now.strftime("%H:%M")==self.config["evening_time"]
            morning = now.strftime("%H:%M")==self.config["time"]
            if (morning or evening) and (not self.task or self.task.done()):
                self.task=self.hass.async_create_task(self.run_scheduled(now, evening=evening),name="retic_evening" if evening else "retic_schedule")
        if now.minute==0 and (not self.refresh_task or self.refresh_task.done()):
            self.refresh_task=self.hass.async_create_task(self.refresh(sample=True),name="retic_hourly")

    def weather_key(self):
        return (tuple(self.config["weather_sources"]), self.config["weather_mode"])

    async def fetch_source(self, entity):
        obj = self.hass.states.get(entity)
        result = {"entity": entity, "hourly": [], "daily": []}
        if not obj or obj.state in ("unavailable", "unknown"):
            return result
        attrs = obj.attributes

        async def fetch(kind):
            dest = []
            try:
                res = await asyncio.wait_for(self.hass.services.async_call(
                    "weather", "get_forecasts", {"entity_id": entity, "type": kind},
                    blocking=True, return_response=True), timeout=15)
                rows = (res or {}).get(entity, {}).get("forecast", [])
                for item in rows or []:
                    ts = stamp(item.get("datetime"))
                    if ts is None:
                        continue
                    high = convert(item.get("temperature"), attrs.get("temperature_unit"), "temperature")
                    low = None
                    temperature = high
                    if kind == "daily":
                        low = convert(item.get("templow"), attrs.get("temperature_unit"), "temperature")
                        if low is not None and high is not None:
                            temperature = (low + high) / 2
                        local = dt_util.as_local(datetime.fromtimestamp(ts, timezone.utc))
                        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
                        ts, end = start.timestamp(), (start + timedelta(days=1)).timestamp()
                    else:
                        end = ts + HOUR
                    dest.append({"start": ts, "end": end, "temperature": temperature,
                                 "high": high if kind == "daily" else None, "low": low,
                                 "humidity": number(item.get("humidity"), 0, 100),
                                 "wind": convert(item.get("wind_speed"), attrs.get("wind_speed_unit"), "wind"),
                                 "rain": convert(item.get("precipitation"), attrs.get("precipitation_unit"), "rain"),
                                 "condition": condition(item.get("condition"))})
            except Exception as exc:
                _LOG.debug("Retic %s %s forecast unavailable: %s", entity, kind, exc)
            return dest

        result["hourly"], result["daily"] = await asyncio.gather(fetch("hourly"), fetch("daily"))
        return result

    async def fetch_forecast(self):
        # Fetch providers independently so an unsupported or failed forecast
        # service on one entity cannot discard the others.
        key = self.weather_key()
        providers = await asyncio.gather(*(self.fetch_source(e) for e in key[0]))
        forecast = merge_forecasts(providers, key[1])
        # A settings update may have occurred while requests were in flight.
        if key == self.weather_key():
            self.providers = providers
            self.forecast = forecast
            self.forecast_key = key
            self.forecast_time = dt_util.utcnow().timestamp() if forecast else 0

    def valid_providers(self, now):
        if self.forecast_key != self.weather_key() or not self.forecast_time:
            return []
        if now.timestamp() - self.forecast_time > 2*HOUR:
            return []
        # Exclude providers that have since gone unavailable. Their last
        # forecast cannot be treated as a successful fresh response.
        return [p for p in self.providers if self.state(p["entity"]) not in ("unknown", "unavailable")]

    def active_forecast(self, now):
        providers = self.valid_providers(now)
        if len(providers) == len(self.providers) and providers:
            return self.forecast
        return merge_forecasts(providers, self.config["weather_mode"])

    def forecast_rain(self, now, evening=False):
        if not self.config["weather_sources"]:
            return None
        slot = (now.replace(second=0, microsecond=0) if evening else
                next_slots(now.replace(second=0,microsecond=0),self.config["days"],self.config["time"],inclusive=True)[0])
        sensor = self.read_sensor(self.config["rain_forecast"], "rain") if slot.date()==now.date() and self.config["rain_forecast"] else None
        midnight = slot.replace(hour=0,minute=0,second=0,microsecond=0)
        # All valid weather sources + optional rain sensor are considered.
        # A wet forecast is never averaged down by a dry provider.
        return conservative_rain(self.valid_providers(now), midnight.timestamp(),
                                 (midnight+timedelta(days=1)).timestamp(), slot.timestamp(), sensor)

    async def refresh(self,sample=False,fetch_weather=True):
        async with self.update_lock:
            if self.closed:
                return
            live=self.live()
            if sample:
                # Forecast the next hourly reading using the model available NOW.
                # Predictions are immutable and are compared only after their target.
                predicted = []
                for aid, area in self.plan.get("areas", {}).items():
                    current = live["areas"].get(aid, {}).get("moisture")
                    rate = number(area.get("rate"), 0, 35)
                    if current is not None and rate is not None:
                        predicted.append({"issued": live["t"], "target": live["t"] + HOUR,
                                          "area": aid, "moisture": round(max(0, current-rate/24), 2),
                                          "baseline": current})
                async with self.lock:
                    self.data.setdefault("prediction_history", []).extend(predicted)
                    self.data["prediction_history"] = [p for p in self.data["prediction_history"]
                        if p["issued"] >= live["t"] - 30*DAY][-3000:]
                    # One row per UTC hour, not per template evaluation.
                    bucket=int(live["t"]//HOUR)
                    self.data["samples"]=[r for r in self.data["samples"] if int(r["t"]//HOUR)!=bucket]+[live]
                    self.data["samples"].sort(key=lambda r:r["t"])
                    self.data["samples"]=self.data["samples"][-MAX_ROWS:]
                    await self.save()
            if fetch_weather:
                await self.fetch_forecast()
            cfg=copy.deepcopy(self.config)
            rows=list(self.data["samples"]); events=list(self.data["events"]); runs=list(self.data["runs"])
            def calculate():
                return ({a["id"]:training_examples(rows,a["id"],events,cfg["settle_hours"]) for a in cfg["areas"]}, effective_gains(cfg,rows,runs,events))
            self.examples,self.gains=await self.hass.async_add_executor_job(calculate)
            now=dt_util.now()
            live=self.live()
            rain=self.forecast_rain(now)
            self.plan=make_plan(cfg,now,live,self.examples,self.active_forecast(now),rain,self.gains)
            if not self.task or self.task.done():
                if self.status in ("Initializing","Monitoring","Scheduled") or not cfg["enabled"]:
                    self.status="Monitoring" if not cfg["enabled"] else "Scheduled"
            if self.data["active"] and (not self.task or self.task.done()):
                self.status="Valve shutdown needs attention"

    async def configure(self, value):
        if self.configuring:
            raise ValueError("Settings update in progress")
        self.configuring=True
        try:
            return await self._configure(value)
        finally:
            self.configuring=False

    async def configure_weather(self, sources, mode):
        value = copy.deepcopy(self.config)
        value["weather_sources"] = sources
        value["weather_mode"] = mode
        return await self.configure(value)

    async def _configure(self, value):
        if self.task and not self.task.done():
            raise ValueError("Stop the current watering run before changing settings")
        if self.data["active"]:
            raise ValueError("Resolve the pending valve shutdown first")
        # Settings forms may be stale after an external HA automation toggles
        # a native mode switch. Never let a settings save override those modes.
        value=copy.deepcopy(value)
        value.update(enabled=self.config["enabled"], predictive=self.config["predictive"], evening_enabled=self.config["evening_enabled"])
        cfg=validate_config(value)
        self.validate_mappings(cfg)
        async with self.lock:
            cfg["enabled"]=self.config["enabled"]
            cfg["predictive"]=self.config["predictive"]
            cfg["evening_enabled"]=self.config["evening_enabled"]
            cfg=validate_config(cfg)
            self.data["config"]=cfg
            await self.save()
        self.bind_valves()
        await self.refresh()
        return self.snapshot()

    async def import_csv(self, content, front, back):
        if front==back or not {front,back}.issubset({a["id"] for a in self.config["areas"]}):
            raise ValueError("Choose distinct front and backyard areas")
        rows,rejected=await self.hass.async_add_executor_job(import_legacy,content,front,back,dt_util.now().tzinfo)
        now=dt_util.utcnow().timestamp()
        parsed=len(rows)
        rows=[r for r in rows if now-3*366*DAY <= r["t"] <= now+HOUR]
        outside=parsed-len(rows)
        if not rows:
            raise ValueError(f"No usable dated CSV rows: {rejected} invalid, {outside} outside the three-year retention window")
        async with self.lock:
            # Validate again after parsing in the executor in case settings changed.
            if not {front,back}.issubset({a["id"] for a in self.config["areas"]}):
                raise ValueError("Moisture areas changed during import; select them again")
            existing={int(r["t"]//HOUR):r for r in self.data["samples"]}
            added_keys=set()
            duplicates=0
            for row in rows:
                k=int(row["t"]//HOUR)
                if k in existing:
                    # Do not replace hours that were already recorded, or
                    # accidentally overwrite their individually observed probes.
                    duplicates+=1
                else:
                    existing[k]=row
                    added_keys.add(k)
            retained=sorted(existing.values(),key=lambda r:r["t"])[-MAX_ROWS:]
            retained_keys={int(r["t"]//HOUR) for r in retained}
            added=len(added_keys & retained_keys)
            outside+=len(added_keys-retained_keys)
            self.data["samples"]=retained
            self.data["legacy_imports"]+=added
            await self.save()
        # Rebuild learning without waiting for remote weather services.
        await self.refresh(fetch_weather=False)
        return {"added":added,"rejected":rejected,"duplicates":duplicates,"outside":outside,
                "first":min(r["t"] for r in rows),"last":max(r["t"] for r in rows),
                "snapshot":self.snapshot()}

    def snapshot(self):
        live=self.live()
        # Recalculate the display from current probes between hourly learning updates.
        now=dt_util.now()
        plan=make_plan(self.config,now,live,self.examples,self.active_forecast(now),self.forecast_rain(now),self.gains)
        cutoff=now.timestamp()-7*DAY
        history=[{"t":r["t"],"areas":{aid:a.get("moisture") for aid,a in r["areas"].items()},"weather":r.get("weather",{})} for r in self.data["samples"] if r["t"]>=cutoff]
        prediction_history = [p for p in self.data.get("prediction_history", [])
                              if p.get("target", 0) >= cutoff and p.get("issued", 0) <= now.timestamp()]
        # Compare predictions to the nearest actual hourly reading. Wetting events
        # and unexplained moisture jumps break the dry-down comparison.
        comparison = {}
        for area in self.config["areas"]:
            aid = area["id"]
            actual = sorted((h for h in history if h["areas"].get(aid) is not None), key=lambda h: h["t"])
            events = [e["t"] for e in self.data["events"] if e.get("area") == aid]
            accepted, errors = [], []
            for pred in prediction_history:
                if pred.get("area") != aid or pred.get("baseline") is None or pred["target"] > now.timestamp():
                    continue
                matched = min(actual, key=lambda h: abs(h["t"]-pred["target"])) if actual else None
                if not matched or abs(matched["t"]-pred["target"]) > 35*60:
                    continue
                if any(pred["issued"] <= t <= matched["t"] for t in events):
                    continue
                observed = matched["areas"][aid]
                if observed - pred["baseline"] > 2.5:
                    continue
                if any(h.get("weather", {}).get("rain", 0) is not None and
                       (h.get("weather", {}).get("rain") or 0) > 0.2
                       for h in history if pred["issued"] <= h["t"] <= matched["t"]):
                    continue
                accepted.append({"t": matched["t"], "moisture": pred["moisture"]})
                errors.append(abs(pred["moisture"]-observed))
            comparison[aid] = {"points": accepted, "mae": round(sum(errors)/len(errors), 2) if errors else None,
                               "count": len(errors)}
        providers = self.valid_providers(now)
        provider_index = {p["entity"]: p for p in providers}
        weather_sources = [{**s, "hourly": len(provider_index.get(s["entity"], {}).get("hourly", [])),
                            "daily": len(provider_index.get(s["entity"], {}).get("daily", []))}
                           for s in live["weather"]["sources"]]
        weather_entities = [{"entity": state.entity_id, "name": state.attributes.get("friendly_name") or state.entity_id, "state": state.state}
                            for state in self.hass.states.async_all("weather")]
        return {"mode_entities":dict(self.mode_entities),"weather_entities":weather_entities,"weather_days":daily_strip(providers,self.config["weather_mode"],now),"weather_sources":weather_sources,"config":self.config,"live":live,"plan":plan,"status":self.status,"error":self.error,"sample_count":len(self.data["samples"]),"imported":self.data["legacy_imports"],"history":history,"prediction_history":prediction_history,"comparison":comparison,"runs":self.data["runs"][-30:][::-1],"forecast_time":self.forecast_time,"active":bool(self.data["active"]),"last_slot":self.data["last_slot"],"morning_completed":self.data.get("morning_completed",""),"last_evening_slot":self.data.get("last_evening_slot","")}

    async def switch(self,entity,on):
        await asyncio.wait_for(self.hass.services.async_call("switch","turn_on" if on else "turn_off",{"entity_id":entity},blocking=True),timeout=15)
        expected="on" if on else "off"
        for _ in range(20):
            if self.state(entity)==expected:
                return
            await asyncio.sleep(.25)
        raise RuntimeError(f"{entity} did not report {expected}")

    async def own_and_on(self,entity):
        async with self.lock:
            if entity not in self.data["active"]:
                self.data["active"].append(entity)
                await self.save() # Persist ownership BEFORE turning on.
        if not self.config["enabled"] or not self.interlock_ok():
            raise RuntimeError("Control disabled before valve activation")
        await self.switch(entity,True)

    async def stop_owned(self):
        # Shut the pump/master off first, then valves in reverse start order.
        active=list(reversed(self.data["active"]))
        master=self.config.get("master")
        if master in active:
            active.remove(master);active.insert(0,master)
        for entity in active:
            try:
                for attempt in range(2):
                    try:
                        await self.switch(entity,False)
                        break
                    except Exception:
                        if attempt==1:
                            raise
                        await asyncio.sleep(1)
                async with self.lock:
                    if entity in self.data["active"]:
                        self.data["active"].remove(entity)
                        await self.save()
            except Exception as exc:
                self.error=f"Unable to verify OFF: {entity}. Check valve locally. {exc}"
                _LOG.error(self.error)
        if self.data["active"]:
            self.status="Valve shutdown needs attention"
            return False
        return True

    def interlock_ok(self):
        return not self.config["interlock"] or self.state(self.config["interlock"])=="on"

    async def run_scheduled(self, now, evening=False):
        # No catch-up after restart. Never repeat the same scheduled slot.
        key=now.strftime("%Y-%m-%d %H:%M")
        slot_key="last_evening_slot" if evening else "last_slot"
        if not self.config["enabled"] or (evening and not self.config["evening_enabled"]) or self.data.get(slot_key)==key:
            return
        if evening and self.data.get("morning_completed") != now.strftime("%Y-%m-%d"):
            self.status="Evening skipped: no completed morning cycle"
            return
        if self.data["active"]:
            self.status="Blocked: previous shutdown unconfirmed"
            return
        self.data[slot_key]=key
        async with self.lock:
            await self.save()
        self.error=""
        try:
            self.status="Checking conditions"
            await self.refresh()
            cfg=copy.deepcopy(self.config)
            self.plan=make_plan(cfg,now,self.live(),self.examples,self.active_forecast(now),self.forecast_rain(now, evening=evening),self.gains)
            if not self.config["enabled"] or not self.interlock_ok():
                self.status="Skipped: disabled or interlock off";return
            if self.plan.get("rain") is not None and self.plan["rain"] >= cfg["rain_limit"]:
                self.status=f"Skipped: forecast rain {self.plan['rain']:.2f} mm >= limit {cfg['rain_limit']:.2f} mm";return
            if self.plan.get("rain") is None:
                _LOG.warning("Retic rainfall forecast unavailable; proceeding with watering because no rain limit can be evaluated")
            self.validate_mappings(cfg, include_probes=False, check_exists=False)
            all_switches=[z["valve"] for z in cfg["zones"]]+([cfg["master"]] if cfg["master"] else [])
            if any(self.state(s)!="off" for s in all_switches):
                self.status="Skipped: valve/master not confirmed off";return
            if not evening and self.plan.get("runtime_limit_exceeded"):
                self.status="Skipped: total runtime exceeds 120 minutes";return
            if evening:
                live_areas=self.live()["areas"]
                area_cfg={a["id"]:a for a in cfg["areas"]}
                plans=[]
                for z in cfg["zones"]:
                    moisture=live_areas.get(z["area"],{}).get("moisture")
                    threshold=area_cfg[z["area"]]["evening_threshold"]
                    if moisture is None or moisture>=threshold:
                        continue
                    minutes=min(cfg["evening_minutes"],z["maximum_minutes"])
                    if cfg["predictive"]:
                        if len(self.examples.get(z["area"],[]))<3:
                            continue
                        minutes=min(minutes,max(1,round((threshold-moisture)/self.gains.get(z["id"],{}).get("gain",z["gain"]))))
                    plans.append({**z,"minutes":minutes})
            else:
                plans=[{**z,"minutes":z["eligible_minutes"]} for z in self.plan.get("zones",[]) if z["eligible_minutes"]>0]
            if not plans:
                self.status=("Skipped: no watering required or fewer than 3 accepted learning days"
                             if cfg["predictive"] else "Skipped: no eligible fixed runtime");return
            if sum(z["minutes"] for z in plans)>120:
                self.status="Skipped: total runtime exceeds 120 minutes";return
            for z in plans:
                if not self.config["enabled"] or not self.interlock_ok():
                    raise RuntimeError("Control interlock opened")
                if any(self.state(s)!="off" for s in all_switches):
                    raise RuntimeError("Another valve or master is not confirmed off")
                if cfg["predictive"] and self.live()["areas"][z["area"]]["moisture"] is None:
                    continue
                self.status=f"Watering {z['name']}"
                await self.own_and_on(z["valve"])
                if cfg["master"]:
                    await self.own_and_on(cfg["master"])
                # Recheck feedback and interlock during bounded run.
                deadline=asyncio.get_running_loop().time()+float(z["minutes"])*60
                while (remaining:=deadline-asyncio.get_running_loop().time())>0:
                    await asyncio.sleep(min(5,remaining))
                    if not self.interlock_ok() or not self.config["enabled"]:
                        raise RuntimeError("Control interlock opened")
                    if any(self.state(s)!="on" for s in self.data["active"]):
                        raise RuntimeError("Watering feedback lost")
                    if any(self.state(s)!="off" for s in all_switches if s not in self.data["active"]):
                        raise RuntimeError("Unexpected valve activation")
                if not await self.stop_owned():
                    raise RuntimeError("Could not verify valve shutdown")
                await asyncio.sleep(2)
            self.status="Evening top-up complete" if evening else "Watering complete"
            if not evening:
                self.data["morning_completed"]=now.strftime("%Y-%m-%d")
                async with self.lock:
                    await self.save()
        except asyncio.CancelledError:
            self.status="Watering stopped"
            raise
        except Exception as exc:
            self.error=str(exc);self.status="Watering interrupted";_LOG.warning("Predictive retic: %s",exc)
        finally:
            if self.data["active"]:
                await self.stop_owned()

    async def stop(self, return_snapshot=True):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.data["active"]:
            await self.stop_owned()
        return self.snapshot() if return_snapshot else None

    async def close(self):
        self.closed=True
        for unsub in self.unsubs:
            unsub()
        if self.valve_unsub:
            self.valve_unsub()
        if self.refresh_task and not self.refresh_task.done():
            self.refresh_task.cancel()
            try:
                await self.refresh_task
            except asyncio.CancelledError:
                pass
        await self.stop(return_snapshot=False)
        if self.data["active"]:
            return False
        await self.save()
        return True
