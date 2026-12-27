"""Локальные показания Windows и опциональных поставщиков WMI."""

import ctypes
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from ctypes import wintypes as win
from functools import cache
from pathlib import Path
from uuid import UUID

from .i18n import tr


_PTR = ctypes.c_void_p
_OUT_PTR = ctypes.POINTER(_PTR)
_DWORD_PTR = ctypes.POINTER(win.DWORD)
_HRESULT = ctypes.c_long
_NAMESPACES = ("LibreHardwareMonitor", "OpenHardwareMonitor")
_PROBE_ERRORS = (OSError, AttributeError, ValueError, ET.ParseError, subprocess.SubprocessError)
_POWER_MODE_NAMES = {
    0: ("Энергосбережение", "Energy saver"),
    1: ("Максимальная энергоэффективность", "Best power efficiency"),
    2: ("Сбалансированный", "Balanced"),
    3: ("Высокая производительность", "High performance"),
    4: ("Максимальная производительность", "Best performance"),
}


@cache
def _system_library(name):
    return ctypes.WinDLL(name, winmode=0x00000800)  # LOAD_LIBRARY_SEARCH_SYSTEM32


def _function(library, name, result, *args):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = args
    return function


class _PowerStatus(ctypes.Structure):
    _fields_ = [
        ("ac", ctypes.c_ubyte),
        ("flags", ctypes.c_ubyte),
        ("percent", ctypes.c_ubyte),
        ("saver", ctypes.c_ubyte),
        ("life", win.DWORD),
        ("full_life", win.DWORD),
    ]


def _power_values(status):
    plugged = {0: False, 1: True}.get(status.ac)
    has_battery = None if status.flags == 255 else not bool(status.flags & 128)
    percent = status.percent if has_battery is not False and status.percent <= 100 else None
    return percent, plugged, has_battery


def _power_mode_name(mode, saver):
    names = _POWER_MODE_NAMES.get(0 if saver else mode)
    return tr(*names) if names is not None else None


def localize_power_mode(value):
    """Переводит известную метку из истории на текущий язык."""
    for names in _POWER_MODE_NAMES.values():
        if value in names:
            return tr(*names)
    return value


