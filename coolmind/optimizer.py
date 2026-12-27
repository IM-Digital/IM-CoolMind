"""Обратимые изменения приоритета, EcoQoS и схемы питания Windows."""

from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import logging
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Callable, Iterator, Protocol
from uuid import UUID

from .config import LIMITS
from .i18n import tr


_NORMAL = 0x20
_BELOW_NORMAL = 0x4000
_POWER_SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
_FILETIME_EPOCH = 116444736000000000
_MAX_JOURNAL_BYTES = 1024 * 1024
_PROTECTED_NAMES = frozenset({
    "applicationframehost.exe", "armourycrate.exe", "asusoptimization.exe",
    "audiodg.exe", "chrome.exe", "cmd.exe", "code.exe", "codex.exe",
    "conhost.exe", "csrss.exe", "ctfmon.exe", "dllhost.exe", "dwm.exe",
    "explorer.exe", "firefox.exe", "gamingservices.exe", "lsass.exe",
    "msedge.exe", "msmpeng.exe", "myasus.exe", "nissrv.exe", "obs64.exe",
    "onedrive.exe", "openconsole.exe", "powershell.exe", "pwsh.exe",
    "registry.exe", "remoting_host.exe", "runtimebroker.exe", "searchhost.exe",
    "securityhealthservice.exe", "securityhealthsystray.exe", "services.exe",
    "shellexperiencehost.exe", "sihost.exe", "smss.exe", "spoolsv.exe",
    "startmenuexperiencehost.exe", "svchost.exe", "taskhostw.exe", "taskmgr.exe",
    "teams.exe", "textinputhost.exe", "tiworker.exe", "trustedinstaller.exe",
    "werfault.exe", "windowsterminal.exe", "wininit.exe", "winlogon.exe",
    "wudfhost.exe", "zoom.exe",
})


def _exe_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    name = value.strip().casefold()
    if not name.endswith(".exe") or not 4 < len(name) <= 255 or any(
        c in '\\/:*?"<>|' or ord(c) < 32 for c in name
    ):
        return ""
    return name


def _names(values: object) -> set[str]:
    if not isinstance(values, list):
        raise ValueError(tr("Список приложений должен быть массивом", "The app list must be an array"))
    names = {_exe_name(item) for item in values}
    if "" in names:
        raise ValueError(tr(
            "Список приложений содержит некорректное имя EXE", "The app list contains an invalid .exe file name",
        ))
    return names


def _pid(value: object) -> bool:
    return type(value) is int and 4 < value < 2**32


def _number(value: object) -> bool:
    return type(value) in (float, int) and -1e20 < value < 1e20 and math.isfinite(value)


@dataclass(frozen=True)
class _Identity:
    pid: int
    name: str
    filetime: int

    def matches_sample(self, created: float) -> bool:
        # У psutil время в секундах Unix, а в журнале точный FILETIME из HANDLE.
        seconds = (self.filetime - _FILETIME_EPOCH) / 10_000_000
        return abs(seconds - created) <= 4 * math.ulp(seconds)


@dataclass(frozen=True)
class _Sample:
    pid: int
    name: str
    created: float


