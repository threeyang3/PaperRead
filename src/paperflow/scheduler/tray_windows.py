"""Native Windows notification icon and popup menu for PaperFlow Core."""
from __future__ import annotations

import ctypes
import logging
import struct
import threading
import uuid
from collections.abc import Callable
from ctypes import wintypes as wt
from pathlib import Path

from paperflow.logging_config import JsonFormatter
from paperflow.scheduler.tray import _TrayModel
from paperflow.zotero.store import layout

_LOG = logging.getLogger(__name__)
_WM_NULL = 0x0000
_WM_DESTROY = 0x0002
_WM_CLOSE = 0x0010
_WM_CONTEXTMENU = 0x007B
_WM_TIMER = 0x0113
_WM_LBUTTONUP = 0x0202
_WM_RBUTTONUP = 0x0205
_WM_NOTIFICATION = 0x8001
_NIN_SELECT = 0x0400
_NIN_KEYSELECT = 0x0401
_NIM_ADD = 0
_NIM_MODIFY = 1
_NIM_DELETE = 2
_NIM_SETVERSION = 4
_NIF_MESSAGE = 0x01
_NIF_ICON = 0x02
_NIF_TIP = 0x04
_NIF_GUID = 0x20
_NIF_SHOWTIP = 0x80
_MF_GRAYED = 0x01
_MF_CHECKED = 0x08
_MF_SEPARATOR = 0x0800
_TPM_RIGHTBUTTON = 0x02
_TPM_NONOTIFY = 0x80
_TPM_RETURNCMD = 0x0100
_WS_EX_TOOLWINDOW = 0x0080
_WS_POPUP = 0x80000000
_ERROR_ALREADY_EXISTS = 183


class _WindowClass(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("callback", ctypes.c_void_p),
        ("class_extra", ctypes.c_int),
        ("window_extra", ctypes.c_int),
        ("instance", wt.HINSTANCE),
        ("icon", wt.HICON),
        ("cursor", wt.HANDLE),
        ("background", wt.HBRUSH),
        ("menu_name", wt.LPCWSTR),
        ("class_name", wt.LPCWSTR),
    ]


class _NotifyIconData(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("window", wt.HWND),
        ("icon_id", wt.UINT),
        ("flags", wt.UINT),
        ("callback_message", wt.UINT),
        ("icon", wt.HICON),
        ("tooltip", wt.WCHAR * 128),
        ("state", wt.DWORD),
        ("state_mask", wt.DWORD),
        ("info", wt.WCHAR * 256),
        ("version", wt.UINT),
        ("info_title", wt.WCHAR * 64),
        ("info_flags", wt.DWORD),
        ("guid", wt.DWORD * 4),
        ("balloon_icon", wt.HICON),
    ]


class _Message(ctypes.Structure):
    _fields_ = [*wt.MSG._fields_, ("private", wt.DWORD)]


