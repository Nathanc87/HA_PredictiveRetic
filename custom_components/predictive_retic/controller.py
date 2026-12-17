"""Persistent sampling, weather forecasts and supervised valve sequencing."""
from __future__ import annotations

import asyncio
import copy
import logging
from datetime import datetime, timedelta, timezone

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_change, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .model import (DAY, HOUR, MAX_ROWS, average, defaults, import_legacy, make_plan,
                    next_slots, number, stamp, training_examples, validate_config)

_LOG = logging.getLogger(__name__)
DOMAIN = "predictive_retic"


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
        self.data = {"config": {**defaults(), "name": entry.title}, "samples": [], "events": [], "runs": [], "active": [], "starts": {}, "last_slot": "", "legacy_imports": 0}
        self.lock = asyncio.Lock()
        self.update_lock = asyncio.Lock()
        self.task = None
        self.refresh_task = None
        self.unsubs = []
        self.valve_unsub = None
        self.forecast = []
        self.daily = []
        self.forecast_time = 0
        self.examples = {}
        self.plan = {}
        self.status = "Initializing"
        self.error = ""
        self.closed = False
        self.configuring = False

    @property
    def config(self):
        return self.data["config"]

    def state(self, entity):
        obj = self.hass.states.get(entity) if entity else None
        return obj.state if obj else "unknown"

    def read_sensor(self, entity, kind=None):
        obj = self.hass.states.get(entity) if entity else None
        if not obj:
            return None
        if kind:
            return convert(obj.state, obj.attributes.get("unit_of_measurement"), kind)
        return number(obj.state)

    def live(self):
        now = dt_util.utcnow()
        weather = self.hass.states.get(self.config["weather"])
        attrs = weather.attributes if weather and weather.state not in ("unknown","unavailable") else {}
        # Do not use stale attributes on unavailable weather entities.
        w = {
            "temperature": convert(attrs.get("temperature"), attrs.get("temperature_unit"), "temperature"),
            "humidity": number(attrs.get("humidity"),0,100),
            "wind": convert(attrs.get("wind_speed"), attrs.get("wind_speed_unit"), "wind"),
            "rain": self.read_sensor(self.config["rain_actual"], "rain"),
        }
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

    async def start(self):
        saved = await self.store.async_load()
        if saved:
            self.data.update(saved)
        self.data["config"] = validate_config(self.data["config"])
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
        if now.weekday() in self.config["days"] and now.strftime("%H:%M")==self.config["time"]:
            if not self.task or self.task.done():
                self.task=self.hass.async_create_task(self.run_scheduled(now),name="retic_schedule")
        if now.minute==0 and (not self.refresh_task or self.refresh_task.done()):
            self.refresh_task=self.hass.async_create_task(self.refresh(sample=True),name="retic_hourly")

    async def fetch_forecast(self):
        self.daily, hourly = [], []
        entity = self.config["weather"]
        obj=self.hass.states.get(entity) if entity else None
        if not obj or obj.state in ("unavailable","unknown"):
            self.forecast=[]; self.forecast_time=0
            return
        attrs=obj.attributes
        for kind, dest in (("hourly",hourly),("daily",self.daily)):
            try:
                res=await asyncio.wait_for(self.hass.services.async_call("weather","get_forecasts",{"entity_id":entity,"type":kind},blocking=True,return_response=True),timeout=15)
                rows=(res or {}).get(entity,{}).get("forecast",[])
                for item in rows:
                    ts=stamp(item.get("datetime"))
                    if ts is None:
                        continue
                    temperature=convert(item.get("temperature"),attrs.get("temperature_unit"),"temperature")
                    if kind=="daily":
                        low=convert(item.get("templow"),attrs.get("temperature_unit"),"temperature")
                        if low is not None and temperature is not None:
                            temperature=(low+temperature)/2
                        local=dt_util.as_local(datetime.fromtimestamp(ts,timezone.utc))
                        start=local.replace(hour=0,minute=0,second=0,microsecond=0)
                        ts=start.timestamp()
                        end=(start+timedelta(days=1)).timestamp()
                    else:
                        end=ts+HOUR
                    dest.append({"start":ts,"end":end,"temperature":temperature,"humidity":number(item.get("humidity"),0,100),"wind":convert(item.get("wind_speed"),attrs.get("wind_speed_unit"),"wind"),"rain":convert(item.get("precipitation"),attrs.get("precipitation_unit"),"rain"),"kind":kind})
            except Exception as exc:
                _LOG.debug("Retic %s forecast unavailable: %s",kind,exc)
        # Hourly rows win when both cover a timestamp; daily fills the rest.
        self.forecast=sorted(hourly,key=lambda p:p["start"])+sorted(self.daily,key=lambda p:p["start"])
        self.forecast_time=dt_util.utcnow().timestamp() if self.forecast else 0

    def forecast_rain(self, now):
        if not self.config["weather"]:
            return None
        slot=next_slots(now.replace(second=0,microsecond=0),self.config["days"],self.config["time"],inclusive=True)[0]
        # Preserve the user's existing daily rain sensor if selected.
        if slot.date()==now.date() and self.config["rain_forecast"]:
            return self.read_sensor(self.config["rain_forecast"],"rain")
        if not self.forecast_time or now.timestamp()-self.forecast_time>2*HOUR:
            return None
        midnight=slot.replace(hour=0,minute=0,second=0,microsecond=0)
        start,end=midnight.timestamp(),(midnight+timedelta(days=1)).timestamp()
        for row in self.daily:
            if row["start"]<=start<row["end"] and row["rain"] is not None:
                return row["rain"]
        # Hourly-only providers: total the 24 hours from the scheduled run,
        # and require full coverage rather than substituting 0 for missing rain.
        start=slot.timestamp()
        end=start+DAY
        rows={r["start"]:r for r in self.forecast if r["kind"]=="hourly" and r["start"]<end and r["end"]>start}
        if not rows or any(r["rain"] is None for r in rows.values()):
            return None
        coverage=sorted((max(start,r["start"]),min(end,r["end"]),r["rain"]*(min(end,r["end"])-max(start,r["start"]))/HOUR) for r in rows.values())
        cursor=start; total=0
        for a,b,rain in coverage:
            if abs(a-cursor)>2:
                return None
            cursor=b; total+=rain
        return round(total,2) if cursor>=end-2 else None

    async def refresh(self,sample=False):
        async with self.update_lock:
            if self.closed:
                return
            live=self.live()
            if sample:
                async with self.lock:
                    # One row per UTC hour, not per template evaluation.
                    bucket=int(live["t"]//HOUR)
                    self.data["samples"]=[r for r in self.data["samples"] if int(r["t"]//HOUR)!=bucket]+[live]
                    self.data["samples"].sort(key=lambda r:r["t"])
                    self.data["samples"]=self.data["samples"][-MAX_ROWS:]
                    await self.save()
            await self.fetch_forecast()
            cfg=copy.deepcopy(self.config)
            rows=list(self.data["samples"]); events=list(self.data["events"])
            def calculate():
                return {a["id"]:training_examples(rows,a["id"],events,cfg["settle_hours"]) for a in cfg["areas"]}
            self.examples=await self.hass.async_add_executor_job(calculate)
            now=dt_util.now()
            live=self.live()
            rain=self.forecast_rain(now)
            self.plan=make_plan(cfg,now,live,self.examples,self.forecast,rain)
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

    async def _configure(self, value):
        if self.task and not self.task.done():
            raise ValueError("Stop the current watering run before changing settings")
        if self.data["active"]:
            raise ValueError("Resolve the pending valve shutdown first")
        cfg=validate_config(value)
        # Reject accidentally selected non-existent entities at configuration time.
        entities=[cfg[x] for x in ("weather","rain_forecast","rain_actual","interlock","master") if cfg[x]]
        entities.extend(s for a in cfg["areas"] for s in a["sensors"])
        entities.extend(z["valve"] for z in cfg["zones"])
        missing=[s for s in entities if not self.hass.states.get(s)]
        if missing:
            raise ValueError("Unknown entities: "+", ".join(missing))
        async with self.lock:
            self.data["config"]=cfg
            await self.save()
        self.bind_valves()
        await self.refresh()
        return self.snapshot()

    async def import_csv(self, content, front, back):
        if front==back or not {front,back}.issubset({a["id"] for a in self.config["areas"]}):
            raise ValueError("Choose distinct front and backyard areas")
        rows,rejected=await self.hass.async_add_executor_job(import_legacy,content,front,back)
        now=dt_util.utcnow().timestamp()
        rows=[r for r in rows if now-3*366*DAY <= r["t"] <= now+HOUR]
        if not rows:
            raise ValueError("No valid, recent timestamped CSV rows found")
        async with self.lock:
            existing={int(r["t"]//HOUR):r for r in self.data["samples"]}
            added=0
            for row in rows:
                k=int(row["t"]//HOUR)
                if k not in existing:
                    existing[k]=row;added+=1
            self.data["samples"]=sorted(existing.values(),key=lambda r:r["t"])[-MAX_ROWS:]
            self.data["legacy_imports"]+=added
            await self.save()
        await self.refresh()
        return {"added":added,"rejected":rejected,"snapshot":self.snapshot()}

    def snapshot(self):
        live=self.live()
        # Recalculate the display from current probes between hourly learning updates.
        now=dt_util.now()
        plan=make_plan(self.config,now,live,self.examples,self.forecast,self.forecast_rain(now))
        cutoff=now.timestamp()-7*DAY
        history=[{"t":r["t"],"areas":{aid:a.get("moisture") for aid,a in r["areas"].items()},"weather":r.get("weather",{})} for r in self.data["samples"] if r["t"]>=cutoff]
        return {"config":self.config,"live":live,"plan":plan,"status":self.status,"error":self.error,"sample_count":len(self.data["samples"]),"imported":self.data["legacy_imports"],"history":history,"runs":self.data["runs"][-30:][::-1],"forecast_time":self.forecast_time,"active":bool(self.data["active"]),"last_slot":self.data["last_slot"]}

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

    async def run_scheduled(self, now):
        # No catch-up after restart. Never repeat the same scheduled slot.
        key=now.strftime("%Y-%m-%d %H:%M")
        if not self.config["enabled"] or self.data["last_slot"]==key:
            return
        if self.data["active"]:
            self.status="Blocked: previous shutdown unconfirmed"
            return
        self.data["last_slot"]=key
        async with self.lock:
            await self.save()
        self.error=""
        try:
            self.status="Checking conditions"
            await self.refresh()
            cfg=self.config
            self.plan=make_plan(cfg,now,self.live(),self.examples,self.forecast,self.forecast_rain(now))
            if not cfg["enabled"] or not self.interlock_ok():
                self.status="Skipped: disabled or interlock off";return
            if self.plan.get("rain") is None or self.plan["rain"]>=cfg["rain_limit"]:
                self.status="Skipped: rain limit or missing forecast";return
            all_switches=[z["valve"] for z in cfg["zones"]]+([cfg["master"]] if cfg["master"] else [])
            if any(self.state(s)!="off" for s in all_switches):
                self.status="Skipped: valve/master not confirmed off";return
            plans=[z for z in self.plan.get("zones",[]) if z["minutes"]>0 and self.plan["areas"][z["area"]]["examples"]>=3]
            if not plans:
                self.status="Skipped: no watering required or fewer than 3 accepted learning days";return
            if sum(z["minutes"] for z in plans)>120:
                self.status="Skipped: total runtime exceeds 120 minutes";return
            for z in plans:
                if not cfg["enabled"] or not self.interlock_ok():
                    raise RuntimeError("Control interlock opened")
                if any(self.state(s)!="off" for s in all_switches):
                    raise RuntimeError("Another valve or master is not confirmed off")
                area=self.live()["areas"][z["area"]]
                if area["moisture"] is None:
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
            self.status="Watering complete"
        except asyncio.CancelledError:
            self.status="Watering stopped"
            raise
        except Exception as exc:
            self.error=str(exc);self.status="Watering interrupted";_LOG.warning("Predictive retic: %s",exc)
        finally:
            if self.data["active"]:
                await self.stop_owned()

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.data["active"]:
            await self.stop_owned()
        return self.snapshot()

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
        await self.stop()
        if self.data["active"]:
            return False
        await self.save()
        return True
