"""What the engine needs from the operating system, and a fake that records instead of injecting.

The real implementation is ``winapi.WindowsBackend``. Tests, simulations and the lab's dry run use
``FakeBackend``: it never sends any input to the machine.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from .coords import Monitor
from .keys import KeySpec


class InputError(RuntimeError):
    """The system refused or only partly accepted an injection (blocked by UIPI, secure desktop, ...)."""


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    owner: int  # root owner window; equals hwnd for a top-level window without owner
    pid: int
    process: str  # executable file name, e.g. "notepad.exe"
    title: str
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)  # left, top, right, bottom, physical pixels
    client_origin: tuple[int, int] = (0, 0)  # screen position of the client area's top-left corner
    own: bool = False  # belongs to this very application

    @property
    def label(self) -> str:
        return f"{self.title} ({self.process})" if self.process else self.title


class Backend:
    """Interface of the platform layer. Methods raise InputError on injection failure."""

    # -- injection
    def move_mouse(self, x: int, y: int) -> None:
        raise NotImplementedError

    def mouse_button(self, button: str, down: bool) -> None:
        raise NotImplementedError

    def scroll(self, dy: int, dx: int) -> None:
        raise NotImplementedError

    def key(self, spec: KeySpec, down: bool) -> None:
        raise NotImplementedError

    def char(self, ch: str, down: bool) -> None:
        raise NotImplementedError

    # -- queries
    def cursor_pos(self) -> tuple[int, int]:
        raise NotImplementedError

    def monitors(self) -> list[Monitor]:
        raise NotImplementedError

    def foreground_window(self) -> WindowInfo | None:
        raise NotImplementedError

    def list_windows(self) -> list[WindowInfo]:
        raise NotImplementedError

    def window_info(self, hwnd: int) -> WindowInfo | None:
        raise NotImplementedError

    def modifier_down(self, name: str) -> bool | None:
        """Is this modifier ("ctrl", "shift", "alt", "win") physically down right now? None when unknown."""
        return None

    def activate_window(self, hwnd: int) -> bool:
        """Bring a window the user chose to the front (a plain request: Windows may refuse). True when it is in front."""
        return False

    def capture_window(self, hwnd: int) -> tuple[int, int, bytes] | None:
        """A picture of the window for a picker: (width, height, BGRA pixels), or None when it cannot be drawn."""
        return None

    def window_at(self, x: int, y: int) -> WindowInfo | None:
        raise NotImplementedError

    def session_locked(self) -> bool:
        raise NotImplementedError

    def is_sensitive_context(self) -> bool:
        raise NotImplementedError

    # -- housekeeping
    def timer_resolution(self, fine: bool) -> None:  # noqa: B027 - optional hook
        """Ask for a finer system timer while an automation runs (no-op by default)."""

    def window_exists(self, hwnd: int) -> bool:
        return self.window_info(hwnd) is not None

    def process_windows(self, process: str) -> list[WindowInfo]:
        wanted = process.lower()
        return [w for w in self.list_windows() if w.process.lower() == wanted]


class FakeBackend(Backend):
    """In-memory backend: records every injection, tracks held inputs and lets tests script the desktop.

    ``windows`` is ordered from the topmost window down. ``hook`` is called after each injection with the call
    tuple, which lets a test change the foreground window or fail at a precise moment. ``fail_after`` makes the
    n-th injection and the following ones raise InputError.
    """

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.held_keys: set[str] = set()
        self.held_buttons: set[str] = set()
        self.cursor = (0, 0)
        self.monitor_list = [Monitor(0, 0, 1920, 1080)]
        self.windows: list[WindowInfo] = []
        self.foreground: int | None = None
        self.locked = False
        self.sensitive = False
        self.fail_after: int | None = None
        self.hook: Callable[[tuple], None] | None = None
        self.log: deque[str] = deque(maxlen=500)
        self.injections = 0
        self._lock = threading.Lock()

    # -- scripting helpers
    def add_window(
        self, hwnd: int, title: str, process: str = "app.exe", rect=(100, 100, 900, 700), **kw
    ) -> WindowInfo:
        info = WindowInfo(hwnd, kw.pop("owner", hwnd), kw.pop("pid", hwnd), process, title, rect, rect[:2], **kw)
        with self._lock:
            self.windows.insert(0, info)
        return info

    def remove_window(self, hwnd: int) -> None:
        with self._lock:
            self.windows = [w for w in self.windows if w.hwnd != hwnd]
            if self.foreground == hwnd:
                self.foreground = None

    def focus(self, hwnd: int | None) -> None:
        self.foreground = hwnd

    def activate_window(self, hwnd: int) -> bool:
        self.foreground = hwnd
        return True

    # -- recording
    def _record(self, call: tuple) -> None:
        with self._lock:
            if self.fail_after is not None and self.injections >= self.fail_after:
                raise InputError("injected failure")
            self.injections += 1
            self.calls.append(call)
            self.log.append(" ".join(str(part) for part in call))
        if self.hook:
            self.hook(call)

    def move_mouse(self, x: int, y: int) -> None:
        self._record(("move", x, y))
        self.cursor = (x, y)

    def mouse_button(self, button: str, down: bool) -> None:
        self._record(("button", button, down))
        (self.held_buttons.add if down else self.held_buttons.discard)(button)

    def scroll(self, dy: int, dx: int) -> None:
        self._record(("scroll", dy, dx))

    def key(self, spec: KeySpec, down: bool) -> None:
        self._record(("key", spec.name, down))
        (self.held_keys.add if down else self.held_keys.discard)(spec.name)

    def char(self, ch: str, down: bool) -> None:
        self._record(("char", ch, down))

    # -- derived views for assertions
    def clicks(self, button: str = "left") -> int:
        """Completed presses: a release of ``button`` that follows its press."""
        count, down = 0, False
        for c in list(self.calls):
            if c[0] == "button" and c[1] == button:
                if c[2]:
                    down = True
                elif down:
                    count, down = count + 1, False
        return count

    def typed(self) -> str:
        return "".join(c[1] for c in self.calls if c[0] == "char" and c[2])

    # -- queries
    def cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def monitors(self) -> list[Monitor]:
        return list(self.monitor_list)

    def foreground_window(self) -> WindowInfo | None:
        return self.window_info(self.foreground) if self.foreground is not None else None

    def list_windows(self) -> list[WindowInfo]:
        with self._lock:
            return list(self.windows)

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return next((w for w in self.list_windows() if w.hwnd == hwnd), None)

    def window_at(self, x: int, y: int) -> WindowInfo | None:
        for w in self.list_windows():
            left, top, right, bottom = w.rect
            if left <= x < right and top <= y < bottom:
                return w
        return None

    def session_locked(self) -> bool:
        return self.locked

    def is_sensitive_context(self) -> bool:
        return self.sensitive


@dataclass(frozen=True)
class InputEvent:
    """A physical input event seen by the keyboard/mouse hook (never one injected by OctoTap itself)."""

    kind: str  # "key", "button", "move", "wheel"
    down: bool = False
    vk: int = 0
    button: str = ""
    x: int = 0
    y: int = 0
    dx: int = 0  # wheel notches
    dy: int = 0
    t: float = 0.0  # time.monotonic()