class _WindowsPower:
    def __init__(self):
        self._kernel = _system_library("kernel32.dll")
        self._status = _function(
            self._kernel, "GetSystemPowerStatus", win.BOOL, ctypes.POINTER(_PowerStatus)
        )
        self._mode = None
        self._saver = False
        self._registration = _PTR()
        try:
            self._register_mode()
        except (OSError, AttributeError):
            pass

    def _register_mode(self):
        power = _system_library("powrprof.dll")
        callback_type = ctypes.WINFUNCTYPE(None, ctypes.c_int, _PTR)
        register = _function(
            power, "PowerRegisterForEffectivePowerModeNotifications", _HRESULT,
            win.ULONG, callback_type, _PTR, _OUT_PTR
        )
        self._unregister_mode = _function(
            power, "PowerUnregisterFromEffectivePowerModeNotifications", _HRESULT, _PTR
        )
        self._mode_callback = callback_type(self._receive_mode)
        registration = _PTR()
        if register(1, self._mode_callback, None, ctypes.byref(registration)) == 0:
            self._registration = registration
        else:
            self._mode_callback = None

    def _receive_mode(self, mode, _context):
        self._mode = mode

    def status(self):
        status = _PowerStatus()
        if self._status(ctypes.byref(status)):
            self._saver = status.saver == 1
            return _power_values(status)
        self._saver = False
        return None, None, None

    def mode(self):
        return _power_mode_name(self._mode, self._saver)

    def plan(self):
        power = _system_library("powrprof.dll")
        active = _function(power, "PowerGetActiveScheme", win.DWORD, _PTR, _OUT_PTR)
        friendly_name = _function(
            power, "PowerReadFriendlyName", win.DWORD, _PTR, _PTR, _PTR, _PTR, _PTR, _DWORD_PTR
        )
        free = _function(self._kernel, "LocalFree", _PTR, _PTR)
        scheme = _PTR()
        if active(None, ctypes.byref(scheme)) != 0:
            return None
        try:
            size = win.DWORD()
            status = friendly_name(None, scheme, None, None, None, ctypes.byref(size))
            if status not in (0, 234) or not 0 < size.value <= 8192:
                return None
            name = ctypes.create_unicode_buffer(size.value // ctypes.sizeof(ctypes.c_wchar))
            if friendly_name(None, scheme, None, None, name, ctypes.byref(size)) == 0:
                return name.value.strip() or None
            return None
        finally:
            free(scheme)

    def close(self):
        if self._registration and self._unregister_mode(self._registration) == 0:
            self._registration = _PTR()
            self._mode_callback = None


def _battery_wear(report):
    designed = charged = 0
    tags = ("DesignCapacity", "FullChargeCapacity")
    with report.open("rb") as stream:
        # Раздел Batteries находится перед историей работы и содержит текущие ёмкости.
        for _, element in ET.iterparse(stream, events=("end",)):
            if element.tag.rsplit("}", maxsplit=1)[-1] != "Batteries":
                continue
            for battery in element:
                if battery.tag.rsplit("}", maxsplit=1)[-1] != "Battery":
                    continue
                values = {
                    child.tag.rsplit("}", maxsplit=1)[-1]: child.text for child in battery
                }
                try:
                    design, charge = (int(values.get(tag) or "0") for tag in tags)
                except ValueError:
                    continue
                if design > 0 and charge > 0:
                    designed += design
                    charged += charge
            break
    if designed:
        return round(max(0.0, 100.0 * (designed - charged) / designed), 1)
    return None


def _read_battery_wear():
    local_app_data = os.environ.get("LOCALAPPDATA")
    system_root = os.environ.get("SystemRoot")
    if not local_app_data or not system_root:
        return None
    powercfg = Path(system_root, "System32", "powercfg.exe")
    # В каталоге профиля отчёт наследует разрешения профиля и удаляется после чтения.
    with tempfile.TemporaryDirectory(prefix="IM-CoolMind-", dir=local_app_data) as directory:
        report = Path(directory, "battery.xml")
        completed = subprocess.run(
            [str(powercfg), "/batteryreport", "/xml", "/duration", "1", "/output", str(report)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
            timeout=5,
        )
        return _battery_wear(report) if completed.returncode == 0 else None


class _PdhValue(ctypes.Union):
    _fields_ = [("number", ctypes.c_double), ("large", ctypes.c_int64), ("text", _PTR)]


class _PdhFormattedValue(ctypes.Structure):
    _fields_ = [("status", win.DWORD), ("value", _PdhValue)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("name", win.LPWSTR), ("sample", _PdhFormattedValue)]


_GPU_INSTANCE = re.compile(r"^pid_\d+_(.+?_eng_\d+)_engtype_.+\Z")


def _gpu_utilization(samples):
    engines = {}
    for instance, utilization in samples:
        if not instance or not math.isfinite(utilization) or utilization < 0:
            continue
        match = _GPU_INSTANCE.fullmatch(instance)
        engine = match.group(1) if match else instance
        engines[engine] = engines.get(engine, 0.0) + utilization
    if engines:
        # Как в Диспетчере задач, показатель определяется самым загруженным движком.
        return round(min(100.0, max(engines.values())), 1)
    return None


class _GpuCounter:
    _MORE_DATA = 0x800007D2
    _MAX_BUFFER = 4 * 1024 * 1024

    def __init__(self):
        pdh = _system_library("pdh.dll")
        open_query = _function(
            pdh, "PdhOpenQueryW", win.DWORD, win.LPCWSTR, ctypes.c_size_t, _OUT_PTR
        )
        add_counter = _function(
            pdh, "PdhAddEnglishCounterW", win.DWORD, _PTR, win.LPCWSTR, ctypes.c_size_t, _OUT_PTR
        )
        self._collect = _function(pdh, "PdhCollectQueryData", win.DWORD, _PTR)
        self._formatted = _function(
            pdh, "PdhGetFormattedCounterArrayW", win.DWORD, _PTR, win.DWORD,
            _DWORD_PTR, _DWORD_PTR, _PTR
        )
        self._close = _function(pdh, "PdhCloseQuery", win.DWORD, _PTR)
        self._query = _PTR()
        self._counter = _PTR()
        self.failed = False
        self._primed = False
        if open_query(None, 0, ctypes.byref(self._query)) != 0:
            raise OSError(tr("Не удалось открыть счётчики PDH", "Could not open PDH counters"))
        path = r"\GPU Engine(*)\Utilization Percentage"
        if add_counter(self._query, path, 0, ctypes.byref(self._counter)) != 0:
            self.close()
            raise OSError(tr("Счётчик загрузки GPU недоступен", "The GPU utilization counter is unavailable"))

    def read(self):
        if self._collect(self._query) != 0:
            self.failed = True
            return None
        if not self._primed:
            self._primed = True
            return None
        size = win.DWORD()
        count = win.DWORD()
        flags = 0x0200 | 0x8000  # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
        status = self._formatted(
            self._counter, flags, ctypes.byref(size), ctypes.byref(count), None
        )
        if status != self._MORE_DATA or not 0 < size.value <= self._MAX_BUFFER:
            return None
        # Список процессов может измениться между запросом размера и чтением.
        for _ in range(2):
            buffer = ctypes.create_string_buffer(size.value)
            status = self._formatted(
                self._counter, flags, ctypes.byref(size), ctypes.byref(count), buffer
            )
            if status == 0:
                if count.value > len(buffer) // ctypes.sizeof(_PdhItem):
                    return None
                items = ctypes.cast(buffer, ctypes.POINTER(_PdhItem))
                rows = (items[index] for index in range(count.value))
                return _gpu_utilization(
                    (item.name, item.sample.value.number)
                    for item in rows
                    if item.sample.status in (0, 1)
                )
            if status != self._MORE_DATA or not 0 < size.value <= self._MAX_BUFFER:
                break
        return None

    def close(self):
        if self._query:
            self._close(self._query)
            self._query = _PTR()


class _VariantValue(ctypes.Union):
    _fields_ = [
        ("text", _PTR),
        ("single", ctypes.c_float),
        ("double", ctypes.c_double),
        ("record", _PTR * 2),
    ]


class _Variant(ctypes.Structure):
    _fields_ = [("type", win.WORD), ("reserved", win.WORD * 3), ("value", _VariantValue)]


def _guid(string):
    return (ctypes.c_ubyte * 16).from_buffer_copy(UUID(string).bytes_le)


def _com_method(interface, index, result, *args):
    table = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(_PTR))).contents
    return ctypes.WINFUNCTYPE(result, _PTR, *args)(table[index])


