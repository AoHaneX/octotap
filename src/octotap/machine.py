"""The engine's state machine: explicit states and the only transitions allowed between them."""

from __future__ import annotations

import threading
from collections.abc import Callable
from enum import Enum


class State(str, Enum):
    IDLE = "IDLE"
    ARMED = "ARMED"  # waiting for a trigger
    COUNTDOWN = "COUNTDOWN"
    RUNNING = "RUNNING"
    PAUSED_MANUAL = "PAUSED_MANUAL"
    PAUSED_FOCUS = "PAUSED_FOCUS"
    STOPPING = "STOPPING"
    COMPLETED = "COMPLETED"
    ERROR = "ERROR"


S = State
_START = {S.COUNTDOWN, S.RUNNING, S.ARMED, S.IDLE}
TRANSITIONS: dict[State, frozenset[State]] = {
    S.IDLE: frozenset({S.ARMED, S.COUNTDOWN, S.RUNNING}),
    S.ARMED: frozenset({S.IDLE, S.COUNTDOWN, S.RUNNING}),
    S.COUNTDOWN: frozenset({S.RUNNING, S.STOPPING}),
    S.RUNNING: frozenset({S.PAUSED_MANUAL, S.PAUSED_FOCUS, S.STOPPING}),
    S.PAUSED_MANUAL: frozenset({S.RUNNING, S.PAUSED_FOCUS, S.STOPPING}),
    S.PAUSED_FOCUS: frozenset({S.RUNNING, S.PAUSED_MANUAL, S.STOPPING}),
    S.STOPPING: frozenset({S.COMPLETED, S.ERROR}),
    S.COMPLETED: frozenset(_START),
    S.ERROR: frozenset(_START),
}
ACTIVE_STATES = frozenset({S.COUNTDOWN, S.RUNNING, S.PAUSED_MANUAL, S.PAUSED_FOCUS, S.STOPPING})
PAUSED_STATES = frozenset({S.PAUSED_MANUAL, S.PAUSED_FOCUS})


class InvalidTransition(RuntimeError):
    pass


class StateMachine:
    def __init__(self, on_change: Callable[[State, State], None] | None = None):
        self._state = State.IDLE
        self._lock = threading.Lock()
        self._on_change = on_change

    @property
    def state(self) -> State:
        return self._state

    def go(self, new: State) -> None:
        """Move to ``new`` or raise InvalidTransition. Moving to the current state is a no-op."""
        with self._lock:
            old = self._state
            if new == old:
                return
            if new not in TRANSITIONS[old]:
                raise InvalidTransition(f"{old.value} -> {new.value}")
            self._state = new
        if self._on_change:
            self._on_change(old, new)
