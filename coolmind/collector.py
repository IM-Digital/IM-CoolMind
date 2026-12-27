"""Срезы процессов, памяти, CPU и скорости локальных счётчиков ввода-вывода."""

import ctypes as ct
import logging
import os
from pathlib import Path
import re
import time

import psutil

from .analysis import cpu_share, valid_gap
from .categories import BROWSERS, classify
from .i18n import tr

LOG = logging.getLogger("coolmind")


class ProcessInfo(ct.Structure):
    # Начальная часть SYSTEM_PROCESS_INFORMATION, включая рабочий набор.
    _fields_ = [
        ("next", ct.c_uint32), ("threads", ct.c_uint32), ("reserved", ct.c_byte * 24),
        ("created", ct.c_int64), ("user", ct.c_int64), ("kernel", ct.c_int64),
        ("length", ct.c_ushort), ("max_length", ct.c_ushort), ("name", ct.c_void_p),
        ("base_priority", ct.c_int32), ("pid", ct.c_size_t), ("parent", ct.c_size_t),
        ("handles", ct.c_uint32), ("session", ct.c_uint32), ("key", ct.c_size_t),
        ("peak_virtual", ct.c_size_t), ("virtual", ct.c_size_t), ("faults", ct.c_uint32),
        ("peak_rss", ct.c_size_t), ("rss", ct.c_size_t),
    ]


class ProcessList:
    """Один запрос к ядру вместо сотен отдельных запросов к защищённым процессам."""

    def __init__(self):
        self.buf = ct.create_string_buffer(512 * 1024)
        self.query = None
        try:
            if ct.sizeof(ct.c_void_p) == 8:
                self.query = ct.WinDLL("ntdll").NtQuerySystemInformation
                self.query.argtypes = [ct.c_ulong, ct.c_void_p, ct.c_ulong, ct.POINTER(ct.c_ulong)]
                self.query.restype = ct.c_uint32
        except (AttributeError, OSError):
            pass

    def native(self):
        length = ct.c_ulong()
        for _ in range(4):
            status = self.query(5, self.buf, len(self.buf), ct.byref(length))
            if status == 0:
                break
            if status != 0xC0000004 or length.value > 16 * 1024 * 1024:
                raise OSError(f"NtQuerySystemInformation: {status:x}")
            self.buf = ct.create_string_buffer(length.value + 128 * 1024)
        else:
            raise OSError(tr(
                "Список процессов изменяется слишком быстро", "The process list is changing too quickly",
            ))
        base = ct.addressof(self.buf)
        size = min(length.value, len(self.buf))
        pos, result = 0, []
        while pos + ct.sizeof(ProcessInfo) <= size:
            p = ProcessInfo.from_buffer(self.buf, pos)
            if p.pid and p.name and p.length:
                if p.length % 2 or not base <= p.name <= base + size - p.length:
                    raise ValueError(tr("Недопустимый адрес имени", "Invalid process name address"))
                name = ct.string_at(p.name, p.length).decode("utf-16-le", "replace")
                created = (p.created - 116444736000000000) / 10_000_000
                result.append((p.pid, created, name, (p.user + p.kernel) / 10_000_000, p.rss))
            if not p.next:
                if not result:
                    raise ValueError(tr("Пустой список", "Empty process list"))
                return result
            if p.next < ct.sizeof(ProcessInfo):
                break
            pos += p.next
        raise ValueError(tr(
            "Неверная длина структуры процесса", "Invalid process information structure length",
        ))

    def read(self):
        if self.query:
            try:
                return self.native()
            except (ValueError, OSError, OverflowError):
                LOG.warning(
                    tr("Переход на резервный опрос psutil", "Falling back to psutil for process sampling"),
                    exc_info=True,
                )
                self.query = None
        output = []
        for p in psutil.process_iter(["name", "create_time", "cpu_times", "memory_info"]):
            data = p.info
            cpu, ram = data["cpu_times"], data["memory_info"]
            if p.pid and cpu and ram and data["name"] and data["create_time"]:
                output.append((p.pid, data["create_time"], data["name"], cpu.user + cpu.system, ram.rss))
        return output