def _check_com(status):
    if status < 0:
        raise OSError(status, tr("Не удалось прочитать WMI", "Could not read WMI data"))


@contextmanager
def _com_pointer():
    pointer = _PTR()
    try:
        yield pointer
    finally:
        if pointer:
            _com_method(pointer, 2, win.ULONG)(pointer)  # IUnknown::Release


class _WmiReader:
    _CLSID_LOCATOR = _guid("4590f811-1d3a-11d0-891f-00aa004b2e24")
    _IID_LOCATOR = _guid("dc12a687-737f-11cf-884d-00aa004b2e24")

    def __init__(self):
        ole = _system_library("ole32.dll")
        automation = _system_library("oleaut32.dll")
        self._initialize = _function(ole, "CoInitializeEx", _HRESULT, _PTR, win.DWORD)
        self._uninitialize = _function(ole, "CoUninitialize", None)
        self._create = _function(
            ole, "CoCreateInstance", _HRESULT, _PTR, _PTR, win.DWORD, _PTR, _OUT_PTR
        )
        self._blanket = _function(
            ole, "CoSetProxyBlanket", _HRESULT, _PTR, win.DWORD, win.DWORD,
            _PTR, win.DWORD, win.DWORD, _PTR, win.DWORD
        )
        self._allocate_string = _function(automation, "SysAllocString", _PTR, win.LPCWSTR)
        self._free_string = _function(automation, "SysFreeString", None, _PTR)
        self._clear = _function(automation, "VariantClear", _HRESULT, ctypes.POINTER(_Variant))

    @contextmanager
    def _bstr(self, text):
        value = self._allocate_string(text)
        if value is None:
            raise OSError(tr("Не удалось выделить BSTR", "Could not allocate a BSTR"))
        try:
            yield value
        finally:
            self._free_string(value)

    def _field(self, item, getter, field):
        variant = _Variant()
        try:
            _check_com(getter(item, field, 0, ctypes.byref(variant), None, None))
            if variant.type == 8 and variant.value.text:  # VT_BSTR
                return ctypes.wstring_at(variant.value.text)
            if variant.type == 4:  # VT_R4
                return variant.value.single
            if variant.type == 5:  # VT_R8
                return variant.value.double
            return None
        finally:
            self._clear(ctypes.byref(variant))

    def _enumerate(self, enumerator, fields):
        # IEnumWbemClassObject::Next и IWbemClassObject::Get.
        next_item = _com_method(enumerator, 4, _HRESULT, ctypes.c_long, win.ULONG,
                                _OUT_PTR, ctypes.POINTER(win.ULONG))
        rows = []
        for _ in range(1024):
            with _com_pointer() as item:
                count = win.ULONG()
                status = next_item(enumerator, 150, 1, ctypes.byref(item), ctypes.byref(count))
                _check_com(status)
                if not count.value:
                    break
                getter = _com_method(item, 4, _HRESULT, win.LPCWSTR, ctypes.c_long,
                                     ctypes.POINTER(_Variant), _PTR, _PTR)
                rows.append(tuple(self._field(item, getter, field) for field in fields))
        return rows

    def query(self, namespace, query, fields):
        status = self._initialize(None, 0)  # COINIT_MULTITHREADED
        if (status & 0xFFFFFFFF) != 0x80010106:  # RPC_E_CHANGED_MODE
            _check_com(status)
        try:
            with _com_pointer() as locator:
                _check_com(self._create(self._CLSID_LOCATOR, None, 1, self._IID_LOCATOR,
                                        ctypes.byref(locator)))
                # IWbemLocator::ConnectServer, только локальное пространство имён.
                connect = _com_method(locator, 3, _HRESULT, _PTR, _PTR, _PTR, _PTR,
                                      ctypes.c_long, _PTR, _PTR, _OUT_PTR)
                with self._bstr(namespace) as scope, _com_pointer() as service:
                    _check_com(connect(locator, scope, None, None, None, 0x80, None, None,
                                       ctypes.byref(service)))
                    # RPC_C_AUTHN_WINNT, RPC_C_AUTHN_LEVEL_CALL, RPC_C_IMP_LEVEL_IMPERSONATE.
                    _check_com(self._blanket(service, 10, 0, None, 3, 3, None, 0))
                    # IWbemServices::ExecQuery с WBEM_FLAG_FORWARD_ONLY | RETURN_IMMEDIATELY.
                    execute = _com_method(service, 20, _HRESULT, _PTR, _PTR, ctypes.c_long,
                                          _PTR, _OUT_PTR)
                    with (
                        self._bstr("WQL") as language,
                        self._bstr(query) as statement,
                        _com_pointer() as enumerator,
                    ):
                        _check_com(execute(service, language, statement, 0x30, None,
                                           ctypes.byref(enumerator)))
                        return self._enumerate(enumerator, fields)
        finally:
            if status >= 0:
                self._uninitialize()


