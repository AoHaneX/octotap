"""Macro recording: turns physical input events into editable actions. Pure logic, no Windows call.

Recording only ever happens between ``start()`` and ``stop()``/``cancel()`` (an explicit user session). The
conversion keeps clicks, keys and combos readable: a press and release become one action, two quick clicks
become a double-click, mouse movement is simplified (Ramer-Douglas-Peucker) and the control hotkeys never end up
in the macro.
"""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass

from . import keys
from .backend import InputEvent
from .coords import distance
from .models import Action, Position

SENSITIVE_WORDS = (
    "password", "mot de passe", "passphrase", "passwd", "sign in", "log in", "login", "connexion", "identifiant",
    "credential", "code pin", "pin code", "authenticat", "authentifi", "2fa", "one-time", "keepass", "bitwarden",
    "1password", "lastpass", "coffre", "secret",
)  # fmt: skip
MAX_EVENTS = 200_000


def looks_sensitive(title: str) -> bool:
    """True when a window title suggests that credentials are being typed (best effort, not a guarantee)."""
    lowered = title.lower()
    return any(word in lowered for word in SENSITIVE_WORDS)


@dataclass
class RecorderOptions:
    clicks: bool = True
    keys: bool = True
    moves: bool = False
    scrolls: bool = True
    delays: bool = True
    move_epsilon_px: float = 3.0  # moves closer than this to the straight line between kept points are dropped
    move_min_ms: float = 30.0
    min_delay_ms: float = 10.0
    double_click_ms: float = 500.0
    drag_px: float = 6.0
    hold_ms: float = 400.0  # a key or button held longer than this keeps its hold time
    scroll_merge_ms: float = 300.0


def simplify_path(points: list[tuple[float, int, int]], epsilon: float) -> list[tuple[float, int, int]]:
    """Ramer-Douglas-Peucker on (t, x, y) points; the first and last points are always kept."""
    if len(points) < 3:
        return list(points)
    (_, x1, y1), (_, x2, y2) = points[0], points[-1]
    span = distance((x1, y1), (x2, y2))
    best, best_index = -1.0, 0
    for i in range(1, len(points) - 1):
        _, x, y = points[i]
        d = distance((x, y), (x1, y1)) if span == 0 else abs((x2 - x1) * (y1 - y) - (x1 - x) * (y2 - y1)) / span
        if d > best:
            best, best_index = d, i
    if best <= epsilon:
        return [points[0], points[-1]]
    return simplify_path(points[: best_index + 1], epsilon)[:-1] + simplify_path(points[best_index:], epsilon)


class Recorder:
    """Collects events between start() and stop(); ``stop()`` returns the actions."""

    def __init__(
        self, options: RecorderOptions | None = None, ignored_vks: set[int] | None = None, clock=time.monotonic
    ):
        self.options = options or RecorderOptions()
        self.ignored_vks = set(ignored_vks or ())
        self._clock = clock
        self.state = "idle"  # idle, recording, paused
        self._events: list[InputEvent] = []
        self._paused_total = 0.0
        self._paused_at = 0.0
        self.skipped_sensitive = 0
        self.truncated = False

    def start(self) -> None:
        self._events, self._paused_total, self.skipped_sensitive, self.truncated = [], 0.0, 0, False
        self.state = "recording"

    def pause(self) -> None:
        if self.state == "recording":
            self.state, self._paused_at = "paused", self._clock()

    def resume(self) -> None:
        if self.state == "paused":
            self._paused_total += self._clock() - self._paused_at
            self.state = "recording"

    def cancel(self) -> None:
        self._events, self.state = [], "idle"

    def stop(self) -> list[Action]:
        if self.state == "paused":
            self.resume()
        events, self._events, self.state = self._events, [], "idle"
        return events_to_actions(events, self.options)

    @property
    def event_count(self) -> int:
        return len(self._events)

    def feed(self, event: InputEvent, *, sensitive: bool = False) -> None:
        """Offer one physical event; ignored unless a recording is running."""
        if self.state != "recording":
            return
        if event.kind == "key":
            if event.vk in self.ignored_vks:
                return
            if sensitive:
                self.skipped_sensitive += 1
                return
        if len(self._events) >= MAX_EVENTS:
            self.truncated = True
            return
        self._events.append(dataclasses.replace(event, t=event.t - self._paused_total))


