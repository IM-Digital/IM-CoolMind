"""Связь трея и единственного рабочего потока сбора и анализа данных."""

import logging
import os
from pathlib import Path
import queue
import subprocess
import sys
import time

from .analysis import Analyzer
from .collector import Collector
from .config import defaults, read_config, save_config
from .i18n import set_language, tr
from .sensors import Sensors
from .storage import History

LOG = logging.getLogger("coolmind")


def status(metrics, config, paused=False):
    mode = tr("Авто", "Auto") if config["mode"] == "auto" else tr("Советы", "Advice")
    if paused:
        return f"IM-CoolMind | {tr('Пауза', 'Paused')} | {mode}"
    cpu, gpu, temp = metrics.get("cpu"), metrics.get("gpu_load"), metrics.get("cpu_temp")
    if cpu is None and gpu is None and temp is None:
        return f"IM-CoolMind | {tr('Первый замер', 'Taking the first sample')} | {mode}"

    parts = ["IM-CoolMind", f"CPU {cpu:.0f}%" if cpu is not None else tr("Замер CPU", "Sampling CPU")]
    if gpu is not None:
        parts.append(f"GPU {gpu:.0f}%")
    parts.append(f"CPU {temp:.0f} °C" if temp is not None
                 else tr("Температура CPU недоступна", "CPU temperature unavailable"))

    limit = config["hot_cpu_c"]
    if temp is not None and temp >= limit:
        parts.append(tr(f"Порог {limit:g} °C достигнут", f"{limit:g} °C threshold reached"))
    elif temp is not None and temp >= limit - 10:
        parts.append(tr(f"Близко к порогу {limit:g} °C", f"Near {limit:g} °C threshold"))

    load = max(cpu or 0, gpu or 0)
    if load >= 90:
        parts.append(tr("Очень высокая нагрузка", "Very high load"))
    elif load >= config["high_load_pct"]:
        parts.append(tr("Высокая нагрузка", "High load"))
    return " | ".join([*parts, mode])