def _hardware_values(rows):
    cpu = {}
    gpu = {}
    fans = {}
    for name, identifier, sensor_type, value in rows:
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        if not name or not identifier:
            continue
        if sensor_type == "Fan" and value >= 0:
            title = name if name not in fans else f"{name} ({identifier})"
            fans[title] = round(value)
        if sensor_type != "Temperature" or not -40 <= value <= 150:
            continue
        hardware = identifier.lstrip("/").split("/", maxsplit=1)[0].lower()
        label = name.lower()
        if hardware in ("intelcpu", "amdcpu", "cpu"):
            priority = 2 if "package" in label or "tctl/tdie" in label else 1
            cpu[priority] = max(value, cpu.get(priority, value))
        if hardware in ("nvidiagpu", "amdgpu", "atigpu", "intelgpu", "gpu"):
            priority = 2 if label in ("gpu core", "gpu package", "gpu temperature") else 1
            gpu[priority] = max(value, gpu.get(priority, value))
    return cpu[max(cpu)] if cpu else None, gpu[max(gpu)] if gpu else None, fans


def _read_hardware():
    reader = _WmiReader()
    for namespace in _NAMESPACES:
        try:
            rows = reader.query(
                f"root\\{namespace}",
                "SELECT Name, Identifier, SensorType, Value FROM Sensor "
                "WHERE SensorType = 'Temperature' OR SensorType = 'Fan'",
                ("Name", "Identifier", "SensorType", "Value"),
            )
        except OSError:
            continue
        cpu, gpu, fans = _hardware_values(rows)
        if cpu is not None or gpu is not None or fans:
            return cpu, gpu, fans, namespace
    return None


