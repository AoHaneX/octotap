"""The Windows backend: SendInput, window and monitor queries, a low-level input hook and hotkey probing.

Everything goes through ``ctypes`` (no extra dependency). Coordinates are physical pixels: the process is made
per-monitor DPI aware. Nothing here asks for administrator rights; consequently a window of a higher-integrity
process (an "Run as administrator" program, the secure desktop) cannot be driven and reports an InputError.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

from . import coords
from .backend import Backend, InputError, InputEvent, WindowInfo
from .keys import KeySpec, parse_combo

log = logging.getLogger("octotap")
OCTOTAP_EXTRA = 0x4F435450  # "OCTP": tags every injected event so that our own hook can ignore it

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")
dwmapi = ctypes.WinDLL("dwmapi")
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
ULONG_PTR = ctypes.c_size_t
HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
)


def set_topmost(hwnd: int, on: bool) -> bool:
    """Put a window above (or back among) the others in place: no flag change, no recreation, no move or resize."""
    set_pos = user32.SetWindowPos
    set_pos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    set_pos.restype = wintypes.BOOL
    flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
    return bool(set_pos(hwnd, wintypes.HWND(-1 if on else -2), 0, 0, 0, 0, flags))  # HWND_TOPMOST / HWND_NOTOPMOST


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]  # fmt: skip


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]  # fmt: skip


class _InputUnion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _InputUnion)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]  # fmt: skip


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]  # fmt: skip


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]  # fmt: skip


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT),
    ]  # fmt: skip


def _prototypes() -> None:
    u = user32
    u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    u.SendInput.restype = wintypes.UINT
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u.GetAncestor.restype = wintypes.HWND
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    u.IsWindow.argtypes = u.IsWindowVisible.argtypes = u.IsIconic.argtypes = [wintypes.HWND]
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.WindowFromPoint.restype = wintypes.HWND
    u.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongW.restype = wintypes.LONG
    u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    u.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, MONITORENUMPROC, wintypes.LPARAM]
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    u.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    u.OpenInputDesktop.restype = wintypes.HANDLE
    u.CloseDesktop.argtypes = [wintypes.HANDLE]
    u.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
    u.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
        ctypes.POINTER(ULONG_PTR),
    ]  # fmt: skip
    u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    u.SetWindowsHookExW.restype = wintypes.HHOOK
    u.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    u.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    u.CallNextHookEx.restype = ctypes.c_ssize_t
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    u.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]  # fmt: skip
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


_prototypes()


def ensure_dpi_awareness() -> None:
    """Make the process per-monitor DPI aware (v2) so that every coordinate is a physical pixel."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):  # already set by Qt, or an older Windows
        pass


# --------------------------------------------------------------------------------------------- injection

_MOUSE_FLAGS = {  # button -> (down flag, up flag, mouseData)
    "left": (0x0002, 0x0004, 0), "right": (0x0008, 0x0010, 0), "middle": (0x0020, 0x0040, 0),
    "x1": (0x0080, 0x0100, 1), "x2": (0x0080, 0x0100, 2),
}  # fmt: skip
_WHEEL_DELTA = 120


def _send_input(items: list[INPUT]) -> None:
    """Inject events; raise InputError when Windows accepted fewer than asked (blocked, UIPI, secure desktop)."""
    array = (INPUT * len(items))(*items)
    sent = user32.SendInput(len(items), array, ctypes.sizeof(INPUT))
    if sent != len(items):
        raise InputError(f"SendInput accepted {sent} of {len(items)} events (error {ctypes.get_last_error()})")


def _mouse(flags: int, data: int = 0, dx: int = 0, dy: int = 0) -> INPUT:
    item = INPUT(type=0)
    item.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, OCTOTAP_EXTRA)
    return item


def _keyboard(vk: int, scan: int, flags: int) -> INPUT:
    item = INPUT(type=1)
    item.ki = KEYBDINPUT(vk, scan, flags, 0, OCTOTAP_EXTRA)
    return item