class Monitor:
    def __init__(self, folder, tray, commands):
        self.folder = folder
        self.tray = tray
        self.commands = commands
        self.path = folder / "config.json"
        self.report_path = folder / "report.html"
        self._optimizer = None
        self.journal = folder / "undo.json"
        self.cfg = defaults()
        self.invalid = False
        self.paused = False
        self.metrics = {}
        self.sensors = self.history = None
        self.auto_blocked = False
        self.settings_process = None

    @property
    def optimizer(self):
        if self._optimizer is None:
            from .optimizer import Optimizer
            self._optimizer = Optimizer(self.journal, LOG)
        return self._optimizer

    def restore(self):
        try:
            if self._optimizer is None and not self.journal.exists():
                return True
            if self.optimizer.undo():
                return True
        except Exception:
            LOG.exception(tr("Ошибка отката", "Unexpected error during undo"))
        # Повторное чтение config.json не должно возобновлять Авто после сбоя.
        self.auto_blocked = True
        self.cfg = dict(self.cfg, mode="advice")
        return False

    def show(self, message=None):
        tip = status(self.metrics, self.cfg, self.paused)
        if self.invalid:
            tip = tr("IM-CoolMind | Ошибка config.json | Авто отключено",
                     "IM-CoolMind | Invalid config.json | Auto disabled")
        self.tray.update(tip=tip, auto=self.cfg["mode"] == "auto",
                         paused=self.paused, message=message)

    def reset(self):
        self.collector.reset()
        self.analyzer.reset()

    def reload(self):
        try:
            config = read_config(self.path)
        except (OSError, ValueError, RecursionError) as exc:
            if not self.invalid:
                LOG.warning(tr("Ошибка настройки %s", "Invalid setting %s"), exc)
                self.invalid = True
                self.cfg = dict(self.cfg, mode="advice", allow_process_changes=False,
                                auto_power_plan=False, retention_days=0)
                self.reset()
                self.restore()
                self.show(tr("Проверьте config.json. До исправления действует режим советов.",
                             "Check config.json. Advice mode will stay on until you fix it."))
            return
        if self.auto_blocked:
            config["mode"] = "advice"
        if not self.invalid and config == dict(self.cfg, language=config["language"]):
            # Переключение языка не прерывает измерения и не вызывает откат.
            if self.cfg["language"] != config["language"]:
                self.cfg = config
                set_language(config["language"])
                self.show()
            return
        if config != self.cfg or self.invalid:
            self.invalid = False
            self.cfg = config
            set_language(config["language"])
            self.reset()
            self.history.last_cleanup = None
            ok = self.restore()
            LOG.info(tr("Настройки прочитаны. Режим %s", "Settings loaded. Mode %s"), self.cfg["mode"])
            self.show(None if ok else tr("Откат не завершён. Авто отключено. Проверьте журнал.",
                                         "Undo is incomplete. Auto is disabled. Check the log."))

    def set_mode(self, mode):
        # При сбое записи отмена всё равно действует до завершения сеанса.
        ok = True
        if mode == "advice":
            self.auto_blocked = True
            self.cfg = dict(self.cfg, mode="advice")
            self.reset()
            ok = self.restore()
            self.show(tr("Оптимизации отменены. Включены советы.", "Changes undone. Advice mode is on.")
                      if ok else tr("Откат завершён частично. Подробности в журнале.",
                                    "Some changes could not be undone. Check the log."))
        if self.invalid:
            self.show(tr("Сначала исправьте config.json. Авто отключено.",
                         "Fix config.json first. Auto remains disabled."))
            return
        if mode == "auto" and not self.restore():
            self.show(tr("Сначала завершите откат. Подробности в журнале.",
                         "Finish undoing the previous changes first. Check the log."))
            return
        config = dict(read_config(self.path), mode=mode)
        save_config(self.path, config)
        self.auto_blocked = not ok
        self.cfg = config
        self.reset()
        LOG.info(tr("Выбран режим %s", "Tray mode set to %s"), mode)
        if mode == "auto":
            changes = (tr("Разрешено менять приоритет и EcoQoS.", "Priority and EcoQoS adjustments are allowed.")
                       if config["allow_process_changes"] else
                       tr("Изменения процессов запрещены.", "Process changes are disabled."))
            plan = (tr("Смену схемы питания разрешили.", "Power plan switching is enabled.")
                    if config["auto_power_plan"] else
                    tr("Смена схемы питания отключена.", "Power plan switching is disabled."))
            self.show(tr("Включён режим Авто. ", "Auto mode is on. ") + changes + " " + plan)

    def sample(self):
        metrics, rows = self.collector.read(self.cfg["interval_seconds"])
        if self.sensors is not None:
            try:
                metrics.update(self.sensors.read())
            except Exception:
                LOG.exception(tr("Ошибка чтения дополнительных датчиков", "Optional sensor read failed"))
        now = time.time()
        continues = self.analyzer.previous is not None
        heavy, episodes, battery, alerts = self.analyzer.step(now, metrics, rows, self.cfg)
        stored = dict(metrics, poll_seconds=self.cfg["interval_seconds"], sample_continues=continues)
        self.history.save(now, stored, rows, episodes, battery, alerts, self.cfg["retention_days"])
        self.metrics = metrics
        if self.cfg["mode"] == "auto" or self._optimizer is not None:
            self.optimizer.tick(self.cfg, heavy if self.cfg["allow_process_changes"] else [], metrics)
        self.show(" ".join(alerts.values()) or None)
        for kind in alerts:
            LOG.info(tr("Предупреждение %s", "Alert %s"), kind)
        # Удаляем устаревший снимок отчёта, если он не обновлялся.
        try:
            if self.report_path.exists() and now - self.report_path.stat().st_mtime > 86400:
                self.report_path.unlink(missing_ok=True)
        except OSError:
            LOG.debug(tr("Предыдущий отчёт пока занят", "The previous report is still in use"))

    def handle(self, command):
        if command in ("en", "ru"):
            if self.invalid:
                self.show(tr("Сначала исправьте config.json.", "Fix config.json first."))
                return
            save_config(self.path, dict(read_config(self.path), language=command))
            self.reload()
            LOG.info(tr("Выбран русский язык", "Language set to English"))
        elif command == "report":
            from .report import write_report
            write_report(self.report_path, self.history.report(time.time(), self.cfg, self.paused))
            os.startfile(str(self.report_path))
        elif command == "settings":
            if self.settings_process is None or self.settings_process.poll() is not None:
                args = [sys.executable]
                env = os.environ.copy()
                if getattr(sys, "frozen", False):
                    # Окно может оставаться открытым после выхода из трея.
                    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
                else:
                    args.append(str(Path(__file__).resolve().parent.parent / "main.py"))
                self.settings_process = subprocess.Popen([*args, "--settings"], env=env)
        elif command == "folder":
            os.startfile(str(self.folder))
        elif command == "pause":
            self.paused = not self.paused
            self.reset()
            ok = self.restore()
            self.show(None if ok else tr("Откат не завершён. Проверьте журнал.",
                                         "Undo is incomplete. Check the log."))
            LOG.info(tr("Пауза %s", "Paused %s"), self.paused)
        elif command in ("auto", "undo"):
            self.set_mode("auto" if command == "auto" and self.cfg["mode"] == "advice" else "advice")

    def loop(self):
        due = 0
        failed = False
        while True:
            wait = max(0, due - time.monotonic())
            try:
                cmd = self.commands.get(timeout=wait)
            except queue.Empty:
                cmd = None
            if cmd == "exit":
                break
            try:
                self.reload()
                if cmd:
                    self.handle(cmd)
                    if cmd in ("pause", "auto", "undo"):
                        due = 0
                    continue
                due = time.monotonic() + self.cfg["interval_seconds"]
                if not self.paused:
                    self.sample()
                failed = False
            except Exception:
                LOG.exception(tr("Ошибка команды или опроса %s", "Command or polling error %s"), cmd)
                if not cmd:
                    self.reset()
                    self.restore()
                if not failed or cmd:
                    self.show(tr("Ошибка IM-CoolMind. Подробности в coolmind.log в папке данных.",
                                 "IM-CoolMind encountered an error. See coolmind.log in the data folder."))
                failed = True
                due = time.monotonic() + self.cfg["interval_seconds"]

    def run(self):
        try:
            if not self.path.exists():
                save_config(self.path, self.cfg)
            if not self.restore():
                self.show(tr("Предыдущий откат не завершён. Авто приостановлено.",
                             "Previous changes are pending restoration. Auto is paused."))
            self.history = History(self.folder / "history.sqlite3")
            self.analyzer = Analyzer(self.history.last_alerts())
            self.collector = Collector()
            try:
                self.sensors = Sensors()
            except Exception:
                LOG.exception(tr("Дополнительные датчики недоступны", "Optional sensors are unavailable"))
            LOG.info(tr("Мониторинг запущен", "Monitoring started"))
            self.loop()
        except Exception:
            LOG.exception(tr("Мониторинг остановлен из-за ошибки", "Monitoring stopped due to an error"))
            self.tray.update(message=tr("Не удалось запустить мониторинг. Проверьте coolmind.log.",
                                        "Could not start monitoring. Check coolmind.log."))
            time.sleep(3)
        finally:
            try:
                self.restore()
                if self.history:
                    self.history.close()
                if self.sensors:
                    self.sensors.close()
            finally:
                LOG.info(tr("Мониторинг остановлен", "Monitoring stopped"))
                self.tray.update(done=True)