class _Win32:
    def __init__(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        lresult = ctypes.c_ssize_t
        uint_ptr = ctypes.c_size_t
        self.callback_type = ctypes.WINFUNCTYPE(lresult, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

        def bind(dll, name, result, *arguments):
            function = getattr(dll, name)
            function.restype = result
            function.argtypes = arguments
            return function

        self.module = bind(kernel, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
        self.create_mutex = bind(kernel, "CreateMutexW", wt.HANDLE, wt.LPVOID, wt.BOOL, wt.LPCWSTR)
        self.close_handle = bind(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
        self.register_class = bind(
            user, "RegisterClassW", wt.ATOM, ctypes.POINTER(_WindowClass)
        )
        self.unregister_class = bind(user, "UnregisterClassW", wt.BOOL, wt.LPCWSTR, wt.HINSTANCE)
        self.create_window = bind(
            user, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
            wt.HINSTANCE, wt.LPVOID,
        )
        self.destroy_window = bind(user, "DestroyWindow", wt.BOOL, wt.HWND)
        self.default_window_proc = bind(
            user, "DefWindowProcW", lresult, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
        )
        self.register_message = bind(user, "RegisterWindowMessageW", wt.UINT, wt.LPCWSTR)
        self.post_message = bind(
            user, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
        )
        self.post_quit = bind(user, "PostQuitMessage", None, ctypes.c_int)
        self.set_timer = bind(user, "SetTimer", uint_ptr, wt.HWND, uint_ptr, wt.UINT, wt.LPVOID)
        self.kill_timer = bind(user, "KillTimer", wt.BOOL, wt.HWND, uint_ptr)
        message_pointer = ctypes.POINTER(_Message)
        self.get_message = bind(
            user, "GetMessageW", ctypes.c_int, message_pointer, wt.HWND, wt.UINT, wt.UINT
        )
        self.translate_message = bind(user, "TranslateMessage", wt.BOOL, message_pointer)
        self.dispatch_message = bind(user, "DispatchMessageW", lresult, message_pointer)
        self.cursor_pos = bind(user, "GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
        self.set_foreground_window = bind(user, "SetForegroundWindow", wt.BOOL, wt.HWND)
        self.create_menu = bind(user, "CreatePopupMenu", wt.HMENU)
        self.append_menu = bind(
            user, "AppendMenuW", wt.BOOL, wt.HMENU, wt.UINT, uint_ptr, wt.LPCWSTR
        )
        self.track_menu = bind(
            user, "TrackPopupMenu", wt.UINT, wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wt.HWND, wt.LPVOID,
        )
        self.end_menu = bind(user, "EndMenu", wt.BOOL)
        self.destroy_menu = bind(user, "DestroyMenu", wt.BOOL, wt.HMENU)
        self.create_icon = bind(
            user, "CreateIconFromResourceEx", wt.HICON, ctypes.POINTER(ctypes.c_ubyte),
            wt.DWORD, wt.BOOL, wt.DWORD, ctypes.c_int, ctypes.c_int, wt.UINT,
        )
        self.destroy_icon = bind(user, "DestroyIcon", wt.BOOL, wt.HICON)
        self.notify = bind(
            shell, "Shell_NotifyIconW", wt.BOOL, wt.DWORD, ctypes.POINTER(_NotifyIconData)
        )


def _paper_icon(api: _Win32):
    """Create a 32px icon using the PaperFlow document silhouette."""
    size = 32
    pixels = bytearray()
    mask = bytearray()
    for row in reversed(range(size)):
        mask_row = 0
        for col in range(size):
            x = (col + 0.5) * 24 / size
            y = (row + 0.5) * 24 / size
            if 5 <= x < 20 and 3 <= y < 21 and x <= y + 12.5:
                if x >= 15.5 and y < 7.5:
                    color = (0xCC, 0xE3, 0xFF, 255)
                elif (
                    7 <= x < 18 and 5 <= y < 19 and (x < 14 or y >= 9)
                    and not (9 <= x < 16 and 12 <= y < 14)
                    and not (9 <= x < 14 and 16 <= y < 18)
                ):
                    color = (255, 255, 255, 255)
                else:
                    color = (0x3B, 0x82, 0xF6, 255)
            else:
                color = (0, 0, 0, 0)
                mask_row |= 1 << (size - 1 - col)
            red, green, blue, alpha = color
            pixels.extend((blue, green, red, alpha))
        mask.extend(mask_row.to_bytes(4, "big"))
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels), 0, 0, 0, 0)
    resource = header + pixels + mask
    buffer = (ctypes.c_ubyte * len(resource)).from_buffer_copy(resource)
    return api.create_icon(buffer, len(buffer), True, 0x00030000, size, size, 0)


def _tray_guid(root: Path) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"paperflow-core:{str(root.resolve()).casefold()}")


class WindowsTray:
    def __init__(self, service, *, request_exit: Callable[[], None]):
        self.service = service
        self.logger = _LOG
        self.model = _TrayModel(service, self.logger, request_exit=request_exit)
        self.thread = threading.Thread(target=self._run, name="paperflow-tray", daemon=True)
        self.stopping = threading.Event()
        self.window = None
        self.guid = _tray_guid(service.root)
        self.data = _NotifyIconData(size=ctypes.sizeof(_NotifyIconData), icon_id=1)
        self.data.guid = (wt.DWORD * 4).from_buffer_copy(self.guid.bytes_le)
        self.taskbar_created = 0
        self.installed = False
        self.install_failure_logged = False
        self.version_four = False
        self.menu_open = False

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stopping.set()
        window = self.window
        if window:
            self.api.post_message(window, _WM_CLOSE, 0, 0)
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            self.logger.warning("Timed out while closing the PaperFlow notification icon")

    def _run(self) -> None:
        if self.stopping.is_set():
            return
        handler = None
        try:
            log_dir = layout(self.service.root)["logs"]
            log_dir.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(log_dir / "core-tray.log", encoding="utf-8")
            handler.setFormatter(JsonFormatter())
            self.logger = logging.Logger(__name__)
            self.logger.addHandler(handler)
            self.model.logger = self.logger
        except OSError:
            self.logger.exception("Could not open the Windows tray log")
        try:
            self._message_loop()
        except Exception as exc:
            self.logger.error("Windows notification icon could not run: %s", exc, exc_info=True)
        finally:
            if handler:
                self.logger.removeHandler(handler)
                handler.close()

    def _message_loop(self) -> None:
        self.api = _Win32()
        # Explorer notification icons belong to the interactive Windows session.
        ctypes.set_last_error(0)
        mutex = self.api.create_mutex(None, False, f"Local\\PaperFlow.Core.Tray.{self.guid.hex}")
        last_error = ctypes.get_last_error()
        if not mutex:
            raise ctypes.WinError(last_error)
        try:
            if last_error != _ERROR_ALREADY_EXISTS:
                self._serve_messages()
        finally:
            self.api.close_handle(mutex)

    def _serve_messages(self) -> None:
        module = self.api.module(None)
        callback = self.api.callback_type(self._window_proc)
        class_name = f"PaperFlow.Core.Tray.{id(self):x}"
        window_class = _WindowClass(
            callback=ctypes.cast(callback, ctypes.c_void_p),
            instance=module,
            class_name=class_name,
        )
        if not self.api.register_class(ctypes.byref(window_class)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            self.taskbar_created = self.api.register_message("TaskbarCreated")
            self.data.icon = _paper_icon(self.api)
            if not self.taskbar_created or not self.data.icon:
                raise ctypes.WinError(ctypes.get_last_error())
            self.window = self.api.create_window(
                _WS_EX_TOOLWINDOW, class_name, "PaperFlow Core", _WS_POPUP, 0, 0, 0, 0,
                None, None, module, None,
            )
            if not self.window:
                raise ctypes.WinError(ctypes.get_last_error())
            self.data.window = self.window
            self.data.callback_message = _WM_NOTIFICATION
            if self.stopping.is_set():
                return
            if not self.api.set_timer(self.window, 1, 30000, None):
                raise ctypes.WinError(ctypes.get_last_error())
            self._refresh()
            message = _Message()
            while True:
                result = self.api.get_message(ctypes.byref(message), None, 0, 0)
                if result == 0:
                    break
                if result == -1:
                    raise ctypes.WinError(ctypes.get_last_error())
                self.api.translate_message(ctypes.byref(message))
                self.api.dispatch_message(ctypes.byref(message))
        finally:
            if self.window:
                self.api.destroy_window(self.window)
            if self.data.icon:
                self.api.destroy_icon(self.data.icon)
            self.api.unregister_class(class_name, module)

    def _refresh(self) -> None:
        tooltip = self.model.tooltip(self.model.schedule())
        if self.installed:
            if tooltip == self.data.tooltip:
                return
            self.data.tooltip = tooltip
            self.data.flags = _NIF_TIP | _NIF_GUID | _NIF_SHOWTIP
            if self.api.notify(_NIM_MODIFY, ctypes.byref(self.data)):
                return
        self.data.tooltip = tooltip
        self.data.flags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP | _NIF_GUID | _NIF_SHOWTIP
        self.installed = bool(self.api.notify(_NIM_ADD, ctypes.byref(self.data)))
        if self.installed:
            self.data.version = 4
            self.version_four = bool(self.api.notify(_NIM_SETVERSION, ctypes.byref(self.data)))
            self.install_failure_logged = False
        elif not self.install_failure_logged:
            self.logger.warning("Windows Explorer did not accept the PaperFlow notification icon")
            self.install_failure_logged = True

    def _window_proc(self, window, message, wparam, lparam):
        try:
            if message == self.taskbar_created and self.taskbar_created:
                self.installed = False
                self._refresh()
                return 0
            if message == _WM_TIMER:
                self._refresh()
                return 0
            if message == _WM_NOTIFICATION:
                event = lparam & 0xFFFF
                menu_events = (
                    {_NIN_SELECT, _NIN_KEYSELECT, _WM_CONTEXTMENU}
                    if self.version_four else {_WM_LBUTTONUP, _WM_RBUTTONUP}
                )
                if event in menu_events and not self.menu_open and not self.stopping.is_set():
                    self._show_menu(window, wparam if self.version_four else None)
                return 0
            if message == _WM_CLOSE:
                if self.menu_open:
                    self.api.end_menu()
                else:
                    self.api.destroy_window(window)
                return 0
            if message == _WM_DESTROY:
                self.api.kill_timer(window, 1)
                self.data.flags = _NIF_GUID
                self.api.notify(_NIM_DELETE, ctypes.byref(self.data))
                self.installed = False
                self.window = None
                self.api.post_quit(0)
                return 0
        except Exception as exc:
            self.logger.error("Windows tray event failed: %s", exc, exc_info=True)
        return self.api.default_window_proc(window, message, wparam, lparam)

    def _show_menu(self, window, position) -> None:
        self.menu_open = True
        menu = None
        try:
            menu = self.api.create_menu()
            if not menu:
                raise ctypes.WinError(ctypes.get_last_error())
            schedule = self.model.schedule()
            for entry in self.model.menu(schedule):
                flags = 0
                if not entry.label:
                    flags = _MF_SEPARATOR
                elif not entry.command or not entry.enabled:
                    flags = _MF_GRAYED
                if entry.checked:
                    flags |= _MF_CHECKED
                label = entry.label.replace("&", "&&") if entry.label else None
                if not self.api.append_menu(menu, flags, entry.command, label):
                    raise ctypes.WinError(ctypes.get_last_error())
            if position is not None and (position & 0xFFFFFFFF) != 0xFFFFFFFF:
                x = ctypes.c_short(position & 0xFFFF).value
                y = ctypes.c_short((position >> 16) & 0xFFFF).value
            else:
                point = wt.POINT()
                if not self.api.cursor_pos(ctypes.byref(point)):
                    raise ctypes.WinError(ctypes.get_last_error())
                x, y = point.x, point.y
            self.api.set_foreground_window(window)
            command = self.api.track_menu(
                menu, _TPM_RIGHTBUTTON | _TPM_NONOTIFY | _TPM_RETURNCMD, x, y, 0, window, None
            )
            self.api.post_message(window, _WM_NULL, 0, 0)
            if command and not self.stopping.is_set():
                self.model.perform(command, schedule)
                self._refresh()
        finally:
            if menu:
                self.api.destroy_menu(menu)
            self.menu_open = False
            if self.stopping.is_set():
                self.api.post_message(window, _WM_CLOSE, 0, 0)
