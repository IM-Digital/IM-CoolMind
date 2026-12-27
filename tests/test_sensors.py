import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from coolmind import sensors
from coolmind.i18n import get_language, set_language


class SensorTests(unittest.TestCase):
    def test_power_status_keeps_zero_and_distinguishes_missing_battery(self):
        for ac, flags, percent, expected in (
            (0, 4, 0, (0, False, True)),
            (1, 8, 63, (63, True, True)),
            (1, 128, 100, (None, True, False)),
            (255, 255, 255, (None, None, None)),
        ):
            with self.subTest(ac=ac, flags=flags):
                self.assertEqual(sensors._power_values(sensors._PowerStatus(ac, flags, percent)),
                                 expected)

    def test_power_mode_uses_saver_when_effective_mode_is_unavailable(self):
        self.addCleanup(set_language, get_language())
        set_language("ru")
        self.assertEqual(sensors._power_mode_name(None, True), "Энергосбережение")
        self.assertEqual(sensors._power_mode_name(2, False), "Сбалансированный")
        self.assertIsNone(sensors._power_mode_name(None, False))
        set_language("en")
        self.assertEqual(sensors._power_mode_name(None, True), "Energy saver")
        self.assertEqual(sensors._power_mode_name(2, False), "Balanced")
        self.assertIsNone(sensors._power_mode_name(None, False))

    def test_saved_power_mode_can_be_localized_in_either_direction(self):
        self.addCleanup(set_language, get_language())
        set_language("en")
        self.assertEqual(sensors.localize_power_mode("Максимальная энергоэффективность"), "Best power efficiency")
        set_language("ru")
        self.assertEqual(sensors.localize_power_mode("Best power efficiency"), "Максимальная энергоэффективность")
        self.assertEqual(sensors.localize_power_mode("OEM power mode"), "OEM power mode")
        self.assertIsNone(sensors.localize_power_mode(None))

    def _report_wear(self, batteries):
        report = f"""<BatteryReport xmlns="urn:example">
          <Batteries>{batteries}</Batteries>
          <History><Battery><DesignCapacity>500</DesignCapacity>
          <FullChargeCapacity>100</FullChargeCapacity></Battery></History>
        </BatteryReport>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "battery.xml")
            path.write_text(report, encoding="utf-8")
            return sensors._battery_wear(path)

    def test_report_uses_current_weighted_capacity_and_skips_invalid_batteries(self):
        batteries = """
          <Battery><DesignCapacity>80000</DesignCapacity>
          <FullChargeCapacity>72000</FullChargeCapacity></Battery>
          <Battery><DesignCapacity>20000</DesignCapacity>
          <FullChargeCapacity>12000</FullChargeCapacity></Battery>
          <Battery><DesignCapacity>99999</DesignCapacity>
          <FullChargeCapacity>unknown</FullChargeCapacity></Battery>
        """
        self.assertEqual(self._report_wear(batteries), 16.0)

    def test_report_without_current_capacity_is_unknown(self):
        self.assertIsNone(self._report_wear("<Battery/>"))

    def test_report_capacity_above_design_is_zero_wear(self):
        self.assertEqual(self._report_wear(
            "<Battery><DesignCapacity>100</DesignCapacity>"
            "<FullChargeCapacity>110</FullChargeCapacity></Battery>"
        ), 0.0)

    def test_gpu_load_sums_processes_per_engine_and_uses_busiest_engine(self):
        self.assertEqual(sensors._gpu_utilization((
            ("pid_1_luid_0x0_0x1_phys_0_eng_0_engtype_3D", 20.2),
            ("pid_2_luid_0x0_0x1_phys_0_eng_0_engtype_3D", 40.3),
            ("pid_2_luid_0x0_0x1_phys_0_eng_1_engtype_Copy", 40.0),
            ("pid_2_luid_0x0_0x2_phys_0_eng_0_engtype_3D", 50.0),
            ("pid_3_luid_0x0_0x2_phys_0_eng_0_engtype_3D", float("nan")),
        )), 60.5)
        self.assertEqual(sensors._gpu_utilization((("engine", 120),)), 100.0)
        self.assertEqual(sensors._gpu_utilization((("engine", 0),)), 0.0)
        self.assertIsNone(sensors._gpu_utilization(()))

    def test_hardware_prefers_package_and_core_and_keeps_duplicate_fans(self):
        cpu, gpu, fans = sensors._hardware_values((
            ("CPU Core #1", "/intelcpu/0/temperature/0", "Temperature", 80),
            ("CPU Package", "/intelcpu/0/temperature/1", "Temperature", 73),
            ("GPU Hot Spot", "/nvidiagpu/0/temperature/1", "Temperature", 92),
            ("GPU Core", "/nvidiagpu/0/temperature/0", "Temperature", 72),
            ("Board", "/mainboard/0/temperature/0", "Temperature", 50),
            ("Fan", "/lpc/fan/0", "Fan", 0),
            ("Fan", "/lpc/fan/1", "Fan", 1721.4),
            ("Other", "/lpc/fan/2", "Fan", float("inf")),
        ))
        self.assertEqual((cpu, gpu), (73, 72))
        self.assertEqual(fans, {"Fan": 0, "Fan (/lpc/fan/1)": 1721})

    @patch.object(sensors, "_WmiReader")
    def test_hardware_uses_second_provider_if_first_is_unavailable(self, reader):
        reader.return_value.query.side_effect = [
            OSError(), [("GPU Core", "/amdgpu/0/temperature/0", "Temperature", 49.5)]
        ]
        self.assertEqual(sensors._read_hardware(), (None, 49.5, {}, "OpenHardwareMonitor"))
        self.assertEqual([call.args[0] for call in reader.return_value.query.call_args_list],
                         [r"root\LibreHardwareMonitor", r"root\OpenHardwareMonitor"])

    @patch.object(sensors, "_WindowsPower")
    @patch.object(sensors, "_GpuCounter")
    def test_read_keeps_independent_sources_and_does_not_refresh_plan_each_call(self, gpu, power):
        with patch.object(sensors.sys, "platform", "win32"):
            probe = sensors.Sensors()
            probe._hardware = Mock()
            probe._wear = Mock()
            self.addCleanup(probe.close)
            probe._hardware.read.return_value = (61.0, 51.0, {"CPU": 900}, "LibreHardwareMonitor")
            probe._wear.read.return_value = 0.0
            gpu.return_value.read.side_effect = OSError()
            power.return_value.status.return_value = (25, False, True)
            power.return_value.plan.return_value = "Сбалансированная"
            power.return_value.mode.return_value = "Сбалансированный"
            expected = {
                "cpu_temp": 61.0, "gpu_temp": 51.0, "fans": {"CPU": 900}, "gpu_load": None,
                "battery_percent": 25, "plugged": False, "wear_percent": 0.0,
                "power_plan": "Сбалансированная", "power_mode": "Сбалансированный",
                "sensor_source": "LibreHardwareMonitor",
            }
            first_result = probe.read()
            self.assertEqual(first_result, expected)
            first_result["fans"]["CPU"] = 500
            self.assertEqual(probe.read(), expected)
            gpu.return_value.close.assert_called_once()
            power.return_value.plan.assert_called_once()

    @patch.object(sensors, "_WindowsPower")
    @patch.object(sensors, "_GpuCounter")
    def test_optional_failures_keep_all_keys_and_close_is_repeatable(self, gpu, power):
        with patch.object(sensors.sys, "platform", "win32"):
            power.side_effect = OSError()
            gpu.side_effect = OSError()
            probe = sensors.Sensors()
            probe._hardware = Mock()
            probe._hardware.read.return_value = None
            probe._wear = Mock()
            probe._wear.read.return_value = None
            expected = {
                "cpu_temp": None, "gpu_temp": None, "fans": {}, "gpu_load": None,
                "battery_percent": None, "plugged": None, "wear_percent": None,
                "power_plan": None, "power_mode": None, "sensor_source": None,
            }
            self.assertEqual(probe.read(), expected)
            probe.close()
            probe.close()
            self.assertEqual(probe.read(), expected)

    def test_deferred_failure_is_cached_until_retry(self):
        action = Mock(side_effect=OSError())
        probe = sensors._DeferredProbe(action, 7200, 3600, daemon=False)
        with patch.object(sensors.time, "monotonic", return_value=10):
            self.assertIsNone(probe.read(10))
            probe.close()
            self.assertIsNone(probe.read(3600))
            action.assert_called_once()

    def test_stalled_hardware_probe_expires_cached_temperature(self):
        probe = sensors._DeferredProbe(Mock(), 5, 120, daemon=True, max_age=25)
        probe._reading = (64.0, 10)
        probe._worker = Mock()
        probe._worker.is_alive.return_value = True
        self.assertEqual(probe.read(34), 64.0)
        self.assertIsNone(probe.read(36))

    def test_wmi_fresh_read_after_long_interval(self):
        probe = sensors._DeferredProbe(Mock(return_value=62), 5, 120, daemon=True, max_age=25)
        probe._reading = (99.0, 1)
        with patch.object(sensors.time, "monotonic", return_value=61):
            self.assertEqual(probe.read(61), 62)


if __name__ == "__main__":
    unittest.main()