class _DeferredProbe:
    """Выполняет редкий запрос вне потока сбора показаний."""

    def __init__(self, action, interval, retry, *, daemon, max_age=math.inf):
        self._action = action
        self._interval = interval
        self._retry = retry
        self._daemon = daemon
        self._max_age = max_age
        self._reading = (None, 0)
        self._next_read = 0
        self._worker = None

    def _refresh(self, started):
        value = None
        try:
            value = self._action()
        except _PROBE_ERRORS:
            pass
        completed = time.monotonic()
        self._reading = (value, completed)
        self._next_read = started + self._interval if value is not None else completed + self._retry

    def read(self, now):
        if now + 0.05 >= self._next_read and (self._worker is None or not self._worker.is_alive()):
            self._worker = threading.Thread(target=self._refresh, args=(now,), daemon=self._daemon)
            self._worker.start()
            # При редком опросе старое значение уже истекло. Ограничиваем ожидание WMI.
            if self._daemon:
                self._worker.join(timeout=0.15)
        value, completed = self._reading
        return value if now - completed <= self._max_age else None

    def close(self):
        # Дожидаемся удаления временного отчёта, если powercfg ещё работает.
        if self._worker is not None and not self._daemon:
            self._worker.join()


class Sensors:
    """Один экземпляр для одного потока опроса. Все запросы выполняются локально."""

    def __init__(self):
        self._closed = False
        self._power = None
        self._gpu = None
        self._gpu_value = None
        self._next_gpu = 0
        self._plan = None
        self._next_plan = 0
        self._wear = _DeferredProbe(_read_battery_wear, 4 * 3600, 3600, daemon=False)
        self._hardware = _DeferredProbe(_read_hardware, 5, 120, daemon=True, max_age=25)
        if sys.platform == "win32":
            try:
                self._power = _WindowsPower()
            except _PROBE_ERRORS:
                pass

    def read(self):
        result = dict.fromkeys((
            "cpu_temp", "gpu_temp", "gpu_load", "battery_percent", "plugged",
            "wear_percent", "power_plan", "power_mode", "sensor_source",
        ))
        result["fans"] = {}
        if self._closed or sys.platform != "win32":
            return result
        now = time.monotonic()
        has_battery = None
        if self._power is not None:
            try:
                result["battery_percent"], result["plugged"], has_battery = self._power.status()
                result["power_mode"] = self._power.mode()
            except _PROBE_ERRORS:
                pass
            if now >= self._next_plan:
                self._next_plan = now + 15
                try:
                    self._plan = self._power.plan()
                except _PROBE_ERRORS:
                    self._plan = None
            result["power_plan"] = self._plan
        if has_battery is not False:
            result["wear_percent"] = self._wear.read(now)
        hardware = self._hardware.read(now)
        if hardware is not None:
            cpu, gpu, fans, source = hardware
            result.update(cpu_temp=cpu, gpu_temp=gpu, fans=fans.copy(), sensor_source=source)
        result["gpu_load"] = self._read_gpu(now)
        return result

    def _read_gpu(self, now):
        if now < self._next_gpu:
            return self._gpu_value
        self._next_gpu = now + 2
        try:
            if self._gpu is None:
                self._gpu = _GpuCounter()
            self._gpu_value = self._gpu.read()
            if not self._gpu.failed:
                return self._gpu_value
        except _PROBE_ERRORS:
            pass
        if self._gpu is not None:
            self._gpu.close()
            self._gpu = None
        self._gpu_value = None
        self._next_gpu = now + 60
        return None

    def close(self):
        self._closed = True
        if self._power is not None:
            self._power.close()
            self._power = None
        if self._gpu is not None:
            self._gpu.close()
            self._gpu = None
        self._wear.close()
        self._hardware.close()