@dataclass(frozen=True)
class _Change:
    kind: str
    before: int | str
    after: int | str
    identity: _Identity | None = None

    @classmethod
    def parse(cls, value: object) -> _Change:
        if not isinstance(value, dict) or set(value) != {"kind", "before", "after", "identity"}:
            raise ValueError(tr("Некорректная запись журнала", "Invalid recovery journal entry"))
        kind, before, after = value["kind"], value["before"], value["after"]
        identity = value["identity"]
        if kind == "power" and identity is None:
            if isinstance(before, str) and str(UUID(before)) == before and before != _POWER_SAVER:
                if after == _POWER_SAVER:
                    return cls(kind, before, after)
        elif isinstance(identity, dict) and set(identity) == {"pid", "name", "filetime"}:
            pid, name, filetime = identity["pid"], identity["name"], identity["filetime"]
            if (
                _pid(pid)
                and _exe_name(name)
                and name == _exe_name(name)
                and name not in _PROTECTED_NAMES
                and type(filetime) is int
                and _FILETIME_EPOCH < filetime < 2**63
                and type(before) is int
                and type(after) is int
                and ((kind == "priority" and (before, after) == (_NORMAL, _BELOW_NORMAL))
                     or (kind == "eco" and before in (0, 1) and after == 2))
            ):
                return cls(kind, before, after, _Identity(pid, name, filetime))
        raise ValueError(tr("Недопустимое действие в журнале", "Invalid action in the recovery journal"))

    @property
    def label(self) -> str:
        if self.identity is None:
            return tr("схема питания", "power plan")
        setting = tr("приоритет", "priority") if self.kind == "priority" else "EcoQoS"
        return f"{setting}, {self.identity.name}, PID {self.identity.pid}"


class _Journal:
    def __init__(self, path: Path):
        self.path = path
        try:
            with path.open("rb") as file:
                raw = file.read(_MAX_JOURNAL_BYTES + 1)
        except FileNotFoundError:
            self.changes: list[_Change] = []
            return
        if len(raw) > _MAX_JOURNAL_BYTES:
            raise ValueError(tr("Журнал слишком велик", "The recovery journal is too large"))
        data = json.loads(raw, object_pairs_hook=self._unique_keys)
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "changes"}
            or type(data["version"]) is not int
            or data["version"] != 1
            or not isinstance(data["changes"], list)
        ):
            raise ValueError(tr("Неизвестный формат журнала", "Unrecognized recovery journal format"))
        self.changes = [_Change.parse(item) for item in data["changes"]]
        keys = {(item.kind, item.identity) for item in self.changes}
        if len(keys) != len(self.changes):
            raise ValueError(tr(
                "Журнал содержит повторное действие", "The recovery journal contains a duplicate action",
            ))

    @staticmethod
    def _unique_keys(pairs: list[tuple]) -> dict:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(tr("Журнал содержит повторное поле", "The recovery journal contains a duplicate field"))
        return result

    def _write(self, changes: list[_Change]) -> None:
        if not changes:
            self.path.unlink(missing_ok=True)
        else:
            data = {"version": 1, "changes": [asdict(item) for item in changes]}
            serialized = json.dumps(data, ensure_ascii=False).encode("utf-8")
            if len(serialized) > _MAX_JOURNAL_BYTES:
                raise ValueError(tr("Журнал заполнен", "The recovery journal is full"))
            file = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False)
            temporary_path = Path(file.name)
            try:
                with file:
                    file.write(serialized)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary_path, self.path)
            finally:
                temporary_path.unlink(missing_ok=True)
        self.changes = changes

    def add(self, item: _Change) -> None:
        self._write([*self.changes, item])

    def remove(self, item: _Change) -> None:
        self._write([change for change in self.changes if change != item])


class _Process(Protocol):
    identity: _Identity

    def safe_to_change(self) -> bool: ...

    def safe_to_restore(self) -> bool: ...

    def read(self, kind: str) -> int: ...

    def replace(self, kind: str, expected: int, value: int) -> bool: ...


