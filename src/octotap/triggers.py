"""Global hotkeys on top of the keyboard hook: matching, conflict detection and hold/toggle callbacks."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from .backend import InputEvent
from .keys import MODIFIER_OF_VK, RESERVED, Combo, ComboError, key_name_of_vk, parse_combo

__all__ = ["ComboError", "HotkeyConflict", "HotkeyTable"]


class HotkeyConflict(ValueError):
    """The hotkey cannot be used (reserved, already bound, or owned by another application)."""


@dataclass
class _Binding:
    id: str
    combo: Combo
    on_down: Callable[[], object]
    on_up: Callable[[], object] | None
    lenient: bool  # also fires when extra modifiers are held (emergency stop)
    when_busy: bool = False  # only while something runs: otherwise the key goes on to the application in front


log = logging.getLogger("octotap")


class HotkeyTable:
    """Maps combinations to callbacks. ``handle`` is called by the hook and returns True to swallow the event.

    Modifiers are tracked from the hook's own events, which never include the keys OctoTap injects: an
    automation holding Ctrl cannot prevent the user's F6 from stopping it.
    """

    def __init__(
        self,
        probe: Callable[[str], bool] | None = None,
        dispatch: Callable[[Callable[[], object]], None] | None = None,
        physical: Callable[[str], bool | None] | None = None,
        busy: Callable[[], bool] | None = None,
    ):
        self._busy = busy  # is an automation or a recording running?
        self._physical = physical  # is this modifier really down? None = unknown
        self._dispatch = dispatch  # hands a callback to another thread: the hook must return at once
        self._bindings: dict[str, _Binding] = {}
        self._probe = probe
        self._mods: set[str] = set()
        self._active: dict[str, _Binding] = {}  # key name -> binding whose key is currently held
        self._lock = threading.RLock()

    def ids(self) -> list[str]:
        return list(self._bindings)

    def check(self, binding_id: str, text: str) -> Combo:
        """Validate ``text`` for ``binding_id`` without registering it. Raises ComboError or HotkeyConflict."""
        combo = parse_combo(text)
        if combo.text in RESERVED:
            raise HotkeyConflict(f"{combo.text} is reserved by Windows")
        with self._lock:
            for other in self._bindings.values():
                if other.id != binding_id and other.combo == combo:
                    raise HotkeyConflict(f"{combo.text} is already used by {other.id}")
        if self._probe is not None and not self._probe(combo.text):
            raise HotkeyConflict(f"{combo.text} is already registered by another application")
        return combo

    def register(
        self, binding_id: str, text: str, on_down: Callable[[], object], on_up: Callable[[], object] | None = None,
        *, lenient: bool = False, probe: bool = True, when_busy: bool = False,
    ) -> Combo:  # fmt: skip
        combo = parse_combo(text)
        probing = self._probe
        if not probe:
            self._probe = None
        try:
            self.check(binding_id, text)
        finally:
            self._probe = probing
        with self._lock:
            self._bindings[binding_id] = _Binding(binding_id, combo, on_down, on_up, lenient, when_busy)
        return combo

    def clear(self) -> None:
        with self._lock:
            self._bindings.clear()
            self._active.clear()

    def reset_state(self) -> None:
        """Forget tracked modifiers (after a session lock, when key-up events may have been missed)."""
        with self._lock:
            self._mods.clear()
            self._active.clear()

    def _find(self, key: str) -> _Binding | None:
        exact = None
        lenient = None
        for b in self._bindings.values():
            if b.combo.key != key or (b.when_busy and self._busy is not None and not self._busy()):
                continue
            if b.combo.mods == frozenset(self._mods):
                exact = b
            elif b.lenient and b.combo.mods <= self._mods:
                lenient = b
        return exact or lenient

    def handle(self, ev: InputEvent) -> bool:
        callbacks: list[Callable[[], object]] = []
        swallow = False
        with self._lock:
            mod = MODIFIER_OF_VK.get(ev.vk)
            if mod:
                if ev.down:
                    self._mods.add(mod)
                else:
                    self._mods.discard(mod)
                    for key, b in list(self._active.items()):
                        if mod in b.combo.mods:  # releasing a modifier ends a hold
                            if b.on_up:
                                callbacks.append(b.on_up)
                            self._active[key] = _Released(b)  # type: ignore[assignment]
                return self._run(callbacks, False)
            key = key_name_of_vk(ev.vk)  # type: ignore[assignment]
            if key is None:
                return False
            if ev.down:
                if self._physical is not None:  # a missed key-up (Win+L...) must not leave a modifier "down" for good
                    for name in list(self._mods):
                        if self._physical(name) is False:
                            self._mods.discard(name)
                if key in self._active:
                    return True  # auto-repeat of a held hotkey: swallow without firing again
                binding = self._find(key)
                if binding is not None:
                    self._active[key] = binding
                    callbacks.append(binding.on_down)
                    swallow = True
            elif key in self._active:
                held = self._active.pop(key)
                if not isinstance(held, _Released) and held.on_up:
                    callbacks.append(held.on_up)
                swallow = True
        return self._run(callbacks, swallow)

    def _run(self, callbacks: list[Callable[[], object]], swallow: bool) -> bool:
        for callback in callbacks:
            if self._dispatch is not None:
                self._dispatch(callback)
                continue
            try:
                callback()
            except Exception:  # noqa: BLE001 - a failing callback must not break the hook
                log.exception("hotkey callback failed")
        return swallow


class _Released:
    """Marker: the main key is still down but a modifier was released, ``on_up`` already ran."""

    def __init__(self, binding: _Binding):
        self.binding = binding
        self.on_up = None
