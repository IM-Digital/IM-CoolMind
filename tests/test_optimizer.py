from contextlib import contextmanager
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coolmind.i18n import get_language, set_language
from coolmind.optimizer import (
    Optimizer, _BELOW_NORMAL, _FILETIME_EPOCH, _Identity, _NORMAL,
    _POWER_SAVER, _PowerThrottling, _WinProcess,
)


BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
HIGH_PERFORMANCE = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
CREATED = 1_750_000_000.125


class FakeProcess:
    def __init__(self, pid: int, name: str = "worker.exe", created: float = CREATED):
        self.identity = _Identity(pid, name, _FILETIME_EPOCH + int(created * 10_000_000))
        self.priority = _NORMAL
        self.eco = 0
        self.in_background = True
        self.restore_is_safe = True
        self.calls = []
        self.on_replace = lambda: None
        self.eco_read_error = False

    def safe_to_change(self) -> bool:
        return self.in_background and self.restore_is_safe

    def safe_to_restore(self) -> bool:
        return self.restore_is_safe

    def read(self, kind: str) -> int:
        if kind == "eco" and self.eco_read_error:
            raise OSError("EcoQoS недоступен")
        return getattr(self, kind)

    def replace(self, kind: str, expected: int, value: int) -> bool:
        self.on_replace()
        if self.read(kind) != expected:
            return False
        setattr(self, kind, value)
        self.calls.append((kind, expected, value))
        return True


class FakeWindows:
    def __init__(self, process: FakeProcess):
        self.eco_supported = True
        self.plan = BALANCED
        self.saver_available = True
        self.processes = {process.identity.pid: process}
        self.services = set()
        self.plan_calls = []

    @contextmanager
    def process(self, pid: int):
        yield self.processes.get(pid)

    def service_pids(self) -> set[int]:
        return self.services

    def active_plan(self) -> str:
        return self.plan

    def has_power_saver(self) -> bool:
        return self.saver_available

    def replace_plan(self, expected: str, value: str) -> bool:
        if self.plan != expected:
            return False
        self.plan = value
        self.plan_calls.append((expected, value))
        return True


class OptimizerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "optimizer.json"
        self.process = FakeProcess(1234)
        self.windows = FakeWindows(self.process)
        self.log = logging.getLogger("test.optimizer")
        handler = logging.NullHandler()
        self.log.addHandler(handler)
        self.addCleanup(self.log.removeHandler, handler)
        self.log.propagate = False
        self.optimizer = Optimizer(self.path, self.log)
        self.optimizer._system = self.windows
        self.config = {
            "mode": "auto", "allow_process_changes": True,
            "auto_power_plan": False, "hot_cpu_c": 90, "whitelist": [],
        }
        self.sample = {"pid": 1234, "name": "Worker.EXE", "created": CREATED, "cpu": 80.0}

    def tick(self, *, heavy=None, plugged=True, temperature=None, **changes):
        self.optimizer.tick(
            self.config | changes,
            [self.sample] if heavy is None else heavy,
            {"plugged": plugged, "cpu_temp": temperature},
        )

    def restart(self):
        self.optimizer = Optimizer(self.path, self.log)
        self.optimizer._system = self.windows

    def read_changes(self):
        return json.loads(self.path.read_text(encoding="utf-8"))["changes"]

    def test_advice_and_auto_without_opt_in_make_no_changes(self):
        with patch.object(self.optimizer, "_windows", side_effect=AssertionError("системный вызов")):
            self.tick(mode="advice", plugged=False, auto_power_plan=True)
            self.optimizer.tick({"mode": "auto"}, [self.sample], {"plugged": False})
            self.assertTrue(self.optimizer.undo())
        self.assertFalse(self.path.exists())

    def test_log_follows_language_without_changing_recovery_journal(self):
        self.addCleanup(set_language, get_language())
        set_language("en")
        with self.assertLogs(self.log, level="INFO") as applied:
            self.tick()
        self.assertEqual(applied.records[0].getMessage(), "Applied (priority, worker.exe, PID 1234): 32 -> 16384")
        self.assertEqual(self.read_changes()[0]["kind"], "priority")
        set_language("ru")
        with self.assertLogs(self.log, level="INFO") as restored:
            self.assertTrue(self.optimizer.undo())
        self.assertEqual(restored.records[-1].getMessage(), "Восстановлено (приоритет, worker.exe, PID 1234): 32")
        self.assertFalse(self.path.exists())

    def test_journal_precedes_each_write_and_load_recovery(self):
        def check_pending_change():
            changes = self.read_changes()
            self.assertEqual(changes[-1]["identity"]["filetime"], self.process.identity.filetime)
            self.assertIn(changes[-1]["kind"], ("priority", "eco"))

        self.process.on_replace = check_pending_change
        self.tick()
        self.assertEqual(self.process.calls, [("priority", _NORMAL, _BELOW_NORMAL), ("eco", 0, 2)])
        self.tick()
        self.assertEqual(len(self.process.calls), 2)
        self.tick(heavy=[])
        self.assertEqual(self.process.calls[-2:], [("eco", 2, 0), ("priority", _BELOW_NORMAL, _NORMAL)])
        self.assertFalse(self.path.exists())

    def test_advice_and_foreground_transition_each_restore(self):
        self.tick()
        self.tick(mode="advice")
        self.assertEqual((self.process.priority, self.process.eco), (_NORMAL, 0))
        self.tick()
        self.process.in_background = False
        self.tick()
        self.assertEqual((self.process.priority, self.process.eco), (_NORMAL, 0))
        self.assertFalse(self.path.exists())

    def test_restart_restores_original_eco_explicitly_disabled(self):
        self.process.eco = 1
        self.tick()
        self.restart()
        self.assertTrue(self.optimizer.undo())
        self.assertEqual((self.process.priority, self.process.eco), (_NORMAL, 1))
        self.assertFalse(self.path.exists())

    def test_manual_priority_is_preserved_and_not_reapplied(self):
        self.tick()
        self.process.priority = _NORMAL
        self.tick()
        self.tick()
        self.assertEqual((self.process.priority, self.process.eco), (_NORMAL, 0))
        self.assertEqual(self.process.calls, [("priority", _NORMAL, _BELOW_NORMAL), ("eco", 0, 2), ("eco", 2, 0)])

    def test_manual_eco_survives_undo(self):
        self.tick()
        self.process.eco = 1
        self.assertTrue(self.optimizer.undo())
        self.assertEqual((self.process.priority, self.process.eco), (_NORMAL, 1))

    def test_pid_reuse_neither_gets_restored_nor_adjusted_from_stale_sample(self):
        self.tick()
        replacement = FakeProcess(1234, created=CREATED + 1)
        replacement.priority = _BELOW_NORMAL
        replacement.eco = 2
        self.windows.processes[1234] = replacement
        self.tick()
        self.assertEqual(replacement.calls, [])
        self.assertFalse(self.path.exists())

    def test_service_stale_identity_foreground_and_filters_are_excluded(self):
        scenarios = (
            ({"whitelist": ["WORKER.EXE"]}, {}, True, set()),
            ({"process_allowlist": ["other.exe"]}, {}, True, set()),
            ({"process_allowlist": [""]}, {}, True, set()),
            ({}, {"created": CREATED - 1}, True, set()),
            ({}, {"name": "other.exe"}, True, set()),
            ({}, {"name": "csrss.exe"}, True, set()),
            ({}, {}, False, set()),
            ({}, {}, True, {1234}),
        )
        for config, sample, background, services in scenarios:
            with self.subTest(config=config, sample=sample, background=background, services=services):
                self.process.in_background = background
                self.windows.services = services
                self.tick(heavy=[self.sample | sample], **config)
                self.assertEqual(self.process.calls, [])
                self.assertFalse(self.path.exists())

    def test_no_eco_on_windows_10_or_when_query_fails(self):
        self.windows.eco_supported = False
        self.tick()
        self.assertEqual(self.process.calls, [("priority", _NORMAL, _BELOW_NORMAL)])
        self.assertTrue(self.optimizer.undo())
        self.windows.eco_supported = True
        self.process.eco_read_error = True
        self.tick()
        self.assertEqual(len(self.process.calls), 3)
        self.assertTrue(self.optimizer.undo())

    def test_failed_undo_keeps_journal_for_retry(self):
        self.tick()
        self.process.restore_is_safe = False
        self.assertFalse(self.optimizer.undo())
        self.assertEqual(len(self.read_changes()), 2)
        self.process.restore_is_safe = True
        self.assertTrue(self.optimizer.undo())

    def test_recovery_after_write_then_error(self):
        original_replace = self.process.replace

        def fail_after_write(kind, expected, value):
            original_replace(kind, expected, value)
            raise OSError("Сбой после записи")

        with patch.object(self.process, "replace", side_effect=fail_after_write):
            self.tick()
        self.assertEqual(self.process.priority, _BELOW_NORMAL)
        self.assertEqual(len(self.read_changes()), 1)
        self.restart()
        self.assertTrue(self.optimizer.undo())
        self.assertEqual(self.process.priority, _NORMAL)

    def test_failed_journal_write_leaves_process_unchanged(self):
        with patch("coolmind.optimizer.os.replace", side_effect=PermissionError("нет доступа")):
            self.tick()
        self.assertEqual(self.process.calls, [])
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_invalid_journal_blocks_changes_and_is_preserved(self):
        invalid = b'{"version":1,"version":1,"changes":[]}'
        self.path.write_bytes(invalid)
        self.tick(plugged=False, auto_power_plan=True)
        self.assertFalse(self.optimizer.undo())
        self.assertEqual(self.process.calls, [])
        self.assertEqual(self.windows.plan_calls, [])
        self.assertEqual(self.path.read_bytes(), invalid)

    def test_battery_and_thermal_power_saver_restore(self):
        self.tick(heavy=[], auto_power_plan=True, plugged=False)
        self.assertEqual(self.windows.plan, _POWER_SAVER)
        self.tick(heavy=[], auto_power_plan=True, temperature=92)
        self.tick(heavy=[], auto_power_plan=True, temperature=88)
        self.assertEqual(self.windows.plan, _POWER_SAVER)
        self.tick(heavy=[], auto_power_plan=True, temperature=84)
        self.assertEqual(self.windows.plan, BALANCED)
        self.assertEqual(self.windows.plan_calls, [(BALANCED, _POWER_SAVER), (_POWER_SAVER, BALANCED)])

    def test_missing_power_saver_and_manual_plan_override_make_no_writes(self):
        self.windows.saver_available = False
        self.tick(heavy=[], auto_power_plan=True, plugged=False)
        self.assertEqual(self.windows.plan_calls, [])
        self.windows.saver_available = True
        self.tick(heavy=[], auto_power_plan=True, plugged=False)
        self.windows.plan = HIGH_PERFORMANCE
        self.tick(heavy=[], auto_power_plan=True, plugged=False)
        self.assertTrue(self.optimizer.undo())
        self.assertEqual(self.windows.plan, HIGH_PERFORMANCE)
        self.assertEqual(self.windows.plan_calls, [(BALANCED, _POWER_SAVER)])

    def test_native_eco_throttling_masks_preserve_other_policy(self):
        state = _PowerThrottling(version=1, control=0b10, state=0b10)

        def get_information(_handle, _info, output, _size):
            output._obj.control, output._obj.state = state.control, state.state
            return True

        def set_information(_handle, _info, value, _size):
            state.control, state.state = value._obj.control, value._obj.state
            return True

        process = _WinProcess.__new__(_WinProcess)
        process.handle = object()
        process.system = SimpleNamespace(get_info=get_information, set_info=set_information, wait=lambda *_: 258)
        self.assertTrue(process.replace("eco", 0, 2))
        self.assertEqual((state.control, state.state), (0b11, 0b11))
        state.state = 0b01
        self.assertTrue(process.replace("eco", 2, 0))
        self.assertEqual((state.control, state.state), (0b10, 0b00))


if __name__ == "__main__":
    unittest.main()
