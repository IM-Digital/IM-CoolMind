"""Проверки диапазонов отчёта и длительного хранения."""

from datetime import date, datetime, timedelta
import unittest

from coolmind.config import defaults, validate
from coolmind.storage import History, midnight, months_before


class PeriodTests(unittest.TestCase):
    def setUp(self):
        self.history = History(":memory:")
        self.addCleanup(self.history.close)
        self.now = datetime(2026, 12, 27, 12).timestamp()
        self.cfg = dict(defaults(), retention_days=0)

    def sample(self, days_ago, value, battery=0):
        day = datetime.fromtimestamp(self.now).date() - timedelta(days=days_ago)
        self.history.db.execute(
            "INSERT INTO samples(ts,cpu,battery_seconds,info) VALUES(?,?,?,?)",
            (midnight(day)+3600, value, battery, "{}"),
        )

    def test_calendar_month_rolls_over_at_month_end(self):
        self.assertEqual(months_before(date(2024, 3, 31), 1), date(2024, 2, 29))
        self.assertEqual(months_before(date(2024, 2, 29), 12), date(2023, 2, 28))

    def test_ranges_have_distinct_data_and_real_coverage(self):
        for days_ago, cpu in ((500, 90), (300, 80), (100, 70), (20, 60), (3, 50), (0, 40)):
            self.sample(days_ago, cpu, 5)
        report = self.history.report(self.now, self.cfg)
        for i, key in enumerate(("today", "week", "month", "halfyear", "year", "all"), 1):
            view = report[key]
            self.assertEqual(sum(p["cpu"] is not None for p in view["points"]), i)
            self.assertAlmostEqual(sum(r["seconds"] for r in view["battery"]), 5 * i)
            self.assertEqual(view["coverage"][1], "27.12.2026")
        self.assertLessEqual(len(report["all"]["points"]), 366)

    def test_no_limits_keeps_existing_history_and_finite_limit_prunes(self):
        self.sample(500, 40)
        self.assertEqual(validate(self.cfg)["retention_days"], 0)
        self.history.db.commit()
        self.history.prune(self.now, 0)
        self.assertEqual(self.history.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 1)
        self.history.prune(self.now, 365)
        self.assertEqual(self.history.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 0)
        self.assertIsNone(self.history.report(self.now, self.cfg)["all"]["coverage"])

    def test_long_battery_splits_at_bucket_edge(self):
        start = midnight(date(2026, 12, 1))
        self.history.db.execute(
            "INSERT INTO samples(ts,battery_seconds,info) VALUES(?,?,?)",
            (start + 86402, 10, "{}"),
        )
        values = self.history.long_battery(start, start + 90000, 86400)
        self.assertEqual([value["seconds"] for value in values], [8, 2])
