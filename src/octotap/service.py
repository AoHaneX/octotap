"""Application service: ties the engine, hotkeys, scheduler, recorder and storage together (no Qt, no Win32).

The interface talks to this class only. It is safe to call from the hook thread (hotkey callbacks), the engine's
worker thread (history) and the interface thread.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from . import store
from .backend import Backend, InputEvent
from .engine import Engine, EngineBusy, RunResult, StopReason, target_matches
from .keys import MODIFIER_OF_VK, ComboError, parse_combo
from .machine import ACTIVE_STATES, State
from .models import (
    Limits,
    Macro,
    StopConditions,
    Target,
    ValidationError,
    check_macro,
    dump,
    macro_from_dict,
    new_id,
    now_iso,
)  # fmt: skip
from .recorder import Recorder, RecorderOptions
from .scheduler import Due, Schedule, Scheduler, schedule_from_dict, validate_schedule
from .triggers import HotkeyConflict, HotkeyTable

log = logging.getLogger("octotap")

MAX_IMPORT_BYTES = 5_000_000
EXPORT_FORMAT = "octotap.macros"


def _upsert(items: list, item) -> None:
    """Replace the entry that has the same id, else append."""
    for index, existing in enumerate(items):
        if existing.id == item.id:
            items[index] = item
            return
    items.append(item)


@dataclass
class ImportReport:
    imported: list[Macro] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)


class AppService:
    def __init__(
        self,
        backend: Backend,
        data_dir: Path | None = None,
        *,
        probe: Callable[[str], bool] | None = None,
        now: Callable[[], datetime] = datetime.now,
    ):
        self.backend = backend
        self._now = now
        self._probe = probe
        self.directory = data_dir or store.data_directory()
        self.warnings: list[str] = []
        self._listeners: list[Callable[[str, Any], None]] = []
        self.notices: deque[tuple[str, str]] = deque(maxlen=50)
        self.binding_errors: dict[str, str] = {}
        self.capturing = False  # a key field is waiting for a key: hotkeys let it through
        self.monitor: Any = None  # a winapi.InputMonitor once the hook is started
        self._sensitive = False
        self._record_target: Target | None = None
        self._in_target = True
        self._lock = threading.RLock()

        self.settings_store = store.SettingsStore(self.directory / "settings.json")
        self.settings = self.settings_store.load()
        self._macros = self._collection("macros.json", "octotap.macros", lambda raw: macro_from_dict(raw, self.limits))
        self._profiles = self._collection(
            "profiles.json", "octotap.profiles", lambda raw: macro_from_dict(raw, self.limits)
        )
        self._schedules = self._collection("schedules.json", "octotap.schedules", schedule_from_dict)
        self.history = store.History(self.directory / "history.sqlite3", self.settings.history_limit)
        self.warnings += self.settings_store.warnings + self.history.warnings

        self.engine = Engine(backend, limits=self.limits, on_state=self._on_state, on_finished=self._on_finished)
        self.scheduler = Scheduler(lambda: list(self._schedules.items), self.settings.scheduler_grace_s)
        self._hotkey_worker: ThreadPoolExecutor | None = None
        self.hotkeys = HotkeyTable(
            dispatch=self._dispatch_hotkey, physical=lambda name: self.backend.modifier_down(name), busy=self._busy
        )
        self.recorder = Recorder()
        self.refresh_bindings()

    # ------------------------------------------------------------------------------------------ plumbing

    def _busy(self) -> bool:
        """Something to stop or pause: F6 to F9 are then ours; otherwise a game in front keeps those keys."""
        return self.engine.state in ACTIVE_STATES or self.recorder.state != "idle"

    def _dispatch_hotkey(self, callback: Callable[[], object]) -> None:
        """With the real hook, hotkey actions run on a worker so that the hook returns at once (inline in tests)."""

        def run() -> None:
            try:
                callback()
            except Exception:  # noqa: BLE001
                log.exception("hotkey callback failed")

        if self.monitor is None:
            run()
            return
        if self._hotkey_worker is None:
            self._hotkey_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="octotap-hotkey")
        self._hotkey_worker.submit(run)

    def _collection(self, name: str, fmt: str, decode: Callable[[Any], Any]) -> store.Collection:
        collection = store.Collection(self.directory / name, fmt, decode)
        collection.load()
        self.warnings += collection.warnings
        return collection

    @property
    def limits(self) -> Limits:
        return self.settings.limits()

    def subscribe(self, listener: Callable[[str, Any], None]) -> None:
        self._listeners.append(listener)

    def _emit(self, kind: str, payload: Any = None) -> None:
        for listener in list(self._listeners):
            try:
                listener(kind, payload)
            except Exception:  # noqa: BLE001, S110 - a broken listener must not stop the others
                pass

    def notice(self, code: str, detail: str = "") -> None:
        self.notices.append((code, detail))
        self._emit("notice", (code, detail))

    def _on_state(self, old: State, new: State) -> None:
        self._emit("state", new)

    def _on_finished(self, result: RunResult) -> None:
        try:
            self.history.add_result(result)
        except Exception as error:  # noqa: BLE001 - never lose the stop because the history failed
            self.notice("history_error", str(error))
        log.info(
            "finished %r: %s, %d actions, %.1fs",
            result.macro_name,
            result.reason.value,
            result.counters.actions,
            result.elapsed_s,
        )
        self._emit("finished", result)

    # ------------------------------------------------------------------------------------------ macros

    @property
    def macros(self) -> list[Macro]:
        return list(self._macros.items)

    @property
    def profiles(self) -> list[Macro]:
        return list(self._profiles.items)

    @property
    def schedules(self) -> list[Schedule]:
        return list(self._schedules.items)

    def background_work(self) -> list[str]:
        """Names of what only works while OctoTap runs: macros with a hotkey and armed schedules."""
        macros = [m.name for m in self.macros + self.profiles if m.trigger.kind != "manual" and m.trigger.hotkey]
        return macros + [s.name for s in self.schedules if s.armed]

    def get_macro(self, macro_id: str) -> Macro | None:
        return next((m for m in self._macros.items + self._profiles.items if m.id == macro_id), None)

    def save_macro(self, macro: Macro) -> Macro:
        """Validate and store a macro or AutoTap profile (by its kind); raises ValidationError."""
        with self._lock:
            check_macro(macro, self.limits)
            macro.updated = now_iso()
            collection = self._profiles if macro.kind == "autotap" else self._macros
            other = self._macros if macro.kind == "autotap" else self._profiles
            other.items = [m for m in other.items if m.id != macro.id]
            _upsert(collection.items, macro)
            collection.save()
            other.save()
        self.refresh_bindings()
        self._emit("macros")
        return macro

    def delete_macro(self, macro_id: str) -> None:
        with self._lock:
            for collection in (self._macros, self._profiles):
                if any(m.id == macro_id for m in collection.items):
                    collection.items = [m for m in collection.items if m.id != macro_id]
                    collection.save()
            for s in self._schedules.items:
                if s.macro_id == macro_id and s.armed:
                    s.armed = False  # never leave an armed schedule pointing at nothing
                    self.notice("schedule_disarmed", s.name)
            self._schedules.save()
            if self.settings.selected_macro_id == macro_id:
                self.settings.selected_macro_id = ""
        self.refresh_bindings()
        self._emit("macros")

    def duplicate_macro(self, macro_id: str) -> Macro:
        original = self.get_macro(macro_id)
        if original is None:
            raise KeyError(macro_id)
        copy_ = copy.deepcopy(original)
        copy_.id, copy_.name = new_id(), f"{original.name} (copie)"[:100]
        copy_.trigger.kind, copy_.trigger.hotkey = "manual", ""  # a duplicate must not steal the hotkey
        copy_.stop.until_release = False
        copy_.created = copy_.updated = now_iso()
        return self.save_macro(copy_)

    def export_macros(self, ids: list[str]) -> str:
        macros = [dump(m) for m in (self.get_macro(i) for i in ids) if m is not None]
        return json.dumps(
            {"format": EXPORT_FORMAT, "version": store.SCHEMA_VERSION, "exported_at": now_iso(), "macros": macros},
            ensure_ascii=False, indent=2,
        )  # fmt: skip

    def import_macros(self, text: str) -> ImportReport:
        """Validate then add the macros of an export file. Invalid ones are reported and skipped.

        The file can only describe data: unknown fields and action kinds are rejected, ids are regenerated.
        """
        if len(text.encode("utf-8")) > MAX_IMPORT_BYTES:
            raise ValidationError("the file is too large to be a macro export")
        try:
            data = json.loads(text)
        except ValueError as error:
            raise ValidationError(f"not valid JSON: {error}") from error
        if (
            not isinstance(data, dict)
            or data.get("format") != EXPORT_FORMAT
            or not isinstance(data.get("macros"), list)
        ):
            raise ValidationError("not an OctoTap macro export")
        if not isinstance(data.get("version"), int) or data["version"] > store.SCHEMA_VERSION:
            raise ValidationError("this file was written by a newer OctoTap")
        if len(data["macros"]) > self.limits.max_macros_per_import:
            raise ValidationError("too many macros in one file")
        report = ImportReport()
        known = {m.name for m in self._macros.items + self._profiles.items}
        for index, raw in enumerate(data["macros"], 1):
            try:
                macro = macro_from_dict(raw, self.limits)
            except ValidationError as error:
                name = raw.get("name", "?") if isinstance(raw, dict) else "?"
                report.rejected.append(f"#{index} {name}: {error}")
                continue
            macro.id, macro.created = new_id(), now_iso()
            macro.trigger = type(macro.trigger)()  # imported hotkeys are not activated behind the user's back
            macro.stop.until_release = False
            if macro.name in known:
                macro.name = f"{macro.name} (import)"[:100]
            known.add(macro.name)
            report.imported.append(self.save_macro(macro))
        return report

    # ------------------------------------------------------------------------------------------ running

    def start(
        self, ref: str | Macro, *, dry_run: bool = False, origin: str = "manual", countdown_ms: float | None = None
    ) -> None:  # fmt: skip
        macro = ref if isinstance(ref, Macro) else self.get_macro(ref)
        if macro is None:
            raise KeyError(ref)
        self.engine.limits = self.limits
        log.info("start %r origin=%s dry=%s target=%s", macro.name, origin, dry_run, macro.target.mode)
        self.engine.start(macro, dry_run=dry_run, origin=origin, countdown_ms=countdown_ms)

    def start_selected(self) -> None:
        """The start key is also the stop key while the selected automation runs (one key to toggle)."""
        if self.engine.state in ACTIVE_STATES:
            log.info("stop requested by the start key (toggle)")
            self.engine.stop(StopReason.USER, "start key pressed again")
            return
        macro = self.get_macro(self.settings.selected_macro_id)
        if macro is None:
            self.notice("no_selection")
            return
        self._guarded_start(macro, "hotkey")

    def _guarded_start(self, macro: Macro, origin: str, countdown_ms: float | None = None) -> None:
        """Start from a hotkey: a refusal becomes a notice, never an exception in the hook thread."""
        try:
            self.start(macro, origin=origin, countdown_ms=countdown_ms)
        except EngineBusy:
            self.notice("busy", macro.name)
        except ValidationError as error:
            self.notice("invalid_macro", f"{macro.name}: {error}")

    def pause(self) -> bool:
        return self.engine.pause()

    def resume(self) -> bool:
        return self.engine.resume()

    def stop(self, source: str = "stop key") -> bool:
        log.info("stop requested: %s", source)
        return self.engine.stop(StopReason.USER, source)

    def emergency_stop(self) -> bool:
        self.engine.disarm()
        return self.engine.emergency_stop()

    # ------------------------------------------------------------------------------------------ hotkeys

    def refresh_bindings(self) -> None:
        """Rebuild every global hotkey: control keys from the settings, then the macros' own triggers."""
        self.hotkeys.clear()
        self.binding_errors = {}
        controls: dict[str, Callable[[], object]] = {
            "emergency_stop": self.emergency_stop, "stop": self.stop, "start": self.start_selected,
            "pause": self.pause, "resume": self.resume, "record": self.toggle_recording,
        }  # fmt: skip
        for name, action in controls.items():
            self._bind(
                f"control:{name}", getattr(self.settings.hotkeys, name), action, lenient=name == "emergency_stop",
                when_busy=name in ("emergency_stop", "stop", "pause", "resume"),
            )  # fmt: skip
        for macro in self.macros + self.profiles:
            trigger = macro.trigger
            if trigger.kind == "manual":
                continue
            up = partial(self._trigger_up, macro.id) if trigger.kind == "hold" else None
            self._bind(f"macro:{macro.id}", trigger.hotkey, partial(self._trigger_down, macro.id), up)

    def _bind(
        self,
        binding_id: str,
        text: str,
        down: Callable[[], object],
        up: Callable[[], object] | None = None,
        *,
        lenient: bool = False,
        when_busy: bool = False,
    ) -> None:
        if not text:
            return
        try:
            self.hotkeys.register(binding_id, text, down, up, lenient=lenient, probe=False, when_busy=when_busy)
        except (ComboError, HotkeyConflict) as error:
            self.binding_errors[binding_id] = str(error)
            return
        if self._probe is not None and not self._probe(parse_combo(text).text):
            self.binding_errors[binding_id] = f"{parse_combo(text).text} is already registered by another application"

    def hotkey_problem(self, binding_id: str, text: str) -> str:
        """Why ``text`` cannot be used for ``binding_id`` ('' when it is fine). For live validation in forms."""
        try:
            self.hotkeys.check(binding_id, text)
        except (ComboError, HotkeyConflict) as error:
            return str(error)
        return ""

    def _trigger_down(self, macro_id: str) -> None:
        macro = self.get_macro(macro_id)
        if macro is None:
            return
        kind = macro.trigger.kind
        log.info("hotkey %s pressed for %r (%s)", macro.trigger.hotkey, macro.name, kind)
        snapshot = self.engine.snapshot()
        if kind == "toggle" and snapshot.state in ACTIVE_STATES and snapshot.macro_id == macro_id:
            log.info("stop requested by the trigger key (toggle)")
            self.engine.stop(StopReason.USER, "trigger key pressed again")
            return
        countdown = 0.0 if kind == "hold" else macro.trigger.delay_ms if kind == "delayed" else None
        self._guarded_start(macro, "hotkey", countdown)

    def _trigger_up(self, macro_id: str) -> None:
        if self.engine.snapshot().macro_id == macro_id:
            self.engine.trigger_released()

    # The hook thread calls these two: keep them short.
    def on_key(self, event: InputEvent) -> bool:
        if self.capturing and event.down and event.vk not in MODIFIER_OF_VK and self.engine.state not in ACTIVE_STATES:
            return False  # lets F7, Ctrl+G... reach the field that is waiting for a new hotkey
        swallow = self.hotkeys.handle(event)
        if not swallow and self._in_target:
            self.recorder.feed(event, sensitive=self._sensitive)
        return swallow

    def on_mouse(self, event: InputEvent) -> None:
        if self._in_target:
            self.recorder.feed(event)

    def refresh_sensitive(self) -> None:
        """Poll the foreground context (called by a timer while recording; too slow for the hook itself)."""
        recording = self.recorder.state == "recording"
        self._sensitive = self.backend.is_sensitive_context() if recording else False
        if (
            self._record_target is not None
        ):  # shortcut: polled, so a click within one tick of a window switch may be misjudged
            self._in_target = target_matches(self._record_target, self.backend.foreground_window())

    # ------------------------------------------------------------------------------------------ recording

    def start_recording(self, options: RecorderOptions | None = None, target: Target | None = None) -> None:
        """Start capturing; with a window ``target``, only events made while it is the foreground window are kept."""
        if self.engine.state in ACTIVE_STATES:
            raise EngineBusy("stop the running automation before recording")
        s = self.settings
        opts = options or RecorderOptions(
            moves=s.record_moves, delays=s.record_delays, move_epsilon_px=s.record_move_epsilon_px
        )
        ignored = set()
        for name in ("emergency_stop", "stop", "start", "pause", "resume", "record"):
            text = getattr(s.hotkeys, name)
            if text:
                try:
                    ignored.add(parse_combo(text).vk)
                except ComboError:
                    pass
        self.recorder = Recorder(opts, ignored)
        self._record_target = target if target is not None and target.mode != "active" else None
        self._in_target = self._record_target is None or target_matches(
            self._record_target, self.backend.foreground_window()
        )
        self.recorder.start()
        if self.monitor is not None:
            self.monitor.set_mouse_capture(opts.clicks or opts.moves or opts.scrolls)
        self._emit("recording", "started")

    def pause_recording(self) -> None:
        self.recorder.pause()
        self._emit("recording", "paused")

    def resume_recording(self) -> None:
        self.recorder.resume()
        self._emit("recording", "recording")

    def _end_recording(self) -> Recorder:
        recorder = self.recorder
        if self.monitor is not None:
            self.monitor.set_mouse_capture(False)  # nothing is observed once the session is over
        self._sensitive = False
        self._in_target = True
        return recorder

    def stop_recording(self, name: str = "Enregistrement") -> Macro:
        """End the session and return an (unsaved) macro for the editor."""
        recorder = self._end_recording()
        target, self._record_target = self._record_target or Target("active"), None
        actions = recorder.stop()[: self.limits.max_actions_per_macro]
        macro = Macro(name=name, actions=actions, stop=StopConditions(max_cycles=1), target=target)
        self._emit("recording", "stopped")
        return macro

    def finish_recording(self) -> Macro:
        """End the session and hand the macro to whoever shows the editor ("recording_done")."""
        macro = self.stop_recording()
        self._emit("recording_done", macro)
        return macro

    def cancel_recording(self) -> None:
        self._end_recording().cancel()
        self._emit("recording", "cancelled")

    def toggle_recording(self) -> None:
        if self.recorder.state == "idle":
            if not self.settings.recording_warning_ack:
                self.notice("recording_ack_needed")
                return
            try:
                self.start_recording()
            except EngineBusy:
                self.notice("busy")
        else:
            self.finish_recording()

    # ------------------------------------------------------------------------------------------ schedules

    def save_schedule(self, schedule: Schedule) -> Schedule:
        problems = validate_schedule(schedule)
        if problems:
            raise ValidationError(problems)
        macro = self.get_macro(schedule.macro_id)
        if macro is None:
            raise ValidationError("the macro of this schedule does not exist")
        with self._lock:
            _upsert(self._schedules.items, schedule)
            self._schedules.save()
            self.scheduler.arm(schedule.id, self._now()) if schedule.armed else self.scheduler.forget(schedule.id)
        self._emit("schedules")
        return schedule

    def set_schedule_armed(self, schedule_id: str, armed: bool) -> None:
        schedule = next((s for s in self._schedules.items if s.id == schedule_id), None)
        if schedule is not None:
            schedule.armed = armed
            self.save_schedule(schedule)

    def delete_schedule(self, schedule_id: str) -> None:
        with self._lock:
            self._schedules.items = [s for s in self._schedules.items if s.id != schedule_id]
            self._schedules.save()
            self.scheduler.forget(schedule_id)
        self._emit("schedules")

    def tick_schedules(self, now: datetime | None = None) -> list[Due]:
        """Fire what is due. Late, busy or off-target occurrences are recorded in the history, never replayed."""
        now = now or self._now()
        dues = self.scheduler.tick(now)
        missed: dict[str, int] = {}
        first_missed: dict[str, tuple] = {}
        for due in dues:
            s, macro = due.schedule, self.get_macro(due.schedule.macro_id)
            if macro is None:
                self.history.add_event(s.name, "schedule", "missed", "macro_missing")
            elif due.missed:
                missed[s.id] = missed.get(s.id, 0) + 1  # one history line per schedule, not one per occurrence
                if missed[s.id] == 1:
                    first_missed[s.id] = (s, macro)
            elif self.engine.state in ACTIVE_STATES:
                self.history.add_event(s.name, "schedule", "skipped", "busy", kind=macro.kind)
            elif not target_matches(macro.target, self.backend.foreground_window()):
                self.history.add_event(s.name, "schedule", "skipped", "target_inactive", kind=macro.kind)
            else:
                try:
                    self.start(macro, origin="schedule")
                except (EngineBusy, ValidationError) as error:
                    self.history.add_event(s.name, "schedule", "error", "start_failed", str(error), macro.kind)
            if s.kind == "once" and s.armed:
                s.armed = False
                self._schedules.save()
        for schedule_id, count in missed.items():
            s, macro = first_missed[schedule_id]
            note = f"{count} occurrences" if count > 1 else ""
            self.history.add_event(s.name, "schedule", "missed", "too_late", note, macro.kind)
        if dues:
            self._emit("schedules")
            self._emit("history")
        return dues

    # ------------------------------------------------------------------------------------------ settings, end

    def save_settings(self, settings: store.Settings) -> None:
        problems = settings.check()
        if problems:
            raise ValidationError(problems)
        self.settings = settings
        self.settings_store.save(settings)
        self.engine.limits = self.limits
        self.scheduler.grace = timedelta(seconds=settings.scheduler_grace_s)
        self.history.limit = settings.history_limit
        self.refresh_bindings()
        self._emit("settings")

    def shutdown(self) -> None:
        """Release everything: end the recording and the run (inputs released), stop the hook, save."""
        self.recorder.cancel()
        self.engine.shutdown()
        if self._hotkey_worker is not None:
            self._hotkey_worker.shutdown(wait=False)
        if self.monitor is not None:
            self.monitor.stop()
        try:
            self.settings_store.save(self.settings)
        finally:
            self.history.close()
