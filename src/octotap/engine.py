"""The automation engine: one worker thread runs one macro at a time.

Design rules (see docs/architecture.md):
- One engine, one active run. An autoclicker is a macro with a single action.
- The run has its own *active clock* that stands still while paused, so durations, intervals and waits only
  count active time. Deadlines never catch up: a late action runs once, never as a burst.
- Every wait is interruptible (a condition variable, never a spin loop) and every wait also watches the target.
- Before each injection the foreground window (and, for mouse actions, the window under the pointer) must be
  the target. When it is not, inputs held by OctoTap are released and the run waits, keeping its progress.
- A *unit* is the smallest group of injections that must not be split by a pause (one click, one combo, one
  typed character). A unit interrupted by a pause is repeated from its start, a finished unit never is.
"""

from __future__ import annotations

import copy
import random
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from functools import partial

from . import coords, keys
from .backend import Backend, FakeBackend, InputError, WindowInfo
from .machine import ACTIVE_STATES, State, StateMachine
from .models import DEFAULT_LIMITS, END_TIME_FORMAT, Action, Limits, Macro, Position, Target, check_macro

STALL_S = 10.0  # a gap this long between two checks means the machine slept or froze: stop
SIM_LOG_LIMIT = 500


class StopReason(str, Enum):
    USER = "user"
    EMERGENCY = "emergency"
    CLICKS_REACHED = "clicks_reached"
    ACTIONS_REACHED = "actions_reached"
    CYCLES_REACHED = "cycles_reached"
    DURATION_REACHED = "duration_reached"
    END_TIME_REACHED = "end_time_reached"
    TRIGGER_RELEASED = "trigger_released"
    LIMIT_REACHED = "limit_reached"
    SYSTEM_SUSPENDED = "system_suspended"
    APP_CLOSING = "app_closing"
    # abnormal ends: the run finishes in the ERROR state
    TARGET_CLOSED = "target_closed"
    TARGET_NOT_FOUND = "target_not_found"
    OWN_WINDOW = "own_window"
    SESSION_LOCKED = "session_locked"
    INPUT_ERROR = "input_error"
    OFF_SCREEN = "off_screen"
    INTERNAL_ERROR = "internal_error"


ERROR_REASONS = frozenset(
    {
        StopReason.TARGET_CLOSED, StopReason.TARGET_NOT_FOUND, StopReason.OWN_WINDOW, StopReason.SESSION_LOCKED,
        StopReason.INPUT_ERROR, StopReason.OFF_SCREEN, StopReason.INTERNAL_ERROR,
    }
)  # fmt: skip


class EngineBusy(RuntimeError):
    """An automation is already active: only one may run at a time."""


class _Stop(Exception):
    def __init__(self, reason: StopReason, message: str = ""):
        super().__init__(message)
        self.reason, self.message = reason, message


class _Interrupted(Exception):
    """A pause cut a unit in two: it is repeated from its start."""


@dataclass
class Counters:
    actions: int = 0
    clicks: int = 0
    double_clicks: int = 0
    keys: int = 0
    cycles: int = 0


@dataclass(frozen=True)
class RunResult:
    state: State  # COMPLETED or ERROR
    reason: StopReason
    message: str
    counters: Counters
    elapsed_s: float  # active time only
    started_at: str
    ended_at: str
    macro_id: str
    macro_name: str
    kind: str
    origin: str
    dry_run: bool
    target: str
    target_process: str = ""


@dataclass(frozen=True)
class Snapshot:
    state: State
    macro_name: str = ""
    macro_id: str = ""
    origin: str = ""
    dry_run: bool = False
    target: str = ""
    counters: Counters = field(default_factory=Counters)
    elapsed_s: float = 0.0
    pause_reason: str = ""  # "manual", "focus_lost", "pointer_outside" while paused
    stop_reason: StopReason | None = None
    message: str = ""
    progress: float | None = None  # None: no finite stop condition
    rate: float = 0.0  # measured actions per second
    countdown_s: float = 0.0
    result: RunResult | None = None