class Optimizer:
    def __init__(self, state_path: Path, log: logging.Logger):
        self.state_path = state_path
        self.log = log
        self._lock = threading.RLock()
        self._system: _Windows | None = None
        self._overrides: set[_Identity] = set()
        self._power_override = False
        self._hot = False

    def _windows(self) -> _Windows:
        if self._system is None:
            self._system = _Windows()
        return self._system

    def _journal(self, active: bool) -> _Journal:
        # Межпроцессный доступ ко всему приложению ограничен одним экземпляром.
        if active:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
        return _Journal(self.state_path)

    def _eligible_samples(self, config: dict, heavy: list[dict]) -> dict[int, _Sample]:
        if config.get("mode") != "auto" or config.get("allow_process_changes") is not True:
            return {}
        blocked = _PROTECTED_NAMES | _names(config.get("whitelist", []))
        allowed = _names(config.get("process_allowlist", []))
        samples = {}
        for item in heavy:
            pid, name = item.get("pid"), _exe_name(item.get("name"))
            created = item.get("created")
            if (
                _pid(pid) and pid != os.getpid()
                and name and name not in blocked and (not allowed or name in allowed)
                and _number(created) and created > 0
            ):
                samples[pid] = _Sample(pid, name, created)
        return samples

    def _want_power_saver(self, config: dict, metrics: dict) -> bool:
        if config.get("mode") != "auto" or config.get("auto_power_plan") is not True:
            self._hot = False
            self._power_override = False
            return False
        threshold = config.get("hot_cpu_c", 90)
        temperature = metrics.get("cpu_temp")
        minimum, maximum = LIMITS["hot_cpu_c"]
        self._hot = (
            _number(threshold) and minimum <= threshold <= maximum
            and _number(temperature) and 0 < temperature <= 150
            and temperature >= threshold - (5 if self._hot else 0)
        )
        return metrics.get("plugged") is False or self._hot

    def tick(self, config: dict, heavy: list[dict], metrics: dict) -> None:
        try:
            with self._lock:
                try:
                    samples = self._eligible_samples(config, heavy)
                except (ValueError, TypeError, AttributeError) as error:
                    self.log.warning(tr("Изменения процессов отключены: %s", "Process changes disabled: %s"), error)
                    samples = {}
                want_saver = self._want_power_saver(config, metrics)
                journal = self._journal(bool(samples) or want_saver)
                if journal.changes or samples or want_saver:
                    self._tick(journal, samples, want_saver)
        except (OSError, ValueError, TypeError, AttributeError, ImportError, RecursionError) as error:
            self.log.error(tr("Оптимизация приостановлена: %s", "Optimization paused: %s"), error)

    def undo(self) -> bool:
        """Восстановить подтверждённые изменения. Вернуть False, если осталось незавершённое."""
        try:
            with self._lock:
                journal = self._journal(False)
                if not journal.changes:
                    return True
                system = self._windows()
                for change in reversed(journal.changes):
                    self._restore(journal, system, change)
                return not journal.changes
        except (OSError, ValueError, TypeError, AttributeError, ImportError, RecursionError) as error:
            self.log.error(tr("Не удалось восстановить настройки: %s", "Could not restore settings: %s"), error)
            return False

    def _tick(self, journal: _Journal, samples: dict[int, _Sample], want_saver: bool) -> None:
        system = self._windows()
        try:
            services = system.service_pids() if samples else set()
        except OSError as error:
            self.log.warning(
                tr("Не удалось проверить системные службы: %s", "Could not check Windows services: %s"),
                error,
            )
            samples, services = {}, set()
        for change in reversed(journal.changes):
            identity = change.identity
            try:
                if identity is None:
                    self._reconcile(journal, change, system.active_plan(), want_saver, system.replace_plan)
                else:
                    sample = samples.get(identity.pid)
                    with system.process(identity.pid) as process:
                        if process is None or process.identity != identity:
                            journal.remove(change)
                            continue
                        if not process.safe_to_restore():
                            raise OSError(tr(
                                "Безопасность восстановления процесса не подтверждена",
                                "Could not verify that restoring the process settings is safe",
                            ))
                        keep = bool(
                            sample and self._matches(process, sample, services)
                            and identity not in self._overrides
                        )
                        self._reconcile(
                            journal, change, process.read(change.kind), keep,
                            lambda before, after: process.replace(change.kind, before, after),
                        )
            except OSError as error:
                self.log.warning(
                    tr("Изменение пока не проверено (%(setting)s): %(error)s",
                       "Change verification pending (%(setting)s): %(error)s"),
                    {"setting": change.label, "error": error},
                )
        for sample in samples.values():
            try:
                self._adjust_process(journal, system, sample, services)
            except OSError as error:
                self.log.debug(
                    tr("Процесс пропущен, PID %(pid)d: %(error)s", "Skipped process, PID %(pid)d: %(error)s"),
                    {"pid": sample.pid, "error": error},
                )
        if want_saver and not self._power_override and not any(
            change.identity is None for change in journal.changes
        ):
            before = system.active_plan()
            if before != _POWER_SAVER and system.has_power_saver():
                change = _Change("power", before, _POWER_SAVER)
                if not self._apply(journal, change, system.replace_plan):
                    self._remember_override(change)

    @staticmethod
    def _matches(process: _Process, sample: _Sample, services: set[int]) -> bool:
        return (
            sample.pid not in services and process.identity.name == sample.name
            and process.identity.matches_sample(sample.created) and process.safe_to_change()
        )

    def _adjust_process(
        self, journal: _Journal, system: _Windows, sample: _Sample, services: set[int],
    ) -> None:
        if sample.pid in services or any(
            change.identity and change.identity.pid == sample.pid for change in journal.changes
        ):
            return
        with system.process(sample.pid) as process:
            if process is None or process.identity in self._overrides or not self._matches(
                process, sample, services,
            ):
                return
            identity = process.identity
            if process.read("priority") != _NORMAL:
                return
            eco = None
            if system.eco_supported:
                try:
                    eco = process.read("eco")
                except OSError as error:
                    self.log.debug(
                        tr("Чтение EcoQoS недоступно, PID %(pid)d: %(error)s",
                           "Could not read EcoQoS, PID %(pid)d: %(error)s"),
                        {"pid": sample.pid, "error": error},
                    )

            def apply_if_background(kind: str, expected: int, value: int) -> bool:
                return process.safe_to_change() and process.replace(kind, expected, value)

            changed = self._apply(
                journal, _Change("priority", _NORMAL, _BELOW_NORMAL, identity),
                lambda before, after: apply_if_background("priority", before, after),
            )
            if changed and eco in (0, 1):
                self._apply(
                    journal, _Change("eco", eco, 2, identity),
                    lambda before, after: apply_if_background("eco", before, after),
                )

    def _apply(
        self, journal: _Journal, change: _Change,
        replace: Callable[[int | str, int | str], bool],
    ) -> bool:
        # Запись предшествует изменению. После аварии текущее значение проверяется заново.
        journal.add(change)
        try:
            applied = replace(change.before, change.after)
        except OSError as error:
            self.log.warning(
                tr("Изменение не подтверждено (%(setting)s): %(error)s",
                   "Could not confirm change (%(setting)s): %(error)s"),
                {"setting": change.label, "error": error},
            )
            raise
        if not applied:
            journal.remove(change)
            return False
        self.log.info(
            tr("Применено (%(setting)s): %(before)s -> %(after)s", "Applied (%(setting)s): %(before)s -> %(after)s"),
            {"setting": change.label, "before": change.before, "after": change.after},
        )
        return True

    def _reconcile(
        self, journal: _Journal, change: _Change, current: int | str, keep: bool,
        replace: Callable[[int | str, int | str], bool],
    ) -> None:
        # При стороннем изменении не возвращаем прежнее значение и не применяем своё повторно.
        if current != change.after:
            self._remember_override(change)
            journal.remove(change)
            self.log.info(
                tr("Текущее значение сохранено (%(setting)s): %(value)s",
                   "Kept current value (%(setting)s): %(value)s"),
                {"setting": change.label, "value": current},
            )
        elif not keep:
            if replace(change.after, change.before):
                self.log.info(
                    tr("Восстановлено (%(setting)s): %(value)s", "Restored (%(setting)s): %(value)s"),
                    {"setting": change.label, "value": change.before},
                )
            else:
                self._remember_override(change)
                self.log.info(
                    tr("Значение изменилось во время восстановления (%s)", "Value changed during restore (%s)"),
                    change.label,
                )
            journal.remove(change)

    def _remember_override(self, change: _Change) -> None:
        if change.identity is None:
            self._power_override = True
        else:
            self._overrides.add(change.identity)

    def _restore(self, journal: _Journal, system: _Windows, change: _Change) -> None:
        try:
            if change.identity is None:
                self._reconcile(journal, change, system.active_plan(), False, system.replace_plan)
                return
            with system.process(change.identity.pid) as process:
                if process is None or process.identity != change.identity:
                    journal.remove(change)
                else:
                    if not process.safe_to_restore():
                        raise OSError(tr(
                            "Безопасность восстановления процесса не подтверждена",
                            "Could not verify that restoring the process settings is safe",
                        ))
                    self._reconcile(
                        journal, change, process.read(change.kind), False,
                        lambda before, after: process.replace(change.kind, before, after),
                    )
        except OSError as error:
            self.log.warning(
                tr("Не удалось восстановить изменение (%(setting)s): %(error)s",
                   "Could not undo change (%(setting)s): %(error)s"),
                {"setting": change.label, "error": error},
            )


