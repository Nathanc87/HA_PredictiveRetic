"""Regression tests for history files and copied logs."""
import importlib.util
from pathlib import Path
from datetime import timezone, timedelta
import unittest

spec=importlib.util.spec_from_file_location("retic_model",Path(__file__).resolve().parents[1]/"custom_components/predictive_retic/model.py")
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

HEADER="timestamp,temperature,humidity,wind_speed,front_moisture,front_drying_rate,front_watering,backyard_moisture,backyard_drying_rate,backyard_watering"
ROW="2026-09-27T10:00:00.234094+08:00, 17.6, 74.0, 2.0, 74.0, 0.0, False, 84.0, 0.0, False"

class ImportTests(unittest.TestCase):
    def test_original(self):
        rows,rejected=m.import_legacy(HEADER+"\n"+ROW,"front","back")
        self.assertEqual((len(rows),rejected),(1,0))
        self.assertEqual(rows[0]["areas"]["front"]["moisture"],74)
    def test_headerless(self):
        rows,rejected=m.import_legacy(ROW,"front","back")
        self.assertEqual((len(rows),rejected),(1,0))
    def test_bom_whitespace_repeated_header(self):
        text="\n \ufeff"+HEADER.upper().replace(",",", ")+"\n"+ROW+"\n"+HEADER+"\n"+ROW
        self.assertEqual(len(m.import_legacy(text,"front","back")[0]),2)
    def test_tab_separated(self):
        rows,rejected=m.import_legacy((HEADER+"\n"+ROW).replace(",","\t"),"front","back")
        self.assertEqual((len(rows),rejected),(1,0))
    def test_semicolon_separated(self):
        rows,rejected=m.import_legacy((HEADER+"\n"+ROW).replace(",",";"),"front","back")
        self.assertEqual((len(rows),rejected),(1,0))
    def test_invalid_row(self):
        rows,rejected=m.import_legacy(HEADER+"\n"+ROW+"\nwrong,record","front","back")
        self.assertEqual((len(rows),rejected),(1,1))
    def test_missing_weather_is_not_zero(self):
        text="timestamp,front_moisture,backyard_moisture,front_watering,backyard_watering\n2026-09-27T10:00:00+08:00,74,84,unknown,off"
        rows,_=m.import_legacy(text,"front","back")
        self.assertIsNone(rows[0]["weather"]["temperature"])
        self.assertIsNone(rows[0]["areas"]["front"]["watering"])
        self.assertIs(rows[0]["areas"]["back"]["watering"],False)
    def test_local_timezone(self):
        text=HEADER+"\n"+ROW.replace("+08:00","")
        rows,rejected=m.import_legacy(text,"front","back",timezone(timedelta(hours=8)))
        self.assertEqual(rows[0]["t"],m.stamp(ROW.split(",")[0]))
        self.assertEqual(rejected,0)
    def test_empty_and_unknown(self):
        with self.assertRaisesRegex(ValueError,"empty"):m.import_legacy("","front","back")
        with self.assertRaisesRegex(ValueError,"Missing:"):m.import_legacy("foo,bar\n1,2","front","back")

if __name__=="__main__":unittest.main()