def startup_names():
    """Читаем только настройки локального ПК, команды не выполняем и не сохраняем."""
    import winreg

    result = set()
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            for key in ("Run", "RunOnce"):
                try:
                    path = rf"Software\Microsoft\Windows\CurrentVersion\{key}"
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as reg:
                        for i in range(winreg.QueryInfoKey(reg)[1]):
                            _, cmd, kind = winreg.EnumValue(reg, i)
                            if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                                continue
                            match = re.match(r'^\s*"?([^"]+?\.exe)(?=["\s]|$)', cmd, re.I)
                            if match:
                                result.add(Path(match[1]).name.casefold())
                except OSError:
                    continue
    for env in ("APPDATA", "ProgramData"):
        path = Path(os.environ.get(env, "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
        if (not path.is_absolute() or path.drive.startswith("\\")
                or ct.windll.kernel32.GetDriveTypeW(path.anchor) != 3):
            continue
        try:
            for file in path.iterdir():
                if file.suffix.lower() in (".lnk", ".exe"):
                    result.add(file.with_suffix(".exe").name.casefold())
        except OSError:
            pass
    return result


def is_renderer(pid, created):
    try:
        proc = psutil.Process(pid)
        if abs(proc.create_time() - created) < 0.001:
            return any(arg in ("--type=renderer", "-contentproc") for arg in proc.cmdline())
    except (psutil.Error, OSError, ValueError):
        pass
    return False


def io_counts():
    totals = {}
    for func, keys, attrs in (
        (psutil.disk_io_counters, ("disk_read", "disk_write"), ("read_bytes", "write_bytes")),
        (psutil.net_io_counters, ("net_sent", "net_recv"), ("bytes_sent", "bytes_recv")),
    ):
        try:
            sample = func()
        except (OSError, RuntimeError, psutil.Error):
            sample = None
        totals.update({k: getattr(sample, a, None) for k, a in zip(keys, attrs)})
    return totals


class Collector:
    def __init__(self):
        self.processes = ProcessList()
        self.cores = psutil.cpu_count() or 1
        self.startup = set()
        self.services = set()
        self.next_startup = self.next_services = 0
        self.renderers = {}
        self.reset()

    def reset(self):
        self.last = None
        self.times = {}
        self.io = {}

    def refresh_roles(self, now):
        if now >= self.next_startup:
            self.startup = startup_names()
            self.next_startup = now + 900
        if now >= self.next_services:
            self.services = set()
            for service in ("wuauserv", "UsoSvc", "DoSvc"):
                try:
                    self.services.add(psutil.win_service_get(service).pid())
                except (OSError, psutil.Error):
                    pass
            self.next_services = now + 60

    def read(self, interval):
        now = time.monotonic()
        dt = now - self.last if valid_gap(self.last, now, interval) else 0
        self.refresh_roles(now)
        cpu = psutil.cpu_percent()
        totals = io_counts()
        metrics = {"cpu": cpu if dt else None, "ram": psutil.virtual_memory().percent}
        for key, count in totals.items():
            old = self.io.get(key)
            metrics[key] = (round((count - old) / dt, 1) if dt and old is not None
                            and count is not None and count >= old else None)
        times, rows, renderers = {}, [], {}
        for pid, created, name, used, rss in self.processes.read():
            key = pid, created
            times[key] = used
            cpu = cpu_share(used - self.times.get(key, used), dt, self.cores)
            lower = name.casefold()
            if lower in BROWSERS:
                renderers[key] = (self.renderers[key] if key in self.renderers
                                  else is_renderer(pid, created))
            code = classify(lower, renderer=renderers.get(key, False),
                            startup=lower in self.startup, update_service=pid in self.services)
            rows.append(dict(pid=pid, created=created, name=name, cpu=cpu,
                             ram_mb=round(rss / 1048576, 2), code=code))
        self.last, self.io, self.times, self.renderers = now, totals, times, renderers
        return metrics, rows
