"""Проверка перехода с 1.0, двух языков и значка без обращения к железу."""

import ctypes
import json
from pathlib import Path
from queue import Queue
import re
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from coolmind.analysis import Analyzer
from coolmind.app import Monitor, status
from coolmind.config import defaults, initial_language, read_config, save_config, validate
from coolmind.i18n import get_language, set_language
from coolmind.icons import ICON_PATH
from coolmind.storage import History


class LanguageTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.path = self.folder / "config.json"

    def test_legacy_config_is_not_rewritten(self):
        self.assertEqual(initial_language(self.path), "en")
        config = defaults()
        del config["language"]
        raw = json.dumps(config)
        self.path.write_text(raw, encoding="utf-8")
        self.assertEqual(initial_language(self.path), "ru")
        self.assertEqual(read_config(self.path)["language"], "ru")
        self.assertEqual(self.path.read_text(encoding="utf-8"), raw)
        with self.assertRaises(ValueError):
            validate(dict(config, language="fr"))

    def test_tray_switch_keeps_tracking_and_safety_settings(self):
        set_language("en")
        m = Monitor(self.folder, Mock(), Queue())
        m.analyzer = Analyzer()
        m.analyzer.previous = 100
        m.collector = Mock()
        m._optimizer = Mock()
        m.paused = True
        save_config(m.path, m.cfg)
        for lang in ("ru", "en"):
            m.handle(lang)
            self.assertEqual(get_language(), lang)
            self.assertEqual(read_config(m.path), dict(defaults(), language=lang))
            self.assertTrue(m.paused)
            self.assertEqual(m.analyzer.previous, 100)
            m.collector.reset.assert_not_called()
            m._optimizer.undo.assert_not_called()

    def test_tooltips_alerts_and_menu(self):
        labels = (
            ("en", "Paused", "Taking the first sample", "Near 90 °C threshold", "High load", "Advice", "Auto"),
            ("ru", "Пауза", "Первый замер", "Близко к порогу 90 °C", "Высокая нагрузка", "Советы", "Авто"),
        )
        for lang, pause, first_sample, near_limit, high_load, advice, auto_mode in labels:
            set_language(lang)
            config = dict(defaults(), hot_cpu_c=90, high_load_pct=70)
            self.assertEqual(status({}, config, True), f"IM-CoolMind | {pause} | {advice}")
            self.assertEqual(status({}, config), f"IM-CoolMind | {first_sample} | {advice}")
            tip = status({"cpu": 15, "gpu_load": 71, "cpu_temp": 80}, dict(config, mode="auto"))
            self.assertEqual(tip, f"IM-CoolMind | CPU 15% | GPU 71% | CPU 80 °C | "
                                  f"{near_limit} | {high_load} | {auto_mode}")
            a = Analyzer()
            alert = a.step(1, {"plugged":False, "battery_percent":10, "cpu":95}, [], defaults())[3]
            self.assertEqual(bool(re.search("[а-яА-Я]", alert["battery"])), lang == "ru")
            if sys.platform == "win32":
                from coolmind.tray import menu_items
                for paused in (True, False):
                    for auto in (True, False):
                        items = dict(menu_items(paused, auto))
                        self.assertEqual(items["exit"], "Exit" if lang == "en" else "Выход")
                        self.assertEqual(items.get("en" if lang == "ru" else "ru"),
                                         "English" if lang == "ru" else "Русский")

    def test_same_measurements_in_both_languages(self):
        set_language("ru")
        db = History(self.folder / "history.sqlite3")
        self.addCleanup(db.close)
        now = time.time()
        metric = dict(cpu=65, ram=50, power_mode="Сбалансированный",
                      power_plan="Сбалансированная", plugged=True)
        row = dict(pid=55, created=10, name="my.exe", cpu=60, ram_mb=200, code="other")
        db.save(now, metric, [row], [], 0, {}, 14)
        en = db.report(now, dict(defaults(), language="en"))
        ru = db.report(now, dict(defaults(), language="ru"))
        self.assertEqual(en["latest"]["power_mode"], "Balanced")
        self.assertEqual(en["latest"]["power_plan"], metric["power_plan"])
        self.assertEqual(ru["latest"]["power_mode"], metric["power_mode"])
        self.assertEqual(en["today"]["points"], ru["today"]["points"])
        self.assertNotEqual(en["week"]["top_cpu"][0]["advice"], ru["week"]["top_cpu"][0]["advice"])
        self.assertEqual(get_language(), "ru")
        self.assertEqual(db.latest()["power_mode"], metric["power_mode"])


class IconTests(unittest.TestCase):
    def test_ico_sizes_and_logo_pixels(self):
        sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
        data = ICON_PATH.read_bytes()
        self.assertEqual(struct.unpack_from("<HHH", data), (0, 1, len(sizes)))
        for i, size in enumerate(sizes):
            with self.subTest(size=size):
                entry = struct.unpack_from("<BBBBHHII", data, 6 + i * 16)
                width, height, _, _, planes, depth, length, pos = entry
                self.assertEqual((width or 256, height or 256, planes, depth), (size, size, 1, 32))
                self.assertEqual(struct.unpack_from("<IiiHHI", data, pos), (40, size, size * 2, 1, 32, 0))
                mask_stride = ((size + 31) // 32) * 4
                pixels_end = pos + 40 + size * size * 4
                mask = data[pixels_end:pos + length]
                self.assertEqual(len(mask), mask_stride * size)
                pixels = data[pos + 40:pixels_end]
                corners = ((0, 0), (0, size - 1), (size - 1, 0), (size - 1, size - 1))
                for row, column in corners:
                    self.assertEqual(pixels[4 * (row * size + column) + 3], 0)
                    self.assertTrue(mask[row * mask_stride + column // 8] & (128 >> (column % 8)))
                self.assertIn(255, pixels[3::4])

    @unittest.skipUnless(sys.platform == "win32", "Win32 tray API")
    def test_tray_icon_source_depends_on_packaging(self):
        from coolmind import tray

        with (patch.object(tray.user, "GetSystemMetrics", return_value=24),
              patch.object(tray, "load_image", return_value=42) as load_image):
            with patch.object(sys, "frozen", False, create=True):
                self.assertEqual(tray._load_tray_icon(), 42)
                load_image.assert_called_once_with(None, str(ICON_PATH), 1, 24, 24, 0x0010)
            load_image.reset_mock()
            with patch.object(sys, "frozen", True, create=True):
                self.assertEqual(tray._load_tray_icon(), 42)
                load_image.assert_called_once()
                instance, name, *args = load_image.call_args.args
                self.assertEqual(instance, tray.instance)
                self.assertEqual(ctypes.cast(name, ctypes.c_void_p).value, 1)
                self.assertEqual(args, [1, 24, 24, 0])
