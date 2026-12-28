"""Нативное меню Windows, системный значок и уведомления без окна консоли."""

import ctypes as c
from ctypes import wintypes as w
import logging
from queue import Empty, SimpleQueue
import sys

from .icons import ICON_PATH
from .i18n import get_language, tr

LOG = logging.getLogger("coolmind")
TITLE = "IM-CoolMind"
EVENT, UPDATE = 0x8001, 0x8002
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
EXE_ICON_RESOURCE = 1
SM_CXSMICON = 49
PROC = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WindowClass(c.Structure):
    _fields_ = [
        ("style", w.UINT), ("callback", PROC), ("classExtra", c.c_int), ("windowExtra", c.c_int),
        ("instance", w.HINSTANCE), ("icon", w.HICON), ("cursor", w.HANDLE),
        ("background", w.HBRUSH), ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
    ]


class NotifyData(c.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
        ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
        ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
        ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
        ("guidItem", c.c_byte * 16), ("hBalloonIcon", w.HICON),
    ]


def bind(lib, name, result, *args):
    fun = getattr(lib, name)
    fun.restype, fun.argtypes = result, args
    return fun


user = c.WinDLL("user32", use_last_error=True)
instance = bind(c.WinDLL("kernel32"), "GetModuleHandleW", w.HMODULE, w.LPCWSTR)(None)
register = bind(user, "RegisterClassW", w.ATOM, c.POINTER(WindowClass))
unregister = bind(user, "UnregisterClassW", w.BOOL, w.LPCWSTR, w.HINSTANCE)
create = bind(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
              c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
default = bind(user, "DefWindowProcW", c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
post = bind(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
destroy = bind(user, "DestroyWindow", w.BOOL, w.HWND)
get_message = bind(user, "GetMessageW", c.c_int, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
dispatch = bind(user, "DispatchMessageW", c.c_ssize_t, c.POINTER(w.MSG))
notify = bind(c.WinDLL("shell32"), "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(NotifyData))
load_image = bind(user, "LoadImageW", w.HICON, w.HINSTANCE, w.LPCWSTR, w.UINT,
                  c.c_int, c.c_int, w.UINT)
destroy_icon = bind(user, "DestroyIcon", w.BOOL, w.HICON)
new_menu = bind(user, "CreatePopupMenu", w.HMENU)
add_item = bind(user, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR)
show_menu = bind(user, "TrackPopupMenu", w.UINT, w.HMENU, w.UINT, c.c_int, c.c_int,
                 c.c_int, w.HWND, c.c_void_p)
free_menu = bind(user, "DestroyMenu", w.BOOL, w.HMENU)
foreground = bind(user, "SetForegroundWindow", w.BOOL, w.HWND)


def _load_tray_icon():
    size = max(16, min(64, user.GetSystemMetrics(SM_CXSMICON)))
    if getattr(sys, "frozen", False):
        # Win32 принимает номер ресурса вместо указателя на строку.
        resource = c.cast(c.c_void_p(EXE_ICON_RESOURCE), w.LPCWSTR)
        icon = load_image(instance, resource, IMAGE_ICON, size, size, 0)
    else:
        icon = load_image(None, str(ICON_PATH), IMAGE_ICON, size, size, LR_LOADFROMFILE)
    if not icon:
        raise c.WinError(c.get_last_error())
    return icon


def menu_items(paused, auto):
    return [
        ("report", tr("Открыть отчёт", "Open report")),
        ("pause", tr("Продолжить мониторинг", "Resume monitoring") if paused
         else tr("Пауза мониторинга", "Pause monitoring")),
        ("auto", tr('Перейти в "Советы"', "Switch to Advice mode") if auto
         else tr('Включить режим "Авто"', "Enable Auto mode")),
        ("undo", tr("Отменить все оптимизации", "Undo all optimizations")), (None, None),
        ("settings", tr("Настройки", "Settings")),
        ("folder", tr("Открыть папку данных", "Open data folder")),
        ("ru", "Русский") if get_language() == "en" else ("en", "English"),
        (None, None), ("exit", tr("Выход", "Exit")),
    ]


class Tray:
    def __init__(self, command):
        self.command = command
        self.pending = SimpleQueue()
        self.callback = PROC(self._proc)
        self.taskbar = user.RegisterWindowMessageW("TaskbarCreated")
        self.icon = None
        self.hwnd = None
        self.auto = self.paused = self.present = False
        self.tip = TITLE + tr(" | Первый замер", " | Taking the first sample")
        self.window_class = WindowClass(callback=self.callback, instance=instance, name=TITLE)

    def _send(self, action, message=None):
        data = NotifyData(cbSize=c.sizeof(NotifyData), hWnd=self.hwnd, uID=1,
                          uFlags=7, uCallbackMessage=EVENT, hIcon=self.icon,
                          szTip=self.tip[:126])
        if message:
            data.uFlags |= 16
            data.szInfoTitle, data.szInfo, data.dwInfoFlags = TITLE, message[:254], 1
        return bool(notify(action, c.byref(data)))

    def _refresh(self, message=None):
        if self.present and self._send(1, message):
            return
        self.present = self._send(0, message)

    def open(self):
        self.icon = _load_tray_icon()
        if not register(c.byref(self.window_class)):
            raise c.WinError(c.get_last_error())
        self.hwnd = create(0, TITLE, TITLE, 0, 0, 0, 0, 0, None, None, instance, None)
        if not self.hwnd:
            raise c.WinError(c.get_last_error())
        self._refresh()

    def update(self, **kwargs):
        # Рабочий поток не вызывает методы оболочки напрямую.
        self.pending.put(kwargs)
        post(self.hwnd, UPDATE, 0, 0)

    def _popup(self):
        items = menu_items(self.paused, self.auto)
        menu = new_menu()
        try:
            for i, (cmd, label) in enumerate(items, 1):
                add_item(menu, 0 if cmd else 0x800, i, label)
            point = w.POINT()
            user.GetCursorPos(c.byref(point))
            foreground(self.hwnd)
            index = show_menu(menu, 0x102, point.x, point.y, 0, self.hwnd, None)
            post(self.hwnd, 0, 0, 0)
            if 1 <= index <= len(items):
                self.command(items[index - 1][0])
        finally:
            free_menu(menu)

    def _proc(self, hwnd, message, wp, lp):
        try:
            if message == EVENT:
                if lp in (0x0205, 0x007B):
                    self._popup()
                elif lp in (0x0202, 0x0400, 0x0401, 0x0405):
                    self.command("report")
                return 0
            if message == UPDATE:
                while True:
                    try:
                        data = self.pending.get_nowait()
                    except Empty:
                        return 0
                    if data.get("done"):
                        user.PostQuitMessage(0)
                        return 0
                    for field in ("tip", "paused", "auto"):
                        if field in data:
                            setattr(self, field, data[field])
                    self._refresh(data.get("message"))
            if message == self.taskbar and self.hwnd:
                self.present = False
                self._refresh()
                return 0
            if message == 0x0010 or (message == 0x0016 and wp):
                self.command("exit")
                return 0
            if message == 0x0011:
                return 1
        except Exception:
            LOG.exception(tr("Ошибка обработки меню", "Tray menu error"))
        return default(hwnd, message, wp, lp)

    def run(self):
        msg = w.MSG()
        while True:
            status = get_message(c.byref(msg), None, 0, 0)
            if status <= 0:
                if status < 0:
                    raise c.WinError(c.get_last_error())
                return
            user.TranslateMessage(c.byref(msg))
            dispatch(c.byref(msg))

    def close(self):
        if self.hwnd:
            self._send(2)
            destroy(self.hwnd)
            unregister(TITLE, instance)
            self.hwnd = None
        if self.icon:
            destroy_icon(self.icon)
            self.icon = None
