"""Тесты без Windows, сторонних служб, реальных процессов и датчиков."""

from datetime import datetime
from pathlib import Path
import tempfile
import unittest

from coolmind.analysis import Analyzer, cpu_share, day_parts
from coolmind.categories import classify, describe
from coolmind.config import defaults, read_config, save_config, validate
from coolmind.i18n import get_language, set_language
from coolmind.storage import History, leaders


def process(pid=8, created=100, cpu=26, ram_mb=200):
    return dict(pid=pid, created=created, name="example.exe", cpu=cpu, ram_mb=ram_mb, code="other")


def sample(**overrides):
    metrics = dict(cpu=67, ram=34, cpu_temp=91, gpu_temp=None, plugged=False, battery_percent=14)
    metrics.update(overrides)
    return metrics


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.a = Analyzer()
        self.cfg = defaults()

    def test_normalization(self):
        self.assertEqual(cpu_share(30, 5, 24), 25)
        self.assertEqual(cpu_share(5, 5, 24), 4.167)
        self.assertEqual(cpu_share(6, 5, 1), 100)
        self.assertEqual(cpu_share(-5, 5, 1), 0)
        self.assertEqual(cpu_share(1, 0, 0), 0)

    def test_complete_episode_includes_first_two_minutes(self):
        for now in range(0, 120, 5):
            heavy, episodes, *_ = self.a.step(now, {}, [process(cpu=37 if now == 10 else 26)], self.cfg)
            self.assertEqual((heavy, episodes), ([], []))
        heavy, episodes, *_ = self.a.step(120, {}, [process()], self.cfg)
        self.assertEqual(heavy, [process()])
        self.assertEqual((episodes[0]["start"], episodes[0]["end"], episodes[0]["peak"]), (0, 120, 37))
        self.assertFalse(self.a.step(125, {}, [process(cpu=25)], self.cfg)[0])
        self.assertFalse(self.a.step(130, {}, [process()], self.cfg)[0])

    def test_pid_reuse_interruption_and_gaps(self):
        cfg = dict(self.cfg, heavy_seconds=10)
        for i, row in [(0, process()), (5, process()), (10, process(created=200)), (15, None),
                       (20, process()), (25, process()), (120, process()), (119, process())]:
            self.assertFalse(self.a.step(i, {}, [row] if row else [], cfg)[0])

    def test_battery_only_known_intervals(self):
        result = [self.a.step(i, sample(plugged=p), [], self.cfg)[2]
                  for i, p in [(0, True), (5, False), (10, False), (15, None),
                               (20, False), (500, False), (505, False)]]
        self.assertEqual(result, [0, 0, 5, 0, 0, 0, 5])

    def test_warning_thresholds_and_restart(self):
        for now in range(0, 661, 5):
            alerts = self.a.step(now, sample(), [], self.cfg)[3]
            self.assertEqual("battery" in alerts, now in (0, 600))
            self.assertEqual("hot" in alerts, now in (60, 660))
        new = Analyzer(self.a.last_alerts)
        self.assertFalse(new.step(665, sample(), [], self.cfg)[3])

    def test_alerts_follow_current_language(self):
        self.addCleanup(set_language, get_language())
        config = dict(self.cfg, hot_seconds=5)
        set_language("ru")
        self.assertEqual(
            self.a.step(0, sample(), [], config)[3]["battery"],
            "Осталось 14% заряда при высокой нагрузке. Сохраните работу и подключите питание.",
        )
        set_language("en")
        self.assertEqual(
            self.a.step(5, sample(), [], config)[3]["hot"],
            "CPU at 91 °C. The temperature has stayed above 90 °C for 5 s. "
            "Reduce the workload and check airflow.",
        )
        self.assertEqual(
            Analyzer().step(0, sample(), [], config)[3]["battery"],
            "14% battery remaining under heavy load. Save your work and plug in.",
        )

    def test_missing_sensor_breaks_streak(self):
        for now in range(0, 91, 5):
            value = None if now == 40 else 90 if now == 50 else 91
            self.assertFalse(self.a.step(now, sample(cpu_temp=value, plugged=True), [], self.cfg)[3])

    def test_low_charge_and_high_gpu(self):
        for m in (sample(battery_percent=15), sample(cpu=59), sample(plugged=None)):
            self.assertNotIn("battery", self.a.step(1, m, [], self.cfg)[3])
        self.assertIn("battery", self.a.step(5, sample(cpu=1, gpu_load=80), [], self.cfg)[3])

    def test_roles(self):
        for exe, code in [("Teams.exe", "teams"), ("DISCORD.EXE", "discord"),
                          ("MsMpEng.exe", "defender"), ("SearchIndexer.exe", "search"),
                          ("TiWorker.exe", "update"), ("OneDrive.exe", "onedrive"),
                          ("chrome.exe", "browser")]:
            self.assertEqual(classify(exe), code)
            self.assertTrue(describe(code)["advice"])
        self.assertEqual(classify("msedge.exe", renderer=True, startup=True), "tab+startup")
        self.assertEqual(classify("svchost.exe", update_service=True), "update")

    def test_description_follows_current_language(self):
        self.addCleanup(set_language, get_language())
        set_language("ru")
        self.assertIn("Автозагрузка", describe("other+startup")["category"])
        set_language("en")
        other = describe("unknown+startup")
        self.assertEqual(other["category"], "App / Startup")
        self.assertIn("Startup apps in Task Manager", other["advice"])
        self.assertEqual(describe("tab")["category"], "Browser / tab or frame")
        set_language("ru")
        self.assertEqual(describe("tab")["category"], "Браузер / вкладка или фрейм")

    def test_midnight(self):
        midnight = datetime(2026, 1, 1).timestamp()
        self.assertEqual([(d, b-a) for d, a, b in day_parts(midnight-50, midnight+70)],
                         [("2025-12-31", 50), ("2026-01-01", 70)])


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.h = History(self.path / "mock.db")
        self.addCleanup(self.h.close)
        self.now = datetime(2026, 4, 10, 12).timestamp()

    def test_empty(self):
        data = self.h.report(self.now, defaults())
        self.assertEqual(data["latest"], {})
        self.assertFalse(data["week"]["battery"])

    def test_baseline_is_not_zero_cpu(self):
        self.h.save(self.now, sample(cpu=None), [process()], [], 0, {}, 14)
        day = self.h.report(self.now, defaults())["today"]
        self.assertFalse(day["top_cpu"])
        self.assertEqual(day["top_ram"][0]["ram_mb"], 200)

    def test_two_top_tens_and_peaks(self):
        rows = [process(pid=i, cpu=i, ram_mb=100-i) for i in range(10, 31)]
        self.assertEqual(len(leaders(rows)), 20)
        self.h.save(self.now-5, sample(), rows, [], 5, {"hot": "x"}, 14)
        self.h.save(self.now, sample(cpu_temp=None), [process(30, cpu=25, ram_mb=500)], [], 5, {}, 14)
        report = self.h.report(self.now, defaults())
        self.assertIsNone(report["latest"]["cpu_temp"])
        self.assertEqual(self.h.last_alerts(), {"hot": self.now-5})
        for period in (report["today"], report["week"]):
            self.assertEqual(len(period["top_cpu"]), 10)
            self.assertEqual(len(period["top_ram"]), 10)
            self.assertEqual(period["top_cpu"][0]["cpu"], 30)
            self.assertEqual(period["top_ram"][0]["ram_mb"], 500)
            self.assertEqual(sum(b["seconds"] for b in period["battery"]), 10)

    def test_one_episode_not_double_counted(self):
        midnight = datetime(2026, 4, 10).timestamp()
        for now in [midnight+60, midnight+65]:
            entry = dict(process(), start=midnight-60, end=now, peak=26)
            self.h.save(now, sample(), [process()], [entry], 5, {}, 14)
        data = self.h.report(self.now, defaults())
        self.assertEqual([r["seconds"] for r in data["today"]["heavy"]], [65])
        self.assertEqual([r["seconds"] for r in data["week"]["heavy"]], [65, 60])

    def test_auto_retention_cascades(self):
        old = self.now - 86401
        entry = dict(process(), start=old-120, end=old, peak=30)
        self.h.save(old, sample(), [process()], [entry], 5, {"hot": "x"}, 1)
        self.h.save(self.now, sample(), [], [], 0, {}, 1)
        for table in ("leaders", "episodes", "alerts"):
            self.assertEqual(self.h.db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(self.h.db.execute("SELECT count(*) FROM samples").fetchone()[0], 1)

    def test_config_is_fail_closed(self):
        config = defaults()
        self.assertFalse(config["allow_process_changes"])
        self.assertEqual(config["mode"], "advice")
        path = self.path / "config.json"
        save_config(path, config)
        self.assertEqual(read_config(path), config)
        for field, value in [("whitelist", ["*"]), ("mode", "AUTO"), ("auto_power_plan", 1),
                             ("allow_process_changes", "true"), ("interval_seconds", 0),
                             ("hot_cpu_c", float("nan")), ("notification_cooldown_seconds", 599),
                             ("retention_days", True), ("retention_days", -1)]:
            with self.assertRaises(ValueError, msg=field):
                validate(dict(config, **{field: value}))
