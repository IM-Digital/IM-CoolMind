"""Рабочий цикл и команды трея с подменёнными устройствами и оболочкой."""

from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from coolmind.analysis import Analyzer
from coolmind.app import Monitor, status
from coolmind.config import defaults, read_config, save_config
from coolmind.i18n import get_language, set_language
from coolmind.storage import History


class AppTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        m = self.m = Monitor(Path(temp.name), Mock(), Queue())
        m.history = History(m.folder / "test.sqlite3")
        self.addCleanup(m.history.close)
        m.analyzer = Analyzer()
        m.collector = Mock()
        m.collector.read.return_value = ({"cpu": 23, "ram": 60}, [])
        m.sensors = Mock()
        m.sensors.read.return_value = {"plugged": True, "fans": {}, "cpu_temp": None}
        m._optimizer = Mock()
        m._optimizer.undo.return_value = True
        save_config(m.path, m.cfg)

    def test_tooltip_at_and_below_thresholds(self):
        self.addCleanup(set_language, get_language())
        set_language("en")
        config = dict(self.m.cfg, hot_cpu_c=90, high_load_pct=70)
        self.assertEqual(status({"cpu": 0}, config),
                         "IM-CoolMind | CPU 0% | CPU temperature unavailable | Advice")
        self.assertEqual(status({"cpu": 69, "gpu_load": 0, "cpu_temp": 79}, config),
                         "IM-CoolMind | CPU 69% | GPU 0% | CPU 79 °C | Advice")
        self.assertEqual(status({"cpu": 69, "gpu_load": 70, "cpu_temp": 80}, config),
                         "IM-CoolMind | CPU 69% | GPU 70% | CPU 80 °C | Near 90 °C threshold | High load | Advice")
        self.m.cfg = config
        self.m.metrics = {"cpu": 90, "gpu_load": 76, "cpu_temp": 90}
        self.m.show()
        self.m.tray.update.assert_called_once_with(
            tip="IM-CoolMind | CPU 90% | GPU 76% | CPU 90 °C | 90 °C threshold reached | Very high load | Advice",
            auto=False, paused=False, message=None,
        )

    def test_wmi_failure_does_not_stop_history(self):
        self.m.sensors.read.side_effect = OSError("WMI")
        with self.assertLogs("coolmind", level="ERROR"):
            self.m.sample()
        self.assertEqual(self.m.history.latest()["cpu"], 23)
        self.assertIsNone(self.m.history.latest()["cpu_temp"])

    def test_toggle_and_undo_persist(self):
        self.m.handle("auto")
        persisted = read_config(self.m.path)
        self.assertEqual(persisted["mode"], "auto")
        self.assertFalse(persisted["allow_process_changes"])
        self.m.handle("undo")
        self.assertEqual(read_config(self.m.path)["mode"], "advice")
        self.m.optimizer.undo.assert_called()

    def test_invalid_config_cannot_enable_actions(self):
        self.m.handle("auto")
        self.m.path.write_text('{"mode":"auto"}', encoding="utf-8")
        with self.assertLogs("coolmind", level="WARNING"):
            self.m.reload()
        self.assertTrue(self.m.invalid)
        self.assertEqual(self.m.cfg["mode"], "advice")
        self.assertFalse(self.m.cfg["allow_process_changes"])
        self.m.handle("auto")
        self.assertEqual(self.m.cfg["mode"], "advice")
        save_config(self.m.path, defaults())
        self.m.reload()
        self.assertFalse(self.m.invalid)

    def test_pause_and_resume(self):
        self.m.handle("pause")
        self.assertTrue(self.m.paused)
        self.m.optimizer.undo.assert_called_once()
        self.m.handle("pause")
        self.assertFalse(self.m.paused)
        self.m.collector.reset.assert_called()

    def test_failed_reload_blocks_auto_until_successful_explicit_retry(self):
        m = self.m
        m.handle("auto")
        save_config(m.path, dict(m.cfg, interval_seconds=10, allow_process_changes=True))
        m.optimizer.undo.return_value = False
        m.reload()
        self.assertTrue(m.auto_blocked)
        self.assertFalse(m.tray.update.call_args.kwargs["auto"])
        self.assertEqual(m.cfg["interval_seconds"], 10)
        m.handle("auto")
        self.assertEqual(m.cfg["mode"], "advice")
        m.optimizer.undo.return_value = True
        m.reload()
        m.sample()
        self.assertEqual(m.optimizer.tick.call_args.args[0]["mode"], "advice")
        m.handle("auto")
        self.assertFalse(m.auto_blocked)
        self.assertEqual(m.cfg["mode"], "auto")

    def test_failed_undo_saves_advice_and_blocks_config_reactivation(self):
        m = self.m
        m.handle("auto")
        m.optimizer.undo.return_value = False
        m.handle("undo")
        self.assertEqual(read_config(m.path)["mode"], "advice")
        save_config(m.path, dict(m.cfg, mode="auto"))
        m.reload()
        self.assertTrue(m.auto_blocked)
        self.assertEqual(m.cfg["mode"], "advice")

    def test_failed_restore_with_invalid_config_stays_blocked_after_repair(self):
        m = self.m
        m.handle("auto")
        m.optimizer.undo.return_value = False
        m.path.write_text("{}", encoding="utf-8")
        with self.assertLogs("coolmind", level="WARNING"):
            m.reload()
        save_config(m.path, dict(defaults(), mode="auto"))
        m.optimizer.undo.return_value = True
        m.reload()
        self.assertFalse(m.invalid)
        self.assertTrue(m.auto_blocked)
        self.assertEqual(m.cfg["mode"], "advice")

    def test_resume_with_undo_exception_disables_auto(self):
        m = self.m
        m.handle("auto")
        m.handle("pause")
        m.optimizer.undo.side_effect = RuntimeError("restore")
        with self.assertLogs("coolmind", level="ERROR"):
            m.handle("pause")
        self.assertFalse(m.paused)
        self.assertTrue(m.auto_blocked)
        self.assertEqual(m.cfg["mode"], "advice")

    def test_failed_restore_after_poll_error_blocks_next_auto_sample(self):
        m = self.m
        m.handle("auto")
        m.optimizer.undo.return_value = False
        m.collector.read.side_effect = [OSError("sample"), ({"cpu": 23, "ram": 60}, [])]
        m.commands = Mock()
        m.commands.get.side_effect = [Empty(), Empty(), "exit"]
        with self.assertLogs("coolmind", level="ERROR"):
            m.loop()
        self.assertTrue(m.auto_blocked)
        self.assertEqual(m.optimizer.tick.call_args.args[0]["mode"], "advice")

    def test_startup_recovery_failure_blocks_auto_and_exit_retries(self):
        m = self.m
        save_config(m.path, dict(m.cfg, mode="auto"))
        m.optimizer.undo.side_effect = [False, True]
        m.commands = Mock()
        m.commands.get.side_effect = [Empty(), "exit"]
        with patch("coolmind.app.Collector", return_value=m.collector), \
                patch("coolmind.app.Sensors", return_value=m.sensors):
            m.run()
        self.assertEqual(m.optimizer.undo.call_count, 2)
        self.assertTrue(m.auto_blocked)
        self.assertEqual(m.optimizer.tick.call_args.args[0]["mode"], "advice")

    def test_complete_report_from_database(self):
        self.m.sample()
        with patch("coolmind.app.os.startfile", create=True) as start:
            self.m.handle("report")
            start.assert_called_once_with(str(self.m.report_path))
        html = self.m.report_path.read_text(encoding="utf-8")
        self.assertIn("Chart.js v4.", html)
        self.assertIn('"cpu":23', html)
        self.assertNotIn("@@DATA@@", html)
        self.assertNotIn("sourceMappingURL=", html)
        self.assertNotIn("<script src=", html)