class WindowsBackend(Backend):
    def __init__(self) -> None:
        ensure_dpi_awareness()
        self._monitors: tuple[float, list[coords.Monitor]] = (0.0, [])
        self._timer_users = 0
        self._lock = threading.Lock()

    # -- injection
    def move_mouse(self, x: int, y: int) -> None:
        nx, ny = coords.to_normalized(x, y, self.monitors())
        _send_input([_mouse(0x0001 | 0x8000 | 0x4000, 0, nx, ny)])  # MOVE | ABSOLUTE | VIRTUALDESK
        if self.cursor_pos() != (x, y):  # normalisation rounding: finish with the exact pixel
            if not user32.SetCursorPos(x, y):
                raise InputError(f"SetCursorPos failed (error {ctypes.get_last_error()})")

    def mouse_button(self, button: str, down: bool) -> None:
        down_flag, up_flag, data = _MOUSE_FLAGS[button]
        _send_input([_mouse(down_flag if down else up_flag, data)])

    def scroll(self, dy: int, dx: int) -> None:
        events = []
        if dy:
            events.append(_mouse(0x0800, dy * _WHEEL_DELTA))
        if dx:
            events.append(_mouse(0x1000, dx * _WHEEL_DELTA))
        _send_input(events)

    def key(self, spec: KeySpec, down: bool) -> None:
        if spec.vk is None:
            self.char(spec.char or spec.name, down)
            return
        flags = (0x0001 if spec.extended else 0) | (0 if down else 0x0002)
        scan = user32.MapVirtualKeyW(spec.vk, 0)
        if scan:  # games read hardware scan codes (DirectInput, raw input): send them, Windows derives the virtual key
            _send_input([_keyboard(0, scan, flags | 0x0008)])  # KEYEVENTF_SCANCODE
        else:
            _send_input([_keyboard(spec.vk, 0, flags)])

    def char(self, ch: str, down: bool) -> None:
        units = ch.encode("utf-16-le")
        codes = [int.from_bytes(units[i : i + 2], "little") for i in range(0, len(units), 2)]
        if not down:
            codes.reverse()
        _send_input([_keyboard(0, code, 0x0004 | (0 if down else 0x0002)) for code in codes])

    # -- queries
    def cursor_pos(self) -> tuple[int, int]:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def monitors(self) -> list[coords.Monitor]:
        with self._lock:
            stamp, cached = self._monitors
            if cached and time.monotonic() - stamp < 1.0:
                return cached
        found: list[coords.Monitor] = []

        def callback(handle, _dc, _rect, _data):
            info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
            if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
                dpi_x, dpi_y = wintypes.UINT(96), wintypes.UINT(96)
                try:
                    ctypes.windll.shcore.GetDpiForMonitor(handle, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
                except OSError:
                    pass
                r = info.rcMonitor
                found.append(coords.Monitor(r.left, r.top, r.right, r.bottom, dpi_x.value / 96))
            return True

        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(callback), 0)
        with self._lock:
            self._monitors = (time.monotonic(), found)
        return found

    def _info(self, hwnd: int) -> WindowInfo | None:
        if not hwnd or not user32.IsWindow(hwnd):
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        owner = user32.GetAncestor(hwnd, 3) or hwnd  # GA_ROOTOWNER
        return WindowInfo(
            hwnd, owner, pid.value, _process_name(pid.value), buffer.value,
            (rect.left, rect.top, rect.right, rect.bottom), (origin.x, origin.y), pid.value == os.getpid(),
        )  # fmt: skip

    def foreground_window(self) -> WindowInfo | None:
        return self._info(user32.GetForegroundWindow())

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self._info(hwnd)

    def capture_window(self, hwnd: int) -> tuple[int, int, bytes] | None:
        """Draw the window with PrintWindow (works for most windows even when covered; not for minimized ones)."""
        if not hwnd or user32.IsIconic(hwnd):
            return None
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width < 8 or height < 8:
            return None
        gdi32.CreateCompatibleDC.restype = gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.ReleaseDC.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.PrintWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.UINT]
        screen = user32.GetDC(None)
        dc = gdi32.CreateCompatibleDC(screen)
        bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
        try:
            old = gdi32.SelectObject(dc, bitmap)
            ok = user32.PrintWindow(hwnd, dc, 2)  # PW_RENDERFULLCONTENT
            gdi32.SelectObject(dc, old)
            if not ok:
                return None
            header = (ctypes.c_int32 * 10)(40, width, -height, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)  # BITMAPINFOHEADER
            buffer = ctypes.create_string_buffer(width * height * 4)
            gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT,
                                        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]  # fmt: skip
            if not gdi32.GetDIBits(dc, bitmap, 0, height, buffer, header, 0):
                return None
            return width, height, buffer.raw
        finally:
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(dc)
            user32.ReleaseDC(None, screen)

    def modifier_down(self, name: str) -> bool | None:
        codes = {"ctrl": (0x11,), "shift": (0x10,), "alt": (0x12,), "win": (0x5B, 0x5C)}.get(name)
        return None if codes is None else any(user32.GetAsyncKeyState(c) & 0x8000 for c in codes)

    def activate_window(self, hwnd: int) -> bool:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)  # allowed because the user has just clicked Start in OctoTap
        return user32.GetForegroundWindow() == hwnd

    def window_exists(self, hwnd: int) -> bool:
        return bool(user32.IsWindow(hwnd))

    def window_at(self, x: int, y: int) -> WindowInfo | None:
        hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
        return self._info(user32.GetAncestor(hwnd, 2) or hwnd) if hwnd else None  # GA_ROOT

    def list_windows(self) -> list[WindowInfo]:
        found: list[int] = []

        def callback(hwnd, _param):
            if user32.IsWindowVisible(hwnd) and not _cloaked(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
                if not user32.GetWindowLongW(hwnd, -20) & 0x80:  # skip WS_EX_TOOLWINDOW
                    found.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(callback), 0)
        infos = [self._info(h) for h in found]
        return [i for i in infos if i is not None and i.title != "Program Manager"]

    def session_locked(self) -> bool:
        """True while the secure desktop (lock screen, UAC prompt) has the input: it cannot be opened then."""
        desktop = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desktop:
            return True
        user32.CloseDesktop(desktop)
        return False

    def is_sensitive_context(self) -> bool:
        from .recorder import looks_sensitive

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        thread = user32.GetWindowThreadProcessId(hwnd, None)
        gui = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if user32.GetGUIThreadInfo(thread, ctypes.byref(gui)) and gui.hwndFocus:
            result = ULONG_PTR(0)
            # EM_GETPASSWORDCHAR: non-zero for a classic password edit box
            if (
                user32.SendMessageTimeoutW(gui.hwndFocus, 0x00D2, 0, 0, 0x0002, 50, ctypes.byref(result))
                and result.value
            ):
                return True
        info = self._info(hwnd)
        return bool(info and looks_sensitive(info.title))

    def timer_resolution(self, fine: bool) -> None:
        """1 ms system timer while an automation runs, so that short intervals are respected."""
        with self._lock:
            if fine:
                self._timer_users += 1
                if self._timer_users == 1:
                    winmm.timeBeginPeriod(1)
            elif self._timer_users:
                self._timer_users -= 1
                if self._timer_users == 0:
                    winmm.timeEndPeriod(1)