def events_to_actions(events: list[InputEvent], opt: RecorderOptions) -> list[Action]:
    timed: list[tuple[float, float, Action]] = []  # (start, end, action)
    mods: list[str] = []
    mod_since: dict[str, float] = {}
    key_down: dict[str, tuple[float, tuple[str, ...]]] = {}
    button_down: dict[str, InputEvent] = {}
    moves: list[tuple[float, int, int]] = []

    def flush_moves() -> None:
        if opt.moves and moves:
            sparse = [moves[0]]
            for item in moves[1:]:
                if (item[0] - sparse[-1][0]) * 1000 >= opt.move_min_ms:
                    sparse.append(item)
            if sparse[-1] != moves[-1]:
                sparse.append(moves[-1])
            for t, x, y in simplify_path(sparse, opt.move_epsilon_px):
                timed.append((t, t, Action("mouse_move", position=Position("points", [(x, y)]))))
        moves.clear()

    for ev in events:
        if ev.kind == "move":
            moves.append((ev.t, ev.x, ev.y))
            continue
        flush_moves()
        if ev.kind == "key" and opt.keys:
            name = keys.key_name_of_vk(ev.vk)
            if name is None:
                continue
            if name in keys.MODIFIER_NAMES:
                if ev.down and name not in mods:
                    mods.append(name)
                    mod_since[name] = ev.t
                elif not ev.down and name in mods:
                    mods.remove(name)
            elif ev.down:
                key_down.setdefault(name, (ev.t, tuple(mods)))  # auto-repeat keeps the first press
            elif name in key_down:
                t0, held = key_down.pop(name)
                if held:
                    t0 = min([t0, *(mod_since.get(m, t0) for m in held)])  # the combo starts with its first modifier
                    action = Action("key_combo", keys=[*held, name])
                elif (ev.t - t0) * 1000 > opt.hold_ms:
                    timed.append((t0, t0, Action("key_down", key=name)))
                    action = Action("key_up", key=name)
                    timed.append((ev.t, ev.t, action))
                    continue
                else:
                    action = Action("key_press", key=name)
                timed.append((t0, ev.t, action))
        elif ev.kind == "button" and opt.clicks:
            if ev.down:
                button_down[ev.button] = ev
            elif ev.button in button_down:
                down = button_down.pop(ev.button)
                start, end = (down.x, down.y), (ev.x, ev.y)
                held_ms = (ev.t - down.t) * 1000
                if distance(start, end) >= opt.drag_px:
                    action = Action(
                        "mouse_drag", button=ev.button, position=Position("points", [start]),
                        to_position=Position("points", [end]), duration_ms=min(round(held_ms), 10_000),
                    )  # fmt: skip
                    timed.append((down.t, ev.t, action))
                    continue
                previous = timed[-1] if timed else None
                if (
                    previous and previous[2].kind == "mouse_click" and previous[2].clicks == 1
                    and previous[2].button == ev.button and previous[2].hold_ms == 0 and held_ms <= opt.hold_ms
                    and (down.t - previous[1]) * 1000 <= opt.double_click_ms
                    and distance(previous[2].position.points[0], start) < opt.drag_px
                ):  # fmt: skip
                    previous[2].clicks = 2
                    timed[-1] = (previous[0], ev.t, previous[2])
                    continue
                hold = round(held_ms) if held_ms > opt.hold_ms else 0.0
                timed.append((
                    down.t, ev.t,
                    Action("mouse_click", button=ev.button, position=Position("points", [start]), hold_ms=hold),
                ))  # fmt: skip
        elif ev.kind == "wheel" and opt.scrolls:
            previous = timed[-1] if timed else None
            if (
                previous and previous[2].kind == "scroll" and (ev.t - previous[1]) * 1000 <= opt.scroll_merge_ms
                and (previous[2].dy > 0) == (ev.dy > 0) and (previous[2].dx > 0) == (ev.dx > 0)
            ):  # fmt: skip
                previous[2].dy += ev.dy
                previous[2].dx += ev.dx
                timed[-1] = (previous[0], ev.t, previous[2])
            else:
                timed.append(
                    (ev.t, ev.t, Action("scroll", dx=ev.dx, dy=ev.dy, position=Position("points", [(ev.x, ev.y)])))
                )
    flush_moves()
    timed.sort(key=lambda item: item[0])
    # A move that only leads to the next click is redundant: the click carries its own position.
    actions: list[Action] = []
    previous_end = None
    for index, (t_start, t_end, action) in enumerate(timed):
        following = timed[index + 1][2] if index + 1 < len(timed) else None
        if (
            action.kind == "mouse_move" and following and following.kind in ("mouse_click", "mouse_drag", "scroll")
            and following.position.points and following.position.points[0] == action.position.points[0]
        ):  # fmt: skip
            continue
        if opt.delays and previous_end is not None and (t_start - previous_end) * 1000 >= opt.min_delay_ms:
            action.delay_before_ms = float(round((t_start - previous_end) * 1000))
        previous_end = max(t_end, previous_end or t_end)
        actions.append(action)
    return actions
