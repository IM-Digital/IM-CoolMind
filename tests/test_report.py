"""Проверки автономного отчёта на синтетических замерах."""

import base64
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from coolmind import report


class ReportParser(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.elements = []
        self.inline = {}
        self.active = None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.elements.append((tag, attributes))
        if tag in {"script", "style"}:
            self.active = attributes.get("id", tag)
            self.inline[self.active] = ""

    def handle_data(self, data):
        if self.active:
            self.inline[self.active] += data

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.active = None


class ReportTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        resources = root / "resources"
        vendor_folder = resources / "vendor"
        vendor_folder.mkdir(parents=True)
        self.vendor = vendor_folder / "chart.umd.js"
        self.vendor.write_text(
            "/* Тестовый пакет */\nwindow.Chart = function() {};\n"
            "//# sourceMappingURL=chart.umd.js.map\n",
            encoding="utf-8",
        )
        for asset in ("dashboard.html", "icon.svg"):
            (resources / asset).write_bytes((Path(report.__file__).parent / asset).read_bytes())
        resources_patch = patch.object(report, "_RESOURCES", resources)
        resources_patch.start()
        self.addCleanup(resources_patch.stop)
        self.destination = root / "output" / "report.html"

    def parse(self):
        return ReportParser(self.destination.read_text(encoding="utf-8"))

    def test_snowflake_icon_and_original_gradients_in_both_languages(self):
        for language in ("ru", "en"):
            report.write_report(self.destination, {"language": language})
            parsed = self.parse()
            colors = {attrs.get("stop-color") for tag, attrs in parsed.elements if tag == "stop"}
            self.assertEqual(colors, {"#163353", "#09122A", "#206278", "#174A59",
                                      "#99F3EF", "#33CEF0", "#2AB7FE"})
            # В отчёт входят только окантовка, фон и снежинка.
            artwork = (Path(report.__file__).parent / "icon.svg").read_text(encoding="utf-8")
            expected = [attrs["d"] for tag, attrs in ReportParser(artwork).elements if tag == "path"]
            self.assertEqual(len(expected), 3)
            self.assertNotIn('display="none"', artwork)
            self.assertEqual(expected[-1].count("M"), 11)
            self.assertEqual([attrs["d"] for tag, attrs in parsed.elements if tag == "path"], expected)
            self.assertIn(("svg", {"xmlns": "http://www.w3.org/2000/svg",
                                   "viewbox": "0 0 1024 1024"}), parsed.elements)

    def test_empty_report_is_self_contained(self):
        data = {"latest": {}, "today": {}, "week": {}, "paused": True, "mode": "advice"}
        report.write_report(self.destination, data)
        parsed = self.parse()
        self.assertEqual(json.loads(parsed.inline["report-data"]), data)
        self.assertNotIn("sourceMappingURL", parsed.inline["script"])
        self.assertIn("window.Chart", parsed.inline["script"])
        self.assertIn("renderPeriod", parsed.inline["dashboard"])
        self.assertIn("Нет данных", self.destination.read_text(encoding="utf-8"))
        self.assertIn(("html", {"lang": "ru"}), parsed.elements)
        self.assertEqual([tag for tag, _ in parsed.elements].count("script"), 3)
        links = [(tag, attributes) for tag, attributes in parsed.elements
                 if {"src", "href", "action"}.intersection(attributes)]
        self.assertEqual(links, [("a", {"class": "skip", "href": "#report"})])

        policy, = [attrs["content"] for tag, attrs in parsed.elements
                   if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"]
        self.assertIn("default-src 'none'", policy)
        self.assertIn("base-uri 'none'", policy)
        self.assertIn("form-action 'none'", policy)
        self.assertNotIn("unsafe-", policy)
        self.assert_csp_hashes(parsed, policy)

    def assert_csp_hashes(self, parsed, policy):
        for key in ("script", "dashboard", "style"):
            digest = hashlib.sha256(parsed.inline[key].encode("utf-8")).digest()
            self.assertIn("'sha256-" + base64.b64encode(digest).decode("ascii") + "'", policy)

    def test_english_report_localizes_markup_and_script(self):
        data = {"language": "en", "generated": "27.12.2026 15:15:00", "paused": True}
        report.write_report(self.destination, data)
        source = self.destination.read_text(encoding="utf-8")
        markup = source.split('<script id="report-data"', 1)[0]
        parsed = self.parse()
        self.assertEqual(json.loads(parsed.inline["report-data"]), data)
        self.assertIn(("html", {"lang": "en-US"}), parsed.elements)
        self.assertIn("<title>IM-CoolMind | System Load and Cooling</title>", markup)
        self.assertIn('aria-label="CPU and GPU temperature chart"', markup)
        self.assertIn("No readings for this period", markup)
        self.assertIn("<svg ", markup)
        self.assertNotRegex(markup, r"[А-Яа-яЁё]|@@")

        script = parsed.inline["dashboard"]
        encoded_text = re.search(r"const text = (.+);", script)[1]
        self.assertNotRegex(encoded_text, r"[А-Яа-яЁё]")
        translations = json.loads(encoded_text)
        self.assertEqual(translations["paused"], "Data collection paused")
        self.assertEqual(translations["memoryUnit"], "MiB")
        self.assertEqual(translations["noSnapshot"], "No readings have been saved yet")
        policy, = [attrs["content"] for tag, attrs in parsed.elements
                   if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"]
        self.assert_csp_hashes(parsed, policy)

        report.write_report(self.destination, {**data, "language": "ru"})
        source = self.destination.read_text(encoding="utf-8")
        self.assertIn('<html lang="ru">', source)
        self.assertIn("<title>IM-CoolMind | Нагрузка и охлаждение</title>", source)
        self.assertIn('aria-label="График температуры CPU и GPU"', source)
        self.assertIn("Нет замеров за этот период", source)
        self.assertIn("Сбор на паузе", self.parse().inline["dashboard"])

    def test_process_names_and_text_are_data(self):
        name = 'chrome.exe "</ScRiPt><img src=x onerror=alert(1)>&@@VENDOR@@'
        process = {"name": name, "pid": 17, "cpu": 0, "ram_mb": 128.5,
                   "category": "Браузер / вкладка или фрейм", "advice": "Проверьте вкладки."}
        data = {
            "generated": "27.12.2026 15:15",
            "mode": "auto",
            "paused": False,
            "latest": {"cpu": 0, "cpu_temp": None, "plugged": False, "fans": {name: 0}},
            "today": {
                "points": [{"label": "15:15", "cpu": 0, "cpu_temp": None, "gpu_temp": 45, "ram": 22}],
                "battery": [{"label": "15:00", "seconds": 0}],
                "top_cpu": [process],
                "top_ram": [process],
                "heavy": [],
            },
            "week": {"heavy": [{**process, "day": "27.12", "seconds": 160, "cpu": 27.5}]},
            "heavy_cpu_pct": 25,
            "heavy_seconds": 120,
        }
        report.write_report(self.destination, data)
        parsed = self.parse()
        self.assertEqual(json.loads(parsed.inline["report-data"]), data)
        self.assertNotIn("<", parsed.inline["report-data"])
        self.assertNotIn(">", parsed.inline["report-data"])
        self.assertNotIn("&", parsed.inline["report-data"])
        self.assertNotIn("img", [tag for tag, _ in parsed.elements])

    def test_failed_replace_preserves_existing_report(self):
        report.write_report(self.destination, {"generated": "Первый отчёт"})
        previous_content = self.destination.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("Тестовый сбой")):
            with self.assertRaises(PermissionError):
                report.write_report(self.destination, {"generated": "Второй отчёт"})
        self.assertEqual(self.destination.read_bytes(), previous_content)
        self.assertEqual(list(self.destination.parent.iterdir()), [self.destination])
        report.write_report(self.destination, {"generated": "Третий отчёт"})
        self.assertEqual(json.loads(self.parse().inline["report-data"]), {"generated": "Третий отчёт"})

    def test_unsafe_vendor_is_rejected_before_write(self):
        self.vendor.write_text('const x = "</ScRiPt>";', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Chart.js"):
            report.write_report(self.destination, {})
        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