def _cloaked(hwnd: int) -> bool:
    value = wintypes.DWORD(0)
    dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))  # DWMWA_CLOAKED
    return bool(value.value)


def _process_name(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(handle)


# --------------------------------------------------------------------------------------------- hotkeys


def probe_hotkey(combo_text: str) -> bool:
    """False when another program already owns this hotkey system-wide (RegisterHotKey refuses it)."""
    combo = parse_combo(combo_text)
    modifiers = 0x4000  # MOD_NOREPEAT
    for name, flag in (("alt", 1), ("ctrl", 2), ("shift", 4), ("win", 8)):
        if name in combo.mods:
            modifiers |= flag
    if not user32.RegisterHotKey(None, 0x0C70, modifiers, combo.vk):
        return ctypes.get_last_error() != 1409  # ERROR_HOTKEY_ALREADY_REGISTERED
    user32.UnregisterHotKey(None, 0x0C70)
    return True


class InputMonitor:
    """Low-level keyboard (always) and mouse (only while recording) hook running in its own thread.

    ``on_key`` receives physical key events and returns True to swallow one (a hotkey). Events injected by
    OctoTap carry ``OCTOTAP_EXTRA`` and are ignored, so an automation can never trigger itself. Callbacks run
    inside the hook: they must return in a few milliseconds and never raise (Windows removes slow hooks).
    """

    _WM_APP_MOUSE = 0x8001
    _WM_APP_REHOOK = 0x8002
    REHOOK_EVERY_S = 20.0  # Windows silently drops a low-level hook that was ever too slow: renew it now and then

    def __init__(
        self, on_key: Callable[[InputEvent], bool], on_mouse: Callable[[InputEvent], None] | None = None
    ) -> None:
        self._on_key, self._on_mouse = on_key, on_mouse
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._error = ""
        self._keyboard_hook = self._mouse_hook = None
        self._procs: list = []

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="octotap-hook", daemon=True)
        self._thread.start()
        self._ready.wait(3)
        if self._error:
            raise InputError(self._error)
        threading.Thread(target=self._renew, name="octotap-hook-renew", daemon=True).start()

    def _renew(self) -> None:
        while self._thread is not None:
            time.sleep(self.REHOOK_EVERY_S)
            if self._thread is not None:
                user32.PostThreadMessageW(self._thread_id, self._WM_APP_REHOOK, 0, 0)

    def stop(self) -> None:
        if self._thread is None:
            return
        user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
        self._thread.join(3)
        self._thread = None

    def set_mouse_capture(self, on: bool) -> None:
        if self._thread is not None:
            user32.PostThreadMessageW(self._thread_id, self._WM_APP_MOUSE, 1 if on else 0, 0)

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        module = kernel32.GetModuleHandleW(None)
        keyboard_proc = HOOKPROC(self._keyboard)
        mouse_proc = HOOKPROC(self._mouse)
        self._procs = [keyboard_proc, mouse_proc]  # keep the callbacks alive
        self._keyboard_hook = user32.SetWindowsHookExW(13, keyboard_proc, module, 0)  # WH_KEYBOARD_LL
        if not self._keyboard_hook:
            self._error = f"cannot install the keyboard hook (error {ctypes.get_last_error()})"
            self._ready.set()
            return
        self._ready.set()
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == self._WM_APP_REHOOK:
                fresh = user32.SetWindowsHookExW(13, keyboard_proc, module, 0)
                if fresh:  # install the new one first: there is never a moment without a hook
                    user32.UnhookWindowsHookEx(self._keyboard_hook)
                    self._keyboard_hook = fresh
                else:
                    log.warning("could not renew the keyboard hook (error %s)", ctypes.get_last_error())
            elif message.message == self._WM_APP_MOUSE:
                if message.wParam and not self._mouse_hook:
                    self._mouse_hook = user32.SetWindowsHookExW(14, mouse_proc, module, 0)  # WH_MOUSE_LL
                elif not message.wParam and self._mouse_hook:
                    user32.UnhookWindowsHookEx(self._mouse_hook)
                    self._mouse_hook = None
        for hook in (self._keyboard_hook, self._mouse_hook):
            if hook:
                user32.UnhookWindowsHookEx(hook)
        self._keyboard_hook = self._mouse_hook = None

    def _keyboard(self, code: int, w_param: int, l_param: int) -> int:
        try:
            if code >= 0:
                info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if info.dwExtraInfo != OCTOTAP_EXTRA:
                    event = InputEvent("key", w_param in (0x100, 0x104), info.vkCode, t=time.monotonic())
                    if self._on_key(event):
                        return 1
        except Exception:  # noqa: BLE001 - never let an exception escape into the hook chain
            log.exception("keyboard hook callback failed")
        return user32.CallNextHookEx(None, code, w_param, l_param)

    def _mouse(self, code: int, w_param: int, l_param: int) -> int:
        try:
            if code >= 0 and self._on_mouse is not None:
                info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if info.dwExtraInfo != OCTOTAP_EXTRA:
                    event = _mouse_event(w_param, info)
                    if event is not None:
                        self._on_mouse(event)
        except Exception:  # noqa: BLE001
            pass
        return user32.CallNextHookEx(None, code, w_param, l_param)


