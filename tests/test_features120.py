"""Проверки сохранения настроек и разбора истории нагрева."""

import json
import unittest

from coolmind.config import defaults
from coolmind.settings import merge_settings
from coolmind.storage import History


class SettingsTests(unittest.TestCase):
    def test_merge_preserves_tray_mode_language_and_unknown_fields(self):
        before = defaults()
        current = dict(before, mode="auto", language="ru", custom=1)
        result = merge_settings(before, current, {"hot_cpu_c": 95, "interval_seconds": 5})
        self.assertEqual(result, dict(current, hot_cpu_c=95))

    def test_conflict_and_invalid_value(self):
        before = defaults()
        with self.assertRaises(ValueError):
            merge_settings(before, dict(before, hot_cpu_c=92), {"hot_cpu_c": 95})
        with self.assertRaises(ValueError):
            merge_settings(before, before, {"interval_seconds": 0})


class HeatTests(unittest.TestCase):
    def setUp(self):
        self.history = History(":memory:")
        self.addCleanup(self.history.close)
        self.cfg = dict(defaults(), hot_cpu_c=90, hot_seconds=10)

    def add(self, ts, temperature, process=None, **info):
        db = self.history.db
        sample = db.execute("INSERT INTO samples(ts,cpu_temp,info) VALUES(?,?,?)",
                            (ts, temperature, json.dumps(info))).lastrowid
        if process:
            db.execute("INSERT INTO leaders VALUES(?,?,?,?,?,?,?)",
                       (sample, 1, 0, process, "", 37, 1))

    def test_threshold_gaps_and_pause(self):
        for ts, temp, name in [(0, 91, "app.exe"), (5, 95, "other.exe"),
                               (10, 92, "app.exe"), (15, 90, None),
                               (20, 97, None), (40, 99, None),
                               (45, 99, None), (50, 99, None), (55, None, None)]:
            self.add(ts, temp, name, **({"sample_continues": False} if ts == 45 else {}))
        result = self.history.heat(0, 60, self.cfg)
        self.assertTrue(result["has_readings"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["episodes"], [dict(start=0, end=10, peak=95, seconds=10,
            processes=[dict(name="app.exe", cpu=37), dict(name="other.exe", cpu=37)])])

    def test_historical_interval_and_missing_sensor(self):
        self.add(0, None)
        self.assertFalse(self.history.heat(0, 20, self.cfg)["has_readings"])
        for ts in (2, 9, 16):
            self.add(ts, 91, poll_seconds=4)
        self.assertEqual(self.history.heat(0, 20, dict(self.cfg, interval_seconds=1))["total"], 1)

    def test_limits_cards_to_latest_thirty(self):
        for start in range(0, 640, 20):
            for offset in (0, 5, 10):
                self.add(start + offset, 91)
            self.add(start + 15, 90)
        result = self.history.heat(0, 640, self.cfg)
        self.assertEqual(result["total"], 32)
        self.assertEqual(len(result["episodes"]), 30)
        self.assertEqual(result["episodes"][0]["start"], 620)
