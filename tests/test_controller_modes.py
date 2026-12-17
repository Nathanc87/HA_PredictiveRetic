"""Mocked scheduler/mode tests. No Home Assistant or physical valve required."""
import asyncio
import copy
import importlib
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

def fake_module(name, **attrs):
    mod = ModuleType(name)
    mod.__dict__.update(attrs)
    return mod

ROOT = Path(__file__).resolve().parents[1]/"custom_components"/"predictive_retic"
pkg = fake_module("retic_test_package", __path__=[str(ROOT)])
registry = SimpleNamespace(async_get=lambda entity: None)

class MemoryStore:
    def __init__(self, *args):self.saved=None
    async def async_save(self, data):self.saved=copy.deepcopy(data)

now=datetime(2026,12,16,6,30,tzinfo=timezone(timedelta(hours=8)))
dt=SimpleNamespace(utcnow=lambda:now,now=lambda:now,as_local=lambda d:d)
mods={
    "retic_test_package":pkg,
    "homeassistant":fake_module("homeassistant",__path__=[]),
    "homeassistant.core":fake_module("homeassistant.core",callback=lambda f:f),
    "homeassistant.helpers":fake_module("homeassistant.helpers",__path__=[]),
    "homeassistant.helpers.entity_registry":fake_module("homeassistant.helpers.entity_registry",async_get=lambda hass:registry),
    "homeassistant.helpers.event":fake_module("homeassistant.helpers.event",async_track_time_change=lambda *a,**k:None,async_track_state_change_event=lambda *a,**k:None),
    "homeassistant.helpers.storage":fake_module("homeassistant.helpers.storage",Store=MemoryStore),
    "homeassistant.util":fake_module("homeassistant.util",__path__=[],dt=dt),
}
with patch.dict(sys.modules,mods):
    mod=importlib.import_module("retic_test_package.controller")

class ControllerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.states={x:SimpleNamespace(state=s) for x,s in [("weather.test","sunny"),("switch.valve","off"),("binary_sensor.permission","on")]}
        self.ctl=mod.ReticController(SimpleNamespace(states=SimpleNamespace(get=self.states.get)),SimpleNamespace(title="Retic",entry_id="test"))
        cfg=self.ctl.config
        cfg.update(weather_sources=["weather.test"],interlock="binary_sensor.permission",enabled=True,predictive=False,default_minutes=15)
        cfg["areas"]=[{"id":"front","name":"Front","sensors":["sensor.absent"],"minimum":60,"fallback_rate":6}]
        cfg["zones"]=[{"id":"valve","name":"Test valve","area":"front","valve":"switch.valve","minimum_minutes":10,"maximum_minutes":25,"gain":1,"fixed_minutes":0}]
        self.ctl.data["config"]=mod.validate_config(cfg)
        self.ctl.refresh=AsyncMock()
        self.ctl.live=lambda:{"weather":{},"areas":{"front":{"moisture":None}}}
        self.ctl.active_forecast=lambda _now:[]
        self.ctl.forecast_rain=lambda _now:0
        self.ctl.bind_valves=lambda:None
        self.ctl.snapshot=lambda:{"config":copy.deepcopy(self.ctl.config)}
        self.commands=[]
        async def switch(entity,on):
            self.commands.append((entity,on))
            self.states[entity].state="on" if on else "off"
        self.ctl.switch=switch
    async def run_fast(self):
        # Advance a mock clock rather than waiting 15 real minutes.
        clock=[0.0]
        async def sleep(seconds):clock[0]+=seconds
        fake_asyncio=SimpleNamespace(get_running_loop=lambda:SimpleNamespace(time=lambda:clock[0]),sleep=sleep,CancelledError=asyncio.CancelledError)
        with patch.object(mod,"asyncio",fake_asyncio):
            await self.ctl.run_scheduled(now)
        return clock[0]
    async def test_fixed_schedule_runs_without_probe(self):
        elapsed=await self.run_fast()
        self.assertEqual(self.commands,[("switch.valve",True),("switch.valve",False)])
        self.assertEqual(elapsed,902)
        self.assertFalse(self.ctl.data["active"])
    async def test_predictive_does_not_run_without_probe(self):
        self.ctl.config["predictive"]=True
        await self.run_fast()
        self.assertEqual(self.commands,[])
    async def test_disabled_does_not_run(self):
        self.ctl.config["enabled"]=False
        await self.run_fast()
        self.assertEqual(self.commands,[])
    async def test_rain_blocks_fixed(self):
        self.ctl.forecast_rain=lambda _:None
        await self.run_fast()
        self.assertEqual(self.commands,[])
    async def test_interlock_blocks_fixed(self):
        self.states["binary_sensor.permission"].state="off"
        await self.run_fast()
        self.assertEqual(self.commands,[])
    async def test_disable_stops_owned_and_persists(self):
        self.states["switch.valve"].state="on"
        self.ctl.data["active"]=["switch.valve"]
        await self.ctl.set_mode("enabled",False)
        self.assertFalse(self.ctl.config["enabled"])
        self.assertFalse(self.ctl.store.saved["config"]["enabled"])
        self.assertEqual(self.commands,[("switch.valve",False)])
        self.assertFalse(self.ctl.data["active"])
    async def test_setting_save_cannot_reenable_stale_form(self):
        stale=copy.deepcopy(self.ctl.config)
        self.states["sensor.absent"]=SimpleNamespace(state="unknown")
        await self.ctl.set_mode("enabled",False)
        stale["default_minutes"]=20
        await self.ctl.configure(stale)
        self.assertFalse(self.ctl.config["enabled"])
        self.assertEqual(self.ctl.config["default_minutes"],20)
    async def test_toggle_mode_does_not_start_valves(self):
        await self.ctl.set_mode("predictive",True)
        self.assertTrue(self.ctl.config["predictive"])
        self.assertEqual(self.commands,[])
    async def test_internal_switch_rejected_as_valve(self):
        self.ctl.mode_entities["enabled"]="switch.valve"
        with self.assertRaisesRegex(ValueError,"mode switches"):
            self.ctl.validate_mappings(self.ctl.config,include_probes=False)

if __name__=="__main__":unittest.main()
