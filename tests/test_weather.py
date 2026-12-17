"""Weather source fusion tests without a Home Assistant installation."""
import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]/"custom_components/predictive_retic"
def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT/(name+".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
w, m = load("weather"), load("model")
H = 3600
DAY = 24*H

def daily(start=0, temp=25, rain=0, cond="sunny", **extra):
    return {"start":start,"end":start+DAY,"temperature":temp,"rain":rain,"condition":cond,**extra}
def hours(start=0, n=24, rain=0, temp=20):
    return [{"start":start+i*H,"end":start+(i+1)*H,"rain":rain,"temperature":temp,"condition":"cloudy"} for i in range(n)]

class WeatherTests(unittest.TestCase):
    def test_average_and_missing(self):
        rows=[{"temperature":30,"humidity":None,"wind":0,"condition":"sunny"},
              {"temperature":20,"humidity":70,"wind":10,"condition":"cloudy"}]
        out=w.combine(rows,"average")
        self.assertEqual((out["temperature"],out["humidity"],out["wind"],out["condition"]),(25,70,5,"sunny"))
        self.assertIsNone(w.combine([],"average")["temperature"])
    def test_priority_fills_fields(self):
        rows=[{"temperature":30,"condition":"sunny"},{"temperature":20,"humidity":70,"condition":"cloudy"}]
        self.assertEqual(w.combine(rows,"priority")["temperature"],30)
        self.assertEqual(w.combine(rows,"priority")["humidity"],70)
        self.assertEqual(w.combine(rows[1:],"priority")["condition"],"cloudy")
    def test_majority(self):
        rows=[{"condition":"sunny"},{"condition":"rainy"},{"condition":"rainy"}]
        self.assertEqual(w.combine(rows,"average")["condition"],"rainy")
        self.assertEqual(w.combine(rows,"priority")["condition"],"sunny")
    def test_hourly_and_daily_priority_per_provider(self):
        a={"daily":[daily(temp=30,humidity=50)],"hourly":hours(n=1,temp=20)}
        b={"daily":[daily(temp=24,humidity=60)],"hourly":[]}
        result=w.merge_forecasts([a,b],"average")
        self.assertEqual(result[0]["temperature"],22)
        self.assertEqual(result[0]["humidity"],55)
        self.assertEqual(result[1]["temperature"],27)
        self.assertEqual(w.merge_forecasts([a,b],"priority")[0]["temperature"],20)
    def test_no_duplicate_provider_weight(self):
        a={"daily":[daily(temp=30)],"hourly":hours(n=1,temp=20)}
        b={"daily":[daily(temp=24)],"hourly":[]}
        self.assertEqual(w.merge_forecasts([a,b],"average")[0]["temperature"],22)
    def test_guard_highest_not_average(self):
        a={"daily":[daily(rain=0)]}
        b={"daily":[daily(rain=8)]}
        self.assertEqual(w.conservative_rain([a,b],0,DAY,0,1),8)
        self.assertEqual(w.conservative_rain([a,b],0,DAY,0,10),10)
    def test_rain_unknown_and_zero(self):
        self.assertIsNone(w.conservative_rain([],0,DAY,0))
        self.assertEqual(w.conservative_rain([],0,DAY,0,0),0)
        self.assertEqual(w.conservative_rain([{"hourly":hours(rain=0)}],0,DAY,0),0)
        self.assertIsNone(w.conservative_rain([{"hourly":hours(n=23,rain=0)}],0,DAY,0))
        rows=hours(); rows[13]["rain"]=None
        self.assertIsNone(w.conservative_rain([{"hourly":rows}],0,DAY,0))
    def test_partial_sources_not_joined_for_rain(self):
        self.assertIsNone(w.conservative_rain([{"hourly":hours(n=12)},{"hourly":hours(start=12*H,n=12)}],0,DAY,0))
    def test_future_rain_24h_guard(self):
        p={"daily":[daily(rain=0)],"hourly":hours(start=6*H,rain=.2)}
        self.assertAlmostEqual(w.conservative_rain([p],0,DAY,6*H),4.8)
    def test_daily_cards_local_date(self):
        now=datetime(2026,12,17,10,tzinfo=timezone(timedelta(hours=8)))
        start=now.replace(hour=0).timestamp()
        days=w.daily_strip([{"daily":[daily(start,temp=25,rain=3,high=30,low=20)]}],"average",now)
        self.assertEqual(len(days),7)
        self.assertEqual((days[0]["date"],days[0]["high"],days[0]["rain"],days[0]["condition"]),("2026-12-17",30,3,"sunny"))
        self.assertEqual(days[1]["sources"],0)
        self.assertIsNone(days[1]["rain"])
    def test_migrate_old_single_entity(self):
        cfg=m.validate_config({"weather":"weather.old"})
        self.assertEqual(cfg["weather_sources"],["weather.old"])
        cfg["weather_sources"]=[]
        self.assertEqual(m.validate_config(cfg)["weather"],"")
    def test_validate_sources(self):
        self.assertEqual(m.validate_config({"weather_sources":["weather.a","weather.b","weather.a"]})["weather_sources"],["weather.a","weather.b"])
        with self.assertRaises(ValueError):m.validate_config({"weather_sources":["sensor.a"]})
        with self.assertRaises(ValueError):m.validate_config({"weather_mode":"other"})
        with self.assertRaises(ValueError):m.validate_config({"weather_sources":["weather."+str(i) for i in range(6)]})

if __name__=="__main__":
    unittest.main()