_BUTTON_MESSAGES = {
    0x201: ("left", True), 0x202: ("left", False), 0x204: ("right", True), 0x205: ("right", False),
    0x207: ("middle", True), 0x208: ("middle", False),
}  # fmt: skip


def _mouse_event(message: int, info: MSLLHOOKSTRUCT) -> InputEvent | None:
    now, x, y = time.monotonic(), info.pt.x, info.pt.y
    if message == 0x200:
        return InputEvent("move", x=x, y=y, t=now)
    if message in _BUTTON_MESSAGES:
        button, down = _BUTTON_MESSAGES[message]
        return InputEvent("button", down, button=button, x=x, y=y, t=now)
    if message in (0x20B, 0x20C):
        return InputEvent(
            "button", message == 0x20B, button="x1" if (info.mouseData >> 16) == 1 else "x2", x=x, y=y, t=now
        )
    if message in (0x20A, 0x20E):
        delta = ctypes.c_short(info.mouseData >> 16).value // _WHEEL_DELTA
        return InputEvent(
            "wheel", x=x, y=y, dx=delta if message == 0x20E else 0, dy=delta if message == 0x20A else 0, t=now
        )
    return None


# --------------------------------------------------------------------------------------------- process


def set_app_id(app_id: str) -> None:
    """Give the process its own taskbar identity (grouping, notification area name)."""
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)


_single_instance_handle = None


def claim_single_instance(name: str) -> bool:
    """True when this process is the only one holding ``name`` (a named mutex of the user's session)."""
    global _single_instance_handle
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _single_instance_handle = kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() != 183 and bool(_single_instance_handle)  # ERROR_ALREADY_EXISTS