def target_matches(target: Target, info: WindowInfo | None) -> bool:
    """Does ``info`` (typically the foreground window) satisfy the saved target? Used before scheduled starts."""
    if info is None:
        return False
    if target.mode == "active":
        return True
    if target.mode == "app":
        return info.process.lower() == target.process.lower()
    return (not target.title or target.title.lower() in info.title.lower()) and (
        not target.process or target.process.lower() == info.process.lower()
    )


@dataclass
class _Locked:
    mode: str  # "window" or "app"
    hwnd: int
    process: str


class Engine:
    """Runs macros on a backend. Public methods are thread-safe; callbacks run on the worker thread."""

    _stop_req: tuple[StopReason, str] | None
    _countdown_end: float | None

    def __init__(
        self,
        backend: Backend,
        *,
        limits: Limits = DEFAULT_LIMITS,
        poll_s: float = 0.05,
        rng: random.Random | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        on_state: Callable[[State, State], None] | None = None,
        on_finished: Callable[[RunResult], None] | None = None,
    ):
        self.backend = backend
        self.limits = limits
        self.poll_s = poll_s
        self._rng = rng or random.Random()
        self._mono = monotonic
        self._on_finished = on_finished
        self._machine = StateMachine(on_state)
        self._cv = threading.Condition()
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self._armed: Macro | None = None
        self._result: RunResult | None = None
        self._reset(None, False, "")

    # ------------------------------------------------------------------------------------------ public API

    @property
    def state(self) -> State:
        return self._machine.state

    @property
    def simulation_log(self) -> list[str]:
        sim = self._sim
        return list(sim.log) if sim is not None else []

    def arm(self, macro: Macro) -> None:
        """Wait for a trigger: the macro is validated now and started later by ``start()``."""
        with self._cv:
            if self.state in ACTIVE_STATES:
                raise EngineBusy("an automation is already active")
            check_macro(macro, self.limits)
            self._armed = copy.deepcopy(macro)
            self._machine.go(State.ARMED)

    def disarm(self) -> None:
        with self._cv:
            if self.state == State.ARMED:
                self._armed = None
                self._machine.go(State.IDLE)

    def start(
        self, macro: Macro | None = None, *, dry_run: bool = False, origin: str = "manual",
        countdown_ms: float | None = None,
    ) -> None:  # fmt: skip
        """Start a run (the armed macro when ``macro`` is None). Raises EngineBusy or ValidationError."""
        with self._cv:
            if self.state in ACTIVE_STATES:
                raise EngineBusy("an automation is already active")
            chosen = macro or self._armed
            if chosen is None:
                raise ValueError("nothing to start")
            plan = copy.deepcopy(chosen)
            check_macro(plan, self.limits)
            self._armed = None
            self._reset(plan, dry_run, origin)
            delay = plan.countdown_ms if countdown_ms is None else countdown_ms
            self._countdown_end = self._mono() + delay / 1000 if delay > 0 else None
            self._done.clear()
            self._machine.go(State.COUNTDOWN if delay > 0 else State.RUNNING)
            self._thread = threading.Thread(target=self._worker, name="octotap-engine", daemon=True)
            self._thread.start()

    def pause(self) -> bool:
        with self._cv:
            if self.state not in (State.RUNNING, State.PAUSED_FOCUS):
                return False
            self._manual = True
            self._cv.notify_all()
            return True

    def resume(self) -> bool:
        with self._cv:
            if self.state != State.PAUSED_MANUAL:
                return False
            self._manual = False
            self._cv.notify_all()
            return True

    def stop(self, reason: StopReason = StopReason.USER, message: str = "") -> bool:
        """Ask the run to end (it releases held inputs first). Disarms when only armed."""
        with self._cv:
            state = self.state
            if state == State.ARMED:
                self._armed = None
                self._machine.go(State.IDLE)
                return True
            if state not in ACTIVE_STATES or state == State.STOPPING:
                return False
            if self._stop_req is None:
                self._stop_req = (reason, message)
            self._cv.notify_all()
            return True

    def emergency_stop(self) -> bool:
        return self.stop(StopReason.EMERGENCY)

    def trigger_released(self) -> None:
        """The hold-trigger key was released: ends the run when it was started to last only that long."""
        if self._release_stop:
            self.stop(StopReason.TRIGGER_RELEASED)

    def acknowledge(self) -> None:
        """Return to IDLE after a finished run has been shown to the user."""
        with self._cv:
            if self.state in (State.COMPLETED, State.ERROR):
                self._machine.go(State.IDLE)

    def wait(self, timeout: float | None = None) -> RunResult | None:
        """Block until the current run is over; returns its result (None on timeout)."""
        if not self._done.wait(timeout):
            return None
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
        return self._result

    def wait_for_state(self, state: State, timeout: float = 2.0) -> bool:
        end = self._mono() + timeout
        while self._mono() < end:
            if self.state == state:
                return True
            time.sleep(0.002)
        return self.state == state

    def shutdown(self, timeout: float = 3.0) -> None:
        """Stop everything for good (application closing): held inputs are released before returning."""
        self.disarm()
        if self.stop(StopReason.APP_CLOSING):
            self.wait(timeout)

    def snapshot(self) -> Snapshot:
        with self._cv:
            state = self.state
            macro = self._macro
            if macro is None:
                return Snapshot(state, result=self._result)
            c = copy.copy(self._counters)
            active = self._active()
            countdown = (
                max(0.0, self._countdown_end - self._mono())
                if state == State.COUNTDOWN and self._countdown_end
                else 0.0
            )
            finished = state in (State.COMPLETED, State.ERROR)
            stamps = [t for t in self._stamps if self._mono() - t <= 5.0]
            rate = (len(stamps) - 1) / (stamps[-1] - stamps[0]) if len(stamps) >= 2 and stamps[-1] > stamps[0] else 0.0
            return Snapshot(
                state, macro.name, macro.id, self._origin, self._dry, self._target_label, c, active,
                self._pause_reason if state in (State.PAUSED_MANUAL, State.PAUSED_FOCUS) else "",
                self._result.reason if self._result and finished else None,
                self._message if finished else "",
                self._progress(macro, c, active), rate, countdown,
                self._result if finished else None,
            )  # fmt: skip

    # ------------------------------------------------------------------------------------------ run state

    def _reset(self, macro: Macro | None, dry: bool, origin: str) -> None:
        self._macro = macro
        self._dry = dry
        self._origin = origin
        self._sim: FakeBackend | None = None
        self._b: Backend = self.backend
        self._counters = Counters()
        self._t0: float | None = None
        self._paused_total = 0.0
        self._pause_since: float | None = None
        self._manual = False
        self._stop_req = None
        self._target: _Locked | None = None
        self._target_label = ""
        self._held: set[tuple[str, str]] = set()
        self._intended: list[tuple[str, str]] = []
        self._due: float | None = None
        self._action_t0 = 0.0
        self._indexes: dict[tuple[int, str], int] = {}
        self._unit_dirty = False
        self._pause_reason = ""
        self._message = ""
        self._stamps: deque[float] = deque(maxlen=50)
        self._countdown_end = None
        self._end_mono: float | None = None
        self._started_at = ""
        self._last_check = self._mono()
        self._release_stop = bool(macro and (macro.stop.until_release or macro.trigger.kind == "hold"))
        self._result = None if macro is not None else self._result

    def _active(self) -> float:
        """Seconds of active run time: frozen while paused, zero before the run proper starts."""
        if self._t0 is None:
            return 0.0
        now = self._pause_since if self._pause_since is not None else self._mono()
        return now - self._t0 - self._paused_total

    @staticmethod
    def _progress(m: Macro, c: Counters, active: float) -> float | None:
        s = m.stop
        parts = []
        if s.max_clicks:
            parts.append(c.clicks / s.max_clicks)
        if s.max_actions:
            parts.append(c.actions / s.max_actions)
        if s.max_cycles:
            parts.append((c.actions / len(m.actions)) / s.max_cycles)
        if s.max_duration_ms:
            parts.append(active * 1000 / s.max_duration_ms)
        return min(1.0, max(parts)) if parts else None

    # ------------------------------------------------------------------------------------------ worker

    def _worker(self) -> None:
        reason, message = StopReason.USER, ""
        try:
            self._setup()
            self._run()
        except _Stop as stop:
            reason, message = stop.reason, stop.message
        except InputError as error:
            reason, message = StopReason.INPUT_ERROR, str(error)
        except Exception as error:  # noqa: BLE001 - the worker must always finish cleanly
            reason, message = StopReason.INTERNAL_ERROR, f"{type(error).__name__}: {error}"
        finally:
            self._finish(reason, message)

    def _setup(self) -> None:
        macro = self._macro
        assert macro is not None
        self._started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        if self._dry:
            self._sim = FakeBackend()
            self._sim.cursor = self.backend.cursor_pos()
            try:
                self._sim.monitor_list = self.backend.monitors()
            except Exception:  # noqa: BLE001 - a simulation must not depend on the desktop
                pass
            self._sim.log = deque(maxlen=SIM_LOG_LIMIT)
            self._b = self._sim
        self._b.timer_resolution(True)
        if self.state == State.COUNTDOWN:
            self._countdown()
        self._lock_target(macro)
        self._t0 = self._mono()
        self._last_check = self._t0
        if macro.stop.end_time:
            remaining = (datetime.strptime(macro.stop.end_time, END_TIME_FORMAT) - datetime.now()).total_seconds()
            self._end_mono = self._t0 + remaining
        if self.state == State.COUNTDOWN:
            self._machine.go(State.RUNNING)

    def _countdown(self) -> None:
        assert self._countdown_end is not None
        while True:
            self._raise_if_stop()
            remaining = self._countdown_end - self._mono()
            if remaining <= 0:
                return
            with self._cv:
                if self._stop_req is None:
                    self._cv.wait(min(remaining, self.poll_s))

    def _lock_target(self, macro: Macro) -> None:
        self._raise_if_stop()
        if self._dry:
            self._target_label = "(simulation)"
            return
        t, b = macro.target, self._b
        if t.mode == "active":
            fg = b.foreground_window()
            if fg is None:
                raise _Stop(StopReason.TARGET_NOT_FOUND, "no active window to target")
            if fg.own:  # the clicks would land on OctoTap itself, e.g. on its own Stop button
                raise _Stop(StopReason.OWN_WINDOW, "the active window is OctoTap")
            self._target, self._target_label = _Locked("window", fg.hwnd, fg.process), fg.label
        elif t.mode == "window":
            wanted = [w for w in b.list_windows() if target_matches(t, w)]
            fg = b.foreground_window()
            pick = next((w for w in wanted if fg and w.hwnd == fg.hwnd), wanted[0] if wanted else None)
            if pick is None:
                raise _Stop(StopReason.TARGET_NOT_FOUND, f"no window matches {t.title or t.process!r}")
            self._target, self._target_label = _Locked("window", pick.hwnd, pick.process), pick.label
        else:
            if not b.process_windows(t.process):
                raise _Stop(StopReason.TARGET_NOT_FOUND, f"no window of {t.process!r}")
            self._target, self._target_label = _Locked("app", 0, t.process), t.process

    def _run(self) -> None:
        macro = self._macro
        assert macro is not None
        total = len(macro.actions)
        while True:
            for index, action in enumerate(macro.actions):
                self._check_limits()
                self._action_t0 = self._active()
                self._run_action(action, index)
                self._counters.actions += 1
                self._stamps.append(self._mono())
                last = index == total - 1
                if last:
                    self._counters.cycles += 1
                self._check_limits()  # before any trailing wait: the count is exact, nothing overshoots
                self._pace(macro.interval.pick_ms(self._rng))
                if last and macro.cycle_delay_ms > 0:
                    self._delay(macro.cycle_delay_ms)

    def _finish(self, reason: StopReason, message: str) -> None:
        errors = 0
        try:
            self._machine.go(State.STOPPING)
            errors = self._release_all()
        finally:
            try:
                self._b.timer_resolution(False)
            except Exception:  # noqa: BLE001, S110
                pass
        if errors:
            message = (message + " " if message else "") + f"{errors} input(s) could not be released."
        failed = reason in ERROR_REASONS or errors > 0
        macro = self._macro
        assert macro is not None
        elapsed = self._active() if self._t0 is not None else 0.0
        result = RunResult(
            State.ERROR if failed else State.COMPLETED, reason, message, copy.copy(self._counters), elapsed,
            self._started_at or datetime.now().astimezone().isoformat(timespec="seconds"),
            datetime.now().astimezone().isoformat(timespec="seconds"), macro.id, macro.name, macro.kind,
            self._origin, self._dry, self._target_label, self._target.process if self._target else "",
        )  # fmt: skip
        self._result, self._message = result, message
        self._pause_reason = ""
        self._machine.go(result.state)
        self._done.set()
        if self._on_finished:
            try:
                self._on_finished(result)
            except Exception:  # noqa: BLE001, S110 - a failing listener must not break the engine
                pass

    # ------------------------------------------------------------------------------------------ stop and time

    def _raise_if_stop(self) -> None:
        req = self._stop_req
        if req is not None:
            raise _Stop(*req)

    def _check_limits(self) -> None:
        s = self._macro.stop  # type: ignore[union-attr]
        c = self._counters
        if s.max_clicks and c.clicks >= s.max_clicks:
            raise _Stop(StopReason.CLICKS_REACHED)
        if s.max_actions and c.actions >= s.max_actions:
            raise _Stop(StopReason.ACTIONS_REACHED)
        if s.max_cycles and c.cycles >= s.max_cycles:
            raise _Stop(StopReason.CYCLES_REACHED)
        self._check_time_limits()

    def _time_to_limit(self) -> float:
        s = self._macro.stop  # type: ignore[union-attr]
        left = [self.limits.max_run_hours * 3600 - self._active()]
        if s.max_duration_ms:
            left.append(s.max_duration_ms / 1000 - self._active())
        if self._end_mono is not None:
            left.append(self._end_mono - self._mono())
        return max(0.0, min(left))

    def _check_time_limits(self) -> None:
        s = self._macro.stop  # type: ignore[union-attr]
        if self._active() >= self.limits.max_run_hours * 3600:
            raise _Stop(StopReason.LIMIT_REACHED, "maximum run length reached")
        if s.max_duration_ms and self._active() * 1000 >= s.max_duration_ms:
            raise _Stop(StopReason.DURATION_REACHED)
        if self._end_mono is not None and self._mono() >= self._end_mono:
            raise _Stop(StopReason.END_TIME_REACHED)

    # ------------------------------------------------------------------------------------------ waiting

    def _wait_until(self, deadline: float) -> None:
        """Sleep until the active clock reaches ``deadline``; pauses freeze it, a stop interrupts it."""
        while True:
            if self._suspend_until_ok() and self._unit_dirty:
                raise _Interrupted
            remaining = deadline - self._active()
            if remaining <= 0:
                return
            timeout = max(min(remaining, self.poll_s, self._time_to_limit()), 0.0005)
            with self._cv:
                if self._stop_req is None and not self._manual:
                    self._cv.wait(timeout)

    def _delay(self, ms: float) -> None:
        if ms > 0:
            self._wait_until(self._active() + ms / 1000)
            self._due = None

    def _pace(self, ms: float) -> None:
        """Wait for the next action. The timeline is fixed-rate (no drift) and never catches up in a burst."""
        ms = max(ms, self.limits.min_interval_ms)
        base = self._due if self._due is not None else self._action_t0
        due = max(base + ms / 1000, self._active())
        self._due = due
        self._wait_until(due)

    # ------------------------------------------------------------------------------------------ focus gate

    def _matches(self, info: WindowInfo) -> bool:
        t = self._target
        if t is None:
            return True
        if t.mode == "window":
            return info.hwnd == t.hwnd or info.owner == t.hwnd
        return info.process.lower() == t.process.lower()

    def _target_alive(self, fg: WindowInfo | None) -> bool:
        t = self._target
        if t is None:
            return True
        if fg is not None and self._matches(fg):
            return True
        if t.mode == "window":
            return self._b.window_exists(t.hwnd)
        return bool(self._b.process_windows(t.process))

    def _focus_problem(self, fg: WindowInfo | None) -> str | None:
        if self._dry or self._target is None:
            return None
        return None if fg is not None and self._matches(fg) else "focus_lost"

    def _suspend_until_ok(self, pointer: Callable[[], str | None] | None = None) -> bool:
        """Block while the run must not inject (manual pause, focus lost, pointer off target).

        Raises _Stop when the run has to end (stop request, target closed, locked session, sleep). Returns True
        when it had to wait, so that the caller can tell that time passed.
        """
        paused = False
        while True:
            self._raise_if_stop()
            now = self._mono()
            if now - self._last_check > STALL_S:
                raise _Stop(StopReason.SYSTEM_SUSPENDED, "the computer was suspended or stalled")
            self._last_check = now
            fg = None if self._dry or self._target is None else self._b.foreground_window()  # one read per pass
            if not self._dry:
                if self._b.session_locked():
                    raise _Stop(StopReason.SESSION_LOCKED, "the session is locked")
                if not self._target_alive(fg):
                    raise _Stop(StopReason.TARGET_CLOSED, "the target window was closed")
            self._check_time_limits()
            reason = (
                "manual"
                if self._manual
                else (self._focus_problem(fg) or (pointer() if pointer and not self._dry else None))
            )
            if reason is None:
                break
            if not paused:
                paused = True
                self._pause_since = self._mono()
                self._release_all()
            self._pause_reason = reason
            self._machine.go(State.PAUSED_MANUAL if self._manual else State.PAUSED_FOCUS)
            with self._cv:
                if self._stop_req is None and (self._manual or reason != "manual"):
                    self._cv.wait(self.poll_s)
        if paused:
            assert self._pause_since is not None
            self._paused_total += self._mono() - self._pause_since
            self._pause_since = None
            self._last_check = self._mono()
            self._pause_reason = ""
            self._machine.go(State.RUNNING)
            for kind, name in self._intended:  # held on purpose by the macro: hold them again
                self._held.add((kind, name))  # tracked first, so that a later stop releases them
                self._send(kind, name, True)
            self._due = None
        return paused

    def _gate(self, pointer: Callable[[], str | None] | None, mid: bool) -> None:
        if self._suspend_until_ok(pointer) and mid:
            raise _Interrupted

    def _pointer_check(self, points: Callable[[], list[tuple[int, int]]]) -> Callable[[], str | None]:
        def check() -> str | None:
            for x, y in points():
                info = self._b.window_at(x, y)
                if info is None or not self._matches(info):
                    return "pointer_outside"
            return None

        return check

    # ------------------------------------------------------------------------------------------ low level

    def _send(self, kind: str, name: str, down: bool) -> None:
        b = self._b
        if kind == "b":
            b.mouse_button(name, down)
        elif kind == "k":
            b.key(keys.resolve_key(name), down)
        else:
            b.char(name, down)

    def _press(self, kind: str, name: str, down: bool, *, intended: bool = False) -> None:
        item = (kind, name)
        if down:
            self._held.add(item)  # recorded first: a failed injection may still have pressed it
            self._send(kind, name, True)
            if intended and item not in self._intended:
                self._intended.append(item)
        else:
            self._send(kind, name, False)
            self._held.discard(item)
            if item in self._intended:
                self._intended.remove(item)

    def _release_all(self) -> int:
        """Release what OctoTap holds (never physical keys of the user). Returns the number of failures."""
        failures = 0
        for kind, name in sorted(self._held, reverse=True):
            try:
                self._send(kind, name, False)
            except Exception:  # noqa: BLE001 - keep releasing the others
                failures += 1
        self._held.clear()
        return failures

    def _key(self, name: str, down: bool, *, intended: bool = False) -> None:
        spec = keys.resolve_key(name)
        if spec.vk is None:
            self._press("c", spec.char or name, down, intended=intended)
        else:
            self._press("k", spec.name, down, intended=intended)

    def _move(self, point: tuple[int, int]) -> None:
        if not coords.on_screen(*point, self._b.monitors()):
            raise _Stop(StopReason.OFF_SCREEN, f"point {point} is outside every screen")
        self._b.move_mouse(*point)

    def _count(self, **amounts: int) -> None:
        for name, value in amounts.items():
            setattr(self._counters, name, getattr(self._counters, name) + value)

    # ------------------------------------------------------------------------------------------ actions

    def _origin_xy(self) -> tuple[int, int] | None:
        t = self._target
        if t is None:
            return None
        info = self._b.window_info(t.hwnd) if t.mode == "window" else self._b.foreground_window()
        if info is None:
            raise _Stop(StopReason.TARGET_CLOSED, "the target window was closed")
        return info.client_origin

    def _next_index(self, action_index: int, role: str) -> int:
        key = (action_index, role)
        self._indexes[key] = self._indexes.get(key, -1) + 1
        return self._indexes[key]

    def _point(self, pos: Position, index: int) -> tuple[int, int] | None:
        """Concrete point of ``pos`` (None: the pointer stays where it is)."""
        if pos.mode == "current":
            return None
        return coords.resolve_point(
            pos, origin=self._origin_xy() if pos.relative else None, cursor=self._b.cursor_pos(),
            rng=self._rng, index=index,
        )  # fmt: skip

    def _run_unit(
        self, make: Callable[[], tuple[list[tuple[Callable[[], None], bool]], Callable[[], str | None] | None]]
    ) -> None:
        """Run one unit: ``make`` returns (ops, pointer check); ops are (callable, gated) pairs."""
        while True:
            ops, pointer = make()
            self._unit_dirty = False
            try:
                for fn, gated in ops:
                    if gated:
                        self._gate(pointer, mid=self._unit_dirty)
                    fn()
                    self._unit_dirty = True
                self._unit_dirty = False
                return
            except _Interrupted:
                continue

    def _run_action(self, a: Action, index: int) -> None:
        self._delay(a.delay_before_ms)
        getattr(self, f"_do_{a.kind}")(a, index)
        self._delay(a.delay_after_ms)

    def _mouse_unit(self, pos: Position, index: int, body: list[tuple[Callable[[], None], bool]]):
        """Unit factory for actions that act where the pointer is: move first when a position is given."""
        n = self._next_index(index, "at")

        def make():
            point = self._point(pos, n)
            ops: list[tuple[Callable[[], None], bool]] = []
            if point is not None:
                ops.append((lambda: self._move(point), True))
            ops += body
            return ops, self._pointer_check(lambda: [point] if point else [self._b.cursor_pos()])

        return make

    def _remaining_clicks(self) -> int | None:
        limit = self._macro.stop.max_clicks  # type: ignore[union-attr]
        return None if not limit else limit - self._counters.clicks

    def _do_mouse_click(self, a: Action, index: int) -> None:
        remaining = self._remaining_clicks()
        n = a.clicks if remaining is None else min(a.clicks, remaining)  # exact count: never one click too many
        body: list[tuple[Callable[[], None], bool]] = []
        for _ in range(n):
            body.append((lambda: self._press("b", a.button, True), False))
            if a.hold_ms > 0:
                body.append((lambda: self._wait_until(self._active() + a.hold_ms / 1000), False))
            body.append((lambda: self._press("b", a.button, False), False))
        body.append((lambda: self._count(clicks=n, double_clicks=1 if n == 2 else 0), False))
        self._run_unit(self._mouse_unit(a.position, index, self._gated_first(body)))

    @staticmethod
    def _gated_first(body: list[tuple[Callable[[], None], bool]]) -> list[tuple[Callable[[], None], bool]]:
        """Gate the first op of a unit (when no move precedes it); the others finish what it started."""
        return [(body[0][0], True), *body[1:]] if body else body

    def _do_mouse_down(self, a: Action, index: int) -> None:
        body = [(lambda: self._press("b", a.button, True, intended=True), True)]
        self._run_unit(self._mouse_unit(a.position, index, body))

    def _do_mouse_up(self, a: Action, index: int) -> None:
        body = [(lambda: self._press("b", a.button, False), False)]
        self._run_unit(self._mouse_unit(a.position, index, body))

    def _do_scroll(self, a: Action, index: int) -> None:
        body = [(lambda: self._b.scroll(a.dy, a.dx), True)]
        self._run_unit(self._mouse_unit(a.position, index, body))

    def _do_mouse_move(self, a: Action, index: int) -> None:
        n = self._next_index(index, "at")

        def make():
            if a.relative:
                cx, cy = self._b.cursor_pos()
                left, top, right, bottom = coords.virtual_screen(self._b.monitors())
                point = (min(max(cx + a.dx, left), right - 1), min(max(cy + a.dy, top), bottom - 1))
            else:
                point = self._point(a.position, n) or self._b.cursor_pos()
            return [(lambda: self._move(point), True)], None

        self._run_unit(make)

    def _do_mouse_drag(self, a: Action, index: int) -> None:
        n_start = self._next_index(index, "from")
        n_end = self._next_index(index, "to")
        assert a.to_position is not None

        def make():
            start = self._point(a.position, n_start) or self._b.cursor_pos()
            assert a.to_position is not None
            end = self._point(a.to_position, n_end)
            assert end is not None
            steps = max(1, int(a.duration_ms / 16))
            step_s = a.duration_ms / 1000 / steps
            ops: list[tuple[Callable[[], None], bool]] = [
                (lambda: self._move(start), True),
                (lambda: self._press("b", a.button, True), True),
            ]
            for point in coords.path_points(start, end, steps):
                ops.append((lambda p=point: self._move_step(p, step_s), True))  # type: ignore[misc]
            ops.append((lambda: self._press("b", a.button, False), False))
            return ops, self._pointer_check(lambda: [start, end])

        self._run_unit(make)

    def _move_step(self, point: tuple[int, int], step_s: float) -> None:
        self._move(point)
        if step_s > 0:
            self._wait_until(self._active() + step_s)

    def _do_wait(self, a: Action, index: int) -> None:
        self._wait_until(self._active() + a.duration_ms / 1000)
        self._due = None

    def _tap(self, name: str, hold_ms: float, *, text: bool = False) -> list[tuple[Callable[[], None], bool]]:
        """Press and release one key; ``text`` types the character itself (Unicode), whatever the layout."""

        def act(down: bool) -> None:
            if text:
                self._press("c", name, down)
            else:
                self._key(name, down)

        ops: list[tuple[Callable[[], None], bool]] = [(lambda: act(True), True)]
        if hold_ms > 0:
            ops.append((lambda: self._wait_until(self._active() + hold_ms / 1000), False))
        ops.append((lambda: act(False), False))
        return ops

    def _units_with_gaps(self, groups: list[list[tuple[Callable[[], None], bool]]], gap_ms: float) -> None:
        for i, ops in enumerate(groups):
            self._run_unit(lambda ops=ops: (ops, None))  # type: ignore[misc]
            if gap_ms > 0 and i < len(groups) - 1:
                self._wait_until(self._active() + gap_ms / 1000)

    def _do_key_press(self, a: Action, index: int) -> None:
        groups = [self._tap(a.key, a.hold_ms) + [(lambda: self._count(keys=1), False)] for _ in range(a.count)]
        self._units_with_gaps(groups, a.gap_ms)

    def _do_key_down(self, a: Action, index: int) -> None:
        self._run_unit(lambda: ([(lambda: self._key(a.key, True, intended=True), True)], None))

    def _do_key_up(self, a: Action, index: int) -> None:
        self._run_unit(lambda: ([(lambda: self._key(a.key, False), False)], None))

    def _do_key_combo(self, a: Action, index: int) -> None:
        names = list(a.keys)
        ops: list[tuple[Callable[[], None], bool]] = [(lambda: self._key(names[0], True), True)]
        ops += [(partial(self._key, k, True), False) for k in names[1:]]
        if a.hold_ms > 0:
            ops.append((lambda: self._wait_until(self._active() + a.hold_ms / 1000), False))
        ops += [(partial(self._key, k, False), False) for k in reversed(names)]
        ops.append((lambda: self._count(keys=1), False))
        self._run_unit(lambda: (ops, None))

    def _do_key_sequence(self, a: Action, index: int) -> None:
        groups = [self._tap(k, a.hold_ms) + [(lambda: self._count(keys=1), False)] for k in a.keys]
        self._units_with_gaps(groups, a.gap_ms)

    def _do_type_text(self, a: Action, index: int) -> None:
        groups = []
        for ch in a.text:
            if ch in "\r":
                continue
            special = {"\n": "enter", "\t": "tab"}.get(ch)
            tap = self._tap(special, 0) if special else self._tap(ch, 0, text=True)
            groups.append(tap + [(lambda: self._count(keys=1), False)])
        self._units_with_gaps(groups, a.gap_ms)