class _PowerThrottling(C.Structure):
    _fields_ = [("version", W.ULONG), ("control", W.ULONG), ("state", W.ULONG)]


class _ServiceStatus(C.Structure):
    _fields_ = [(name, W.DWORD) for name in (
        "service_type", "state", "controls_accepted", "exit_code", "service_exit_code",
        "checkpoint", "wait_hint", "pid", "flags",
    )]


class _Service(C.Structure):
    _fields_ = [("name", W.LPWSTR), ("display_name", W.LPWSTR), ("status", _ServiceStatus)]


class _Guid(C.Structure):
    _fields_ = [("bytes", C.c_ubyte * 16)]

    @classmethod
    def from_text(cls, value: str) -> _Guid:
        return cls((C.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le))

    def text(self) -> str:
        return str(UUID(bytes_le=bytes(self.bytes)))


_PDWORD = C.POINTER(W.DWORD)
_PGUID = C.POINTER(_Guid)


def _api(dll, name: str, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


def _ok(value) -> None:
    if not value:
        raise C.WinError(C.get_last_error())


class _Windows:
    _PROCESS_ACCESS = 0x1000 | 0x0200 | 0x100000  # QueryLimitedInformation, SetInformation, Synchronize.

    def __init__(self):
        if sys.platform != "win32":
            raise OSError(tr("Оптимизация доступна на Windows", "Optimization is available on Windows"))
        import psutil

        self._psutil = psutil
        version = sys.getwindowsversion()
        self.eco_supported = version.build >= 22621  # Чтение EcoQoS доступно с Windows 11 22H2.
        kernel = C.WinDLL("kernel32", use_last_error=True)
        user = C.WinDLL("user32", use_last_error=True)
        advapi = C.WinDLL("advapi32", use_last_error=True)
        power = C.WinDLL("powrprof", use_last_error=True)
        pointer = C.c_void_p
        filetime = C.POINTER(W.FILETIME)
        handle = W.HANDLE
        self.open_process = _api(kernel, "OpenProcess", handle, W.DWORD, W.BOOL, W.DWORD)
        self.close = _api(kernel, "CloseHandle", W.BOOL, handle)
        self.wait = _api(kernel, "WaitForSingleObject", W.DWORD, handle, W.DWORD)
        self.local_free = _api(kernel, "LocalFree", handle, handle)
        self.image = _api(kernel, "QueryFullProcessImageNameW", W.BOOL, handle, W.DWORD, W.LPWSTR, _PDWORD)
        self.times = _api(kernel, "GetProcessTimes", W.BOOL, handle, filetime, filetime, filetime, filetime)
        self.session = _api(kernel, "ProcessIdToSessionId", W.BOOL, W.DWORD, _PDWORD)
        self.is_critical = _api(kernel, "IsProcessCritical", W.BOOL, handle, C.POINTER(W.BOOL))
        self.priority = _api(kernel, "GetPriorityClass", W.DWORD, handle)
        self.set_priority = _api(kernel, "SetPriorityClass", W.BOOL, handle, W.DWORD)
        self.get_info = _api(kernel, "GetProcessInformation", W.BOOL, handle, C.c_int, pointer, W.DWORD)
        self.set_info = _api(kernel, "SetProcessInformation", W.BOOL, handle, C.c_int, pointer, W.DWORD)
        self.foreground = _api(user, "GetForegroundWindow", W.HWND)
        self.window_pid = _api(user, "GetWindowThreadProcessId", W.DWORD, W.HWND, _PDWORD)
        self.window_visible = _api(user, "IsWindowVisible", W.BOOL, W.HWND)
        self.window_minimized = _api(user, "IsIconic", W.BOOL, W.HWND)
        self.window_callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        self.enumerate_windows = _api(user, "EnumWindows", W.BOOL, self.window_callback, W.LPARAM)
        self.open_token = _api(advapi, "OpenProcessToken", W.BOOL, handle, W.DWORD, C.POINTER(handle))
        self.token_info = _api(advapi, "GetTokenInformation", W.BOOL, handle, C.c_int, pointer, W.DWORD, _PDWORD)
        self.equal_sid = _api(advapi, "EqualSid", W.BOOL, pointer, pointer)
        self.open_scm = _api(advapi, "OpenSCManagerW", handle, W.LPCWSTR, W.LPCWSTR, W.DWORD)
        self.close_scm = _api(advapi, "CloseServiceHandle", W.BOOL, handle)
        self.enum_services = _api(
            advapi, "EnumServicesStatusExW", W.BOOL, handle, C.c_int, W.DWORD, W.DWORD,
            pointer, W.DWORD, _PDWORD, _PDWORD, _PDWORD, W.LPCWSTR,
        )
        self.get_plan = _api(power, "PowerGetActiveScheme", W.DWORD, handle, C.POINTER(_PGUID))
        self.set_plan = _api(power, "PowerSetActiveScheme", W.DWORD, handle, _PGUID)
        self.read_plan_name = _api(power, "PowerReadFriendlyName", W.DWORD, handle, _PGUID, _PGUID, _PGUID, pointer, _PDWORD)
        self._own_pid = os.getpid()
        self._own_session = self.session_id(self._own_pid)
        current = _api(kernel, "GetCurrentProcess", handle)()
        self._own_token_data, _ = self.token_details(current)
        self._protected_roots = self._system_roots(kernel)

    @staticmethod
    def _system_roots(kernel) -> tuple[Path, ...]:
        windows = _api(kernel, "GetSystemWindowsDirectoryW", W.UINT, W.LPWSTR, W.UINT)
        directory = C.create_unicode_buffer(32768)
        length = windows(directory, len(directory))
        if not 0 < length < len(directory):
            raise OSError(tr("Не удалось определить системную папку", "Could not locate the system folder"))
        root = Path(directory.value)
        paths = {root, *(Path(root.anchor) / name for name in (
            "ProgramData", "Recovery", "System Volume Information", "$Recycle.Bin",
        ))}
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            if os.environ.get(variable):
                base = Path(os.environ[variable])
                paths.update({base / "WindowsApps", base / "Common Files"})
        return tuple(path.resolve() for path in paths)

    def session_id(self, pid: int) -> int:
        session = W.DWORD()
        _ok(self.session(pid, C.byref(session)))
        return session.value

    def token_details(self, process) -> tuple[C.Array, bool]:
        token = W.HANDLE()
        _ok(self.open_token(process, 0x0008, C.byref(token)))  # TOKEN_QUERY.
        try:
            size = W.DWORD()
            self.token_info(token, 1, None, 0, C.byref(size))  # TokenUser.
            if not C.sizeof(C.c_void_p) < size.value <= 256:
                raise OSError(tr("Не удалось прочитать владельца процесса", "Could not read the process owner"))
            owner = C.create_string_buffer(size.value)
            _ok(self.token_info(token, 1, owner, size.value, C.byref(size)))
            elevated = W.DWORD()
            _ok(self.token_info(token, 20, C.byref(elevated), C.sizeof(elevated), C.byref(size)))  # TokenElevation.
            return owner, bool(elevated.value)
        finally:
            self.close(token)

    def is_user_process(self, handle) -> bool:
        owner, elevated = self.token_details(handle)
        sid = C.cast(owner, C.POINTER(C.c_void_p)).contents
        own_sid = C.cast(self._own_token_data, C.POINTER(C.c_void_p)).contents
        return not elevated and bool(self.equal_sid(sid, own_sid))

    def has_user_window(self, pid: int) -> bool:
        foreground = self.foreground()
        owner = W.DWORD()
        if not foreground or not self.window_pid(foreground, C.byref(owner)) or owner.value == pid:
            return True
        found = False

        @self.window_callback
        def visit(window, _unused):
            nonlocal found
            if self.window_visible(window) and not self.window_minimized(window):
                event_owner = W.DWORD()
                if self.window_pid(window, C.byref(event_owner)) and event_owner.value == pid:
                    found = True
            return True

        _ok(self.enumerate_windows(visit, 0))
        foreground = self.foreground()
        if found or not foreground or not self.window_pid(foreground, C.byref(owner)) or owner.value == pid:
            return True
        # Защищаем также рабочие процессы активного приложения и его родителя.
        try:
            active = self._psutil.Process(owner.value)
            candidate = self._psutil.Process(pid)
            return candidate in active.parents() or active in candidate.parents()
        except self._psutil.Error:
            return True

    def service_pids(self) -> set[int]:
        scm = self.open_scm(None, None, 0x0004)  # SC_MANAGER_ENUMERATE_SERVICE.
        _ok(scm)
        try:
            buffer = C.create_string_buffer(256 * 1024)
            needed, returned, resume = W.DWORD(), W.DWORD(), W.DWORD()
            pids = set()
            while True:
                success = self.enum_services(
                    scm, 0, 0x30, 1, buffer, len(buffer), C.byref(needed),
                    C.byref(returned), C.byref(resume), None,
                )  # SC_ENUM_PROCESS_INFO, SERVICE_WIN32, SERVICE_ACTIVE.
                if not success and C.get_last_error() != 234:  # ERROR_MORE_DATA.
                    _ok(success)
                entries = (_Service * returned.value).from_buffer(buffer)
                pids.update(entry.status.pid for entry in entries if entry.status.pid)
                if success:
                    return pids
                if not returned.value or not resume.value:
                    raise OSError(tr(
                        "Не удалось полностью перечислить службы Windows", "Could not enumerate all Windows services",
                    ))
        finally:
            self.close_scm(scm)

    @contextmanager
    def process(self, pid: int) -> Iterator[_WinProcess | None]:
        handle = self.open_process(self._PROCESS_ACCESS, False, pid)
        if not handle:
            error = C.get_last_error()
            if error != 87:  # ERROR_INVALID_PARAMETER для отсутствующего PID.
                raise C.WinError(error)
            yield None
            return
        try:
            process = _WinProcess(self, handle, pid)
            yield process if process.running() else None
        finally:
            self.close(handle)

    def active_plan(self) -> str:
        guid = _PGUID()
        result = self.get_plan(None, C.byref(guid))
        if result:
            raise C.WinError(result)
        try:
            return guid.contents.text()
        finally:
            self.local_free(guid)

    def has_power_saver(self) -> bool:
        guid = _Guid.from_text(_POWER_SAVER)
        size = W.DWORD()
        # Документированный запрос размера возвращает успех для существующего плана.
        result = self.read_plan_name(None, C.byref(guid), None, None, None, C.byref(size))
        if result in (2, 3, 1168):  # ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND, ERROR_NOT_FOUND.
            return False
        if result not in (0, 234):
            raise C.WinError(result)
        return size.value > 0

    def replace_plan(self, expected: str, value: str) -> bool:
        if self.active_plan() != expected:
            return False
        guid = _Guid.from_text(value)
        result = self.set_plan(None, C.byref(guid))
        if result:
            raise C.WinError(result)
        if self.active_plan() != value:
            raise OSError(tr("Смена схемы питания не подтверждена", "Could not confirm the power plan change"))
        return True


class _WinProcess:
    def __init__(self, system: _Windows, handle, pid: int):
        self.system = system
        self.handle = handle
        created, exit_time, kernel, user = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
        _ok(system.times(handle, C.byref(created), C.byref(exit_time), C.byref(kernel), C.byref(user)))
        path = C.create_unicode_buffer(32768)
        capacity = W.DWORD(len(path))
        _ok(system.image(handle, 0, path, C.byref(capacity)))
        self.path = Path(path.value)
        filetime = (created.dwHighDateTime << 32) | created.dwLowDateTime
        self.identity = _Identity(pid, _exe_name(self.path.name), filetime)

    def running(self) -> bool:
        result = self.system.wait(self.handle, 0)
        if result == 0xFFFFFFFF:  # WAIT_FAILED.
            raise C.WinError(C.get_last_error())
        return result == 258  # WAIT_TIMEOUT, процесс ещё работает.

    def safe_to_restore(self) -> bool:
        pid = self.identity.pid
        if not self.running() or pid == self.system._own_pid or not self.identity.name:
            return False
        if self.system._own_session == 0 or self.system.session_id(pid) != self.system._own_session:
            return False
        critical = W.BOOL()
        _ok(self.system.is_critical(self.handle, C.byref(critical)))
        if critical.value or not self.system.is_user_process(self.handle):
            return False
        if not self.path.is_absolute() or self.path.drive.startswith("\\"):
            return False
        if C.windll.kernel32.GetDriveTypeW(self.path.anchor) != 3:  # Только локальный диск.
            return False
        resolved = self.path.resolve(strict=True)
        if not resolved.is_absolute() or resolved.drive.startswith("\\"):
            return False
        if self.path.name.casefold() in _PROTECTED_NAMES or resolved.name.casefold() in _PROTECTED_NAMES:
            return False
        if any(resolved.is_relative_to(root) for root in self.system._protected_roots):
            return False
        return True

    def safe_to_change(self) -> bool:
        return self.safe_to_restore() and not self.system.has_user_window(self.identity.pid)

    def _eco(self) -> _PowerThrottling:
        state = _PowerThrottling(version=1)
        _ok(self.system.get_info(self.handle, 4, C.byref(state), C.sizeof(state)))  # ProcessPowerThrottling.
        return state

    @staticmethod
    def _eco_level(state: _PowerThrottling) -> int:
        if not state.control & 1:  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED.
            return 0  # Управляет Windows.
        return 2 if state.state & 1 else 1  # Принудительно включено или выключено.

    def read(self, kind: str) -> int:
        if kind == "eco":
            return self._eco_level(self._eco())
        priority = self.system.priority(self.handle)
        _ok(priority)
        return priority

    def replace(self, kind: str, expected: int, value: int) -> bool:
        if not self.running():
            return False
        if kind == "eco":
            state = self._eco()
            if self._eco_level(state) != expected:
                return False
            state.control = (state.control & ~1) | int(value != 0)
            state.state = (state.state & ~1) | int(value == 2)
            _ok(self.system.set_info(self.handle, 4, C.byref(state), C.sizeof(state)))
        else:
            if self.read(kind) != expected:
                return False
            _ok(self.system.set_priority(self.handle, value))
        if self.running() and self.read(kind) != value:
            raise OSError(tr(
                "Изменение параметра процесса не подтверждено", "Could not confirm the process setting change",
            ))
        return True
