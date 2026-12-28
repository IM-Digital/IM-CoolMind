"""Запуск IM-CoolMind с единственным экземпляром на профиль Windows."""

import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import sys
import threading

from coolmind.i18n import set_language, tr


def limit_own_memory():
    # Ограничиваем только собственный рабочий набор. Упаковщику остаётся запас.
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    proc = ctypes.c_void_p(-1)
    low, high, flags = ctypes.c_size_t(), ctypes.c_size_t(), ctypes.c_ulong()
    if not api.GetProcessWorkingSetSizeEx(proc, ctypes.byref(low), ctypes.byref(high),
                                         ctypes.byref(flags)):
        return
    limit = 36 * 1024 * 1024
    if low.value > limit or (flags.value & 4 and high.value <= limit):
        return
    # QUOTA_LIMITS_HARDWS_MAX_ENABLE сохраняет обычное вытеснение страниц Windows.
    if not api.SetProcessWorkingSetSizeEx(proc, low, ctypes.c_size_t(limit), (flags.value & 3) | 4):
        logging.warning(tr("Windows не применила лимит памяти. Код %s",
                           "Windows could not set the memory limit. Error %s"), ctypes.get_last_error())


def main():
    set_language("en")
    if sys.platform != "win32":
        raise SystemExit("IM-CoolMind requires Windows 10 or 11.")
    import msvcrt

    folder = Path(os.environ["LOCALAPPDATA"]) / "IM-CoolMind"
    if sys.argv[1:] == ["--settings"]:
        from coolmind.settings import run_settings
        run_settings(folder / "config.json")
        return
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "instance.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            # Повторный запуск открывает отчёт уже работающего экземпляра.
            shell = ctypes.WinDLL("user32")
            shell.FindWindowW.restype = ctypes.c_void_p
            handle = shell.FindWindowW("IM-CoolMind", "IM-CoolMind")
            if handle:
                shell.PostMessageW(ctypes.c_void_p(handle), 0x8001, 1, 0x0202)
            return
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
            handlers=[RotatingFileHandler(folder / "coolmind.log", maxBytes=512 * 1024,
                                          backupCount=2, encoding="utf-8")],
        )
        from coolmind.config import initial_language
        set_language(initial_language(folder / "config.json"))
        limit_own_memory()
        from coolmind.app import Monitor
        from coolmind.tray import Tray

        commands = queue.Queue()
        tray = Tray(commands.put)
        monitor = Monitor(folder, tray, commands)
        thread = threading.Thread(target=monitor.run, name="monitor")
        try:
            tray.open()
            thread.start()
            tray.run()
        finally:
            if thread.is_alive():
                commands.put("exit")
                thread.join()
            tray.close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.exception(tr("Ошибка запуска", "Startup failed"))
        if sys.platform == "win32":
            message = tr("Ошибка запуска. Проверьте зависимости и журнал ",
                         "Startup failed. Check the dependencies and the log file at ")
            ctypes.windll.user32.MessageBoxW(None, message + r"%LOCALAPPDATA%\IM-CoolMind\coolmind.log",
                                             "IM-CoolMind", 16)
        raise
