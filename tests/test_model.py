import importlib.util
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

spec=importlib.util.spec_from_file_location("retic_model",Path(__file__).resolve().parents[1]/"custom_components/predictive_retic/model.py")
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class ModelTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,16,6,30,tzinfo=timezone(timedelta(hours=8)))
        self.cfg=m.defaults()
        self.cfg["weather"]="weather.test"
        self.cfg["areas"]=[{"id":"front","name":"Front","sensors":["sensor.front"],"minimum":60,"fallback_rate":6}]
        self.cfg["zones"]=[{"id":"z","name":"Front","area":"front","valve":"switch.front","minimum_minutes":10,"maximum_minutes":25,"gain":1}]
        self.live={"areas":{"front":{"moisture":60}},"weather":{"temperature":28,"humidity":50,"wind":10}}
    def rows(self,moisture=80,n=50):
        return [{"t":i*m.HOUR,"weather":{"temperature":25,"humidity":60,"wind":10,"rain":0},"areas":{"front":{"moisture":moisture-i*.25,"sources":["sensor.front"],"watering":False}}} for i in range(n)]
    def test_missing(self):
        self.assertIsNone(m.number("unavailable"))
        self.assertIsNone(m.number(float("nan")))
        self.assertEqual(m.average([None,70]),70)
    def test_schedule(self):
        slots=m.next_slots(self.now,[2,5],"06:30",inclusive=True)
        self.assertEqual([x.weekday() for x in slots],[2,5])
        self.assertEqual((slots[1]-slots[0]).days,3)
        self.assertEqual((m.next_slots(slots[1],[2,5],"06:30",inclusive=True)[1]-slots[1]).days,4)
    def test_plan_bounds_rain(self):
        p=m.make_plan(self.cfg,self.now,self.live,{},[],0)
        self.assertEqual(p["zones"][0]["minutes"],18)
        self.assertEqual(m.make_plan(self.cfg,self.now,self.live,{},[],4)["zones"][0]["minutes"],0)
        self.assertEqual(m.make_plan(self.cfg,self.now,self.live,{},[],None)["zones"][0]["minutes"],0)
        self.live["areas"]["front"]["moisture"]=10
        self.assertEqual(m.make_plan(self.cfg,self.now,self.live,{},[],0)["zones"][0]["minutes"],25)
        self.live["areas"]["front"]["moisture"]=100
        self.assertEqual(m.make_plan(self.cfg,self.now,self.live,{},[],0)["zones"][0]["minutes"],0)
    def test_predicted_runtime_visible_when_rain_blocks(self):
        for rain in (None,4):
            z=m.make_plan(self.cfg,self.now,self.live,{},[],rain)["zones"][0]
            self.assertEqual(z["estimated_minutes"],18)
            self.assertEqual(z["eligible_minutes"],0)
            self.assertEqual(z["minutes"],0)
        z=m.make_plan(self.cfg,self.now,self.live,{},[],0)["zones"][0]
        self.assertEqual(z["estimated_minutes"],18)
        self.assertEqual(z["eligible_minutes"],0)
        self.assertIn("Learning",z["eligibility"])
    def test_runtime_with_learning(self):
        examples={"front":[{"t":self.now.timestamp()-i*m.DAY,"rate":6,"moisture":60,"temperature":28,"humidity":50,"wind":10} for i in range(8)]}
        z=m.make_plan(self.cfg,self.now,self.live,examples,[],0)["zones"][0]
        self.assertEqual(z["estimated_minutes"],18)
        self.assertEqual(z["eligible_minutes"],18)
    def test_no_demand_and_no_reading_are_distinct(self):
        self.live["areas"]["front"]["moisture"]=100
        self.assertEqual(m.make_plan(self.cfg,self.now,self.live,{},[],None)["zones"][0]["estimated_minutes"],0)
        self.live["areas"]["front"]["moisture"]=None
        self.assertIsNone(m.make_plan(self.cfg,self.now,self.live,{},[],None)["zones"][0]["estimated_minutes"])
    def test_display_aggregate_runtime_limit(self):
        self.cfg["zones"]=[{**self.cfg["zones"][0],"id":str(i),"valve":"switch.v"+str(i),"maximum_minutes":25} for i in range(5)]
        self.live["areas"]["front"]["moisture"]=10
        examples={"front":[{"t":self.now.timestamp()-i*m.DAY,"rate":6,"moisture":60,"temperature":28,"humidity":50,"wind":10} for i in range(8)]}
        zones=m.make_plan(self.cfg,self.now,self.live,examples,[],0)["zones"]
        self.assertEqual(sum(z["estimated_minutes"] for z in zones),125)
        self.assertEqual(sum(z["eligible_minutes"] for z in zones),0)
        self.assertIn("120 min",zones[0]["eligibility"])
    def test_fixed_mode_no_moisture_or_learning(self):
        self.cfg["predictive"]=False
        self.cfg["default_minutes"]=17
        self.live["areas"]["front"]["moisture"]=None
        p=m.make_plan(self.cfg,self.now,self.live,{},[],0)
        z=p["zones"][0]
        self.assertEqual(p["mode"],"fixed")
        self.assertIsNone(z["estimated_minutes"])
        self.assertEqual(z["fixed_runtime"],17)
        self.assertEqual(z["eligible_minutes"],17)
    def test_fixed_mode_rain_guard(self):
        self.cfg["predictive"]=False
        for rain in (None,4,9):
            z=m.make_plan(self.cfg,self.now,self.live,{},[],rain)["zones"][0]
            self.assertEqual(z["selected_minutes"],15)
            self.assertEqual(z["eligible_minutes"],0)
    def test_fixed_mode_override_and_max(self):
        self.cfg["predictive"]=False
        self.cfg["default_minutes"]=29
        self.assertEqual(m.make_plan(self.cfg,self.now,self.live,{},[],0)["zones"][0]["eligible_minutes"],25)
        self.cfg["zones"][0]["fixed_minutes"]=7
        z=m.make_plan(self.cfg,self.now,self.live,{},[],0)["zones"][0]
        self.assertEqual(z["eligible_minutes"],7)
    def test_fixed_mode_total_guard(self):
        self.cfg["predictive"]=False
        self.cfg["default_minutes"]=25
        self.cfg["zones"]=[{**self.cfg["zones"][0],"id":str(i),"valve":"switch.v"+str(i)} for i in range(5)]
        plan=m.make_plan(self.cfg,self.now,self.live,{},[],0)
        self.assertTrue(plan["runtime_limit_exceeded"])
        self.assertEqual(sum(z["eligible_minutes"] for z in plan["zones"]),0)
    def test_mode_defaults_and_validation(self):
        cfg=m.validate_config({})
        self.assertFalse(cfg["enabled"])
        self.assertTrue(cfg["predictive"])
        self.assertEqual(cfg["default_minutes"],15)
        with self.assertRaises(ValueError):m.validate_config({"predictive":"off"})
        with self.assertRaises(ValueError):m.validate_config({"default_minutes":31})
    def test_training(self):
        examples=m.training_examples(self.rows(),"front")
        self.assertEqual(len(examples),2)
        self.assertAlmostEqual(examples[0]["rate"],6)
    def test_reject_wetting_and_probe_changes(self):
        r=self.rows(n=25)
        r[12]["areas"]["front"]["moisture"]+=9
        self.assertEqual(m.training_examples(r,"front"),[])
        r=self.rows(n=25);r[12]["areas"]["front"]["sources"]=["other"]
        self.assertEqual(m.training_examples(r,"front"),[])
    def test_event_settling(self):
        r=self.rows(n=35)
        self.assertEqual(m.training_examples(r,"front",[{"t":15*m.HOUR,"area":"front"}]),[])
    def test_matching_weather(self):
        ex=[{"t":self.now.timestamp()-i*m.DAY,"rate":5,"moisture":60,"temperature":25,"humidity":60,"wind":10} for i in range(8)]
        ex+= [{"t":self.now.timestamp()-i*m.DAY,"rate":20,"moisture":60,"temperature":40,"humidity":10,"wind":45} for i in range(8)]
        est=m.estimate(ex,{"temperature":25,"humidity":60,"wind":10},60,self.now.timestamp(),3)
        self.assertAlmostEqual(est["rate"],5)
        self.assertEqual(est["matches"],8)
    def test_legacy(self):
        csv="timestamp,temperature,humidity,wind_speed,front_moisture,backyard_moisture,front_watering,backyard_watering\n2026-12-17T10:00:00+08:00,0,0,0,0,80,False,False\ninvalid,22,50,5,40,50,False,False\n"
        rows,rejected=m.import_legacy(csv,"f","b")
        self.assertEqual(rejected,1);self.assertIsNone(rows[0]["weather"]["temperature"]);self.assertIsNone(rows[0]["areas"]["f"]["moisture"]);self.assertEqual(rows[0]["areas"]["b"]["moisture"],80)
    def test_validate(self):
        self.assertEqual(m.validate_config(self.cfg)["days"],[2,5])
        self.cfg["zones"][0]["maximum_minutes"]=31
        with self.assertRaises(ValueError):m.validate_config(self.cfg)
    def test_unavailable(self):
        self.live["areas"]["front"]["moisture"]=None
        self.assertEqual(m.make_plan(self.cfg,self.now,self.live,{},[],0)["zones"][0]["minutes"],0)

if __name__=="__main__":unittest.main()
