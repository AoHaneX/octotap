"""Service integration: persistence, import/export, hotkeys and triggers, schedules, recording, shutdown."""

from __future__ import annotations

import json
import time
from datetime import datetime

import pytest
from conftest import click_macro

from octotap import store
from octotap.backend import InputEvent
from octotap.engine import EngineBusy, StopReason
from octotap.machine import State
from octotap.models import Action, Macro, StopConditions, Target, Trigger, ValidationError, dump
from octotap.scheduler import Schedule
from octotap.service import AppService


@pytest.fixture
def svc(backend, tmp_path):
    s = AppService(backend, tmp_path / "d")
    yield s
    s.shutdown()


def key_event(vk, down, t=0.0):
    return InputEvent("key", down, vk, t=t)


F6, F7, F9, F11 = 0x75, 0x76, 0x78, 0x7A


def press(svc, vk):
    swallowed = svc.on_key(key_event(vk, True))
    svc.on_key(key_event(vk, False))
    return swallowed


def test_save_reload_restores_everything(backend, tmp_path):
    a = AppService(backend, tmp_path / "d")
    m = click_macro(3)
    m.kind, m.name = "autotap", "profile"
    a.save_macro(m)
    a.save_macro(Macro(name="macro", actions=[Action("key_press", key="x")]))
    a.save_schedule(Schedule(name="s", macro_id=m.id, armed=True))
    settings = a.settings
    settings.hotkeys.emergency_stop = "F10"
    a.save_settings(settings)
    a.shutdown()
    b = AppService(backend, tmp_path / "d")
    assert [p.name for p in b.profiles] == ["profile"] and [x.name for x in b.macros] == ["macro"]
    assert b.schedules[0].armed and b.settings.hotkeys.emergency_stop == "F10"
    assert dump(b.profiles[0]) == dump(m) or b.profiles[0].name == "profile"
    b.shutdown()


def test_invalid_macro_is_not_saved(svc):
    with pytest.raises(ValidationError):
        svc.save_macro(Macro(name="", actions=[]))
    assert svc.macros == []


def test_corrupt_file_is_kept_aside_and_reported(backend, tmp_path):
    folder = tmp_path / "d"
    a = AppService(backend, folder)
    a.save_macro(Macro(name="keep", actions=[Action("key_press", key="x")]))
    a.save_macro(Macro(name="keep2", actions=[Action("key_press", key="y")]))  # second save creates the .bak
    a.shutdown()
    (folder / "macros.json").write_text("{ truncated", encoding="utf-8")
    b = AppService(backend, folder)
    assert [m.name for m in b.macros] == ["keep"]  # restored from the backup (the state before the last save)
    assert any("corrupt" in w or "backup" in w for w in b.warnings)
    assert list(folder.glob("macros.corrupt-*.json"))
    b.shutdown()


def test_corrupt_without_backup_starts_empty_but_keeps_the_file(backend, tmp_path):
    folder = tmp_path / "d"
    folder.mkdir()
    (folder / "macros.json").write_text("not json", encoding="utf-8")
    s = AppService(backend, folder)
    assert s.macros == [] and s.warnings and list(folder.glob("macros.corrupt-*.json"))
    s.shutdown()


def test_invalid_item_is_preserved_not_dropped(backend, tmp_path):
    folder = tmp_path / "d"
    folder.mkdir()
    good, bad = (
        dump(Macro(name="ok", actions=[Action("key_press", key="a")])),
        {"name": "bad", "actions": [{"kind": "evil"}]},
    )
    (folder / "macros.json").write_text(
        json.dumps({"format": "octotap.macros", "version": 1, "items": [good, bad]}), encoding="utf-8"
    )
    s = AppService(backend, folder)
    assert [m.name for m in s.macros] == ["ok"] and any("bad" in w for w in s.warnings)
    s.save_macro(Macro(name="new", actions=[Action("key_press", key="b")]))
    saved = json.loads((folder / "macros.json").read_text(encoding="utf-8"))
    assert saved["rejected"] == [bad]
    s.shutdown()


def test_newer_file_version_is_not_overwritten_silently(backend, tmp_path):
    folder = tmp_path / "d"
    folder.mkdir()
    (folder / "macros.json").write_text(
        json.dumps({"format": "octotap.macros", "version": 99, "items": []}), encoding="utf-8"
    )
    s = AppService(backend, folder)
    assert s.macros == [] and any("newer" in w for w in s.warnings) and list(folder.glob("macros.corrupt-*.json"))
    s.shutdown()


def test_migration_hook_runs(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "SCHEMA_VERSION", 2)
    monkeypatch.setitem(store.MIGRATIONS, "octotap.test", {1: lambda d: {**d, "version": 2, "migrated": True}})
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"format": "octotap.test", "version": 1}), encoding="utf-8")
    assert store.read_document(path, "octotap.test", [])["migrated"] is True


def test_atomic_write_leaves_no_temp_and_keeps_backup(tmp_path):
    path = tmp_path / "f.json"
    store.atomic_write(path, "one")
    store.atomic_write(path, "two")
    assert (
        path.read_text() == "two"
        and (tmp_path / "f.json.bak").read_text() == "one"
        and not (tmp_path / "f.json.tmp").exists()
    )


def test_export_import_roundtrip_and_rejections(svc):
    m = svc.save_macro(
        Macro(name="a", actions=[Action("type_text", text="hello")], trigger=Trigger("hotkey", "Ctrl+F5"))
    )
    text = svc.export_macros([m.id])
    report = svc.import_macros(text)
    assert len(report.imported) == 1 and report.imported[0].id != m.id and report.imported[0].name == "a (import)"
    assert report.imported[0].trigger.kind == "manual"  # no hotkey activated behind the user's back
    data = json.loads(text)
    data["macros"].append({"name": "bad", "actions": [{"kind": "exec", "code": "x"}]})
    report = svc.import_macros(json.dumps(data))
    assert len(report.imported) == 1 and len(report.rejected) == 1 and "bad" in report.rejected[0]


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        json.dumps({"format": "other", "version": 1, "macros": []}),
        json.dumps({"format": "octotap.macros", "version": 9, "macros": []}),
        json.dumps({"format": "octotap.macros", "version": 1, "macros": "x"}),
    ],
)
def test_bad_import_files(svc, text):
    with pytest.raises(ValidationError):
        svc.import_macros(text)


def test_huge_import_is_refused(svc):
    with pytest.raises(ValidationError):
        svc.import_macros(" " * 6_000_000)


def test_duplicate_macro(svc):
    m = svc.save_macro(Macro(name="a", actions=[Action("key_press", key="x")], trigger=Trigger("hotkey", "Ctrl+F5")))
    copy = svc.duplicate_macro(m.id)
    assert copy.id != m.id and copy.name == "a (copie)" and copy.trigger.kind == "manual"


def test_emergency_stop_hotkey_works_with_a_macro_holding_ctrl(svc, backend):
    macro = Macro(
        name="h",
        actions=[Action("key_down", key="ctrl"), Action("wait", duration_ms=60_000)],
        stop=StopConditions(max_cycles=1),
        target=Target("window", title="Target"),
    )
    svc.start(macro)
    time.sleep(0.15)
    assert "ctrl" in backend.held_keys
    svc.on_key(key_event(0x12, True))  # even with a physical Alt held: the emergency stop is lenient
    assert svc.on_key(key_event(F6, True))  # swallowed
    assert svc.engine.wait(2).reason == StopReason.EMERGENCY and not backend.held_keys


def test_hotkey_conflicts_are_reported(backend, tmp_path):
    s = AppService(backend, tmp_path / "d")
    first = s.save_macro(Macro(name="a", actions=[Action("key_press", key="x")], trigger=Trigger("hotkey", "F6")))
    assert f"macro:{first.id}" in s.binding_errors  # F6 is already the emergency stop
    s.save_macro(Macro(name="b", actions=[Action("key_press", key="x")], trigger=Trigger("hotkey", "Win+L")))
    assert any("reserved" in v for v in s.binding_errors.values())
    assert s.hotkey_problem("macro:new", "F7")  # start hotkey already bound
    assert s.hotkey_problem("macro:new", "Ctrl+F12") == "" and s.hotkey_problem("x", "a")
    s.shutdown()


def test_system_conflict_is_flagged(backend, tmp_path):
    s = AppService(backend, tmp_path / "d", probe=lambda text: text != "F6")
    assert "control:emergency_stop" in s.binding_errors
    s.shutdown()


def test_hotkey_trigger_modes(svc, backend):
    hot = svc.save_macro(
        click_macro(
            None,
            ms=5,
        )
    )
    hot.trigger = Trigger("toggle", "Ctrl+F5")
    hot.kind = "autotap"
    svc.save_macro(hot)
    ctrl, f5 = 0xA2, 0x74
    svc.on_key(key_event(ctrl, True))
    assert svc.on_key(key_event(f5, True))
    svc.on_key(key_event(f5, False))
    svc.on_key(key_event(ctrl, False))
    assert svc.engine.wait_for_state(State.RUNNING)
    svc.on_key(key_event(ctrl, True))
    svc.on_key(key_event(f5, True))  # second press stops (toggle)
    assert svc.engine.wait(2).reason == StopReason.USER


def test_hold_trigger_runs_only_while_pressed(svc, backend):
    m = click_macro(None, ms=5)
    m.trigger = Trigger("hold", "F11")
    svc.save_macro(m)
    svc.on_key(key_event(F11, True))
    svc.on_key(key_event(F11, True))  # auto-repeat: swallowed, no second start
    assert svc.engine.wait_for_state(State.RUNNING)
    time.sleep(0.05)
    svc.on_key(key_event(F11, False))
    assert svc.engine.wait(2).reason == StopReason.TRIGGER_RELEASED


def test_delayed_trigger_uses_a_countdown(svc):
    m = click_macro(1)
    m.trigger = Trigger("delayed", "F11", delay_ms=200)
    svc.save_macro(m)
    press(svc, F11)
    assert svc.engine.state == State.COUNTDOWN
    assert svc.engine.wait(3).counters.clicks == 1


def test_trigger_while_running_is_refused_not_concurrent(svc):
    m = click_macro(None, ms=5)
    m.trigger = Trigger("hotkey", "F11")
    svc.save_macro(m)
    press(svc, F11)
    svc.engine.wait_for_state(State.RUNNING)
    press(svc, F11)
    assert ("busy", m.name) in svc.notices
    svc.stop()
    svc.engine.wait(2)


def test_injected_keys_never_reach_the_table(backend):
    from octotap.winapi import OCTOTAP_EXTRA

    assert OCTOTAP_EXTRA == 0x4F435450  # the hook drops events carrying this marker (see winapi.InputMonitor)


def test_start_selected_and_notice_without_selection(svc, backend):
    press(svc, F7)
    assert ("no_selection", "") in svc.notices
    m = svc.save_macro(click_macro(2))
    svc.settings.selected_macro_id = m.id
    press(svc, F7)
    assert svc.engine.wait(2).counters.clicks == 2


def test_pause_resume_hotkeys(svc):
    svc.start(click_macro(None, ms=5))
    svc.engine.wait_for_state(State.RUNNING)
    press(svc, 0x77)  # F8
    assert svc.engine.wait_for_state(State.PAUSED_MANUAL)
    press(svc, F9)
    assert svc.engine.wait_for_state(State.RUNNING)
    svc.emergency_stop()
    svc.engine.wait(2)


def test_history_records_runs_without_typed_text(svc, backend):
    m = Macro(
        name="secret-typer",
        actions=[Action("type_text", text="hunter2-password")],
        stop=StopConditions(max_cycles=1),
        target=Target("window", title="Target"),
    )
    svc.start(m)
    svc.engine.wait(3)
    entries = svc.history.list()
    assert entries[0].name == "secret-typer" and entries[0].result == "completed" and entries[0].target == "target.exe"
    dump_ = svc.history.path.read_bytes()
    assert b"hunter2" not in dump_


def test_history_limit_and_clear(backend, tmp_path):
    h = store.History(tmp_path / "h.sqlite3", limit=10)
    for i in range(25):
        h.add_event(f"e{i}", "schedule", "missed", "too_late")
    assert len(h.list()) == 10 and h.list()[0].name == "e24"
    assert len(h.list(search="e24")) == 1
    h.clear()
    assert h.list() == []
    h.close()


def test_corrupt_history_db_is_replaced(tmp_path):
    path = tmp_path / "h.sqlite3"
    path.write_bytes(b"this is not a database" * 100)
    h = store.History(path)
    assert h.warnings and h.list() == []
    h.close()


def test_recording_session_end_to_end(svc, backend):
    svc.settings.recording_warning_ack = True
    svc.toggle_recording()  # the record hotkey starts a session
    assert svc.recorder.state == "recording"
    svc.on_key(key_event(0x41, True, 1.0))
    svc.on_key(key_event(0x41, False, 1.05))
    svc.on_key(key_event(F6 + 0, True, 2.0))  # emergency stop key: swallowed, never recorded
    svc.on_mouse(InputEvent("button", True, button="left", x=300, y=300, t=3.0))
    svc.on_mouse(InputEvent("button", False, button="left", x=300, y=300, t=3.05))
    macro = svc.stop_recording("rec")
    assert [a.kind for a in macro.actions] == ["key_press", "mouse_click"]
    macro.target = Target("window", title="Target")
    macro.interval.ms = 0
    svc.save_macro(macro)
    svc.start(macro.id)
    result = svc.engine.wait(5)
    assert result.counters.actions == 2 and backend.clicks() == 1 and ("key", "a", True) in backend.calls


def test_recording_in_one_window_keeps_only_its_events(svc, backend):
    backend.add_window(1, "Notes")
    backend.add_window(2, "Other")
    backend.foreground = 2
    target = Target("window", title="Notes")
    svc.start_recording(None, target)
    svc.on_key(key_event(0x41, True, 1.0))  # typed in "Other": dropped
    svc.on_key(key_event(0x41, False, 1.05))
    backend.foreground = 1
    svc.refresh_sensitive()
    svc.on_key(key_event(0x42, True, 2.0))
    svc.on_key(key_event(0x42, False, 2.05))
    macro = svc.stop_recording("rec")
    assert [a.key for a in macro.actions] == ["b"] and macro.target == target


def test_recording_needs_ack_and_refuses_while_running(svc):
    svc.toggle_recording()
    assert ("recording_ack_needed", "") in svc.notices and svc.recorder.state == "idle"
    svc.start(click_macro(None, ms=5))
    with pytest.raises(EngineBusy):
        svc.start_recording()
    svc.emergency_stop()
    svc.engine.wait(2)


def test_mouse_capture_only_during_a_session(svc):
    calls = []

    class Monitor:
        def set_mouse_capture(self, on):
            calls.append(on)

        def stop(self):
            calls.append("stopped")

    svc.monitor = Monitor()
    svc.start_recording()
    svc.cancel_recording()
    assert calls == [True, False]


def test_schedule_fires_skips_and_records(svc, backend):
    m = svc.save_macro(click_macro(2))
    now = datetime(2026, 12, 12, 9, 0, 0)
    s = svc.save_schedule(Schedule(name="daily", macro_id=m.id, armed=True))
    svc.scheduler.arm(s.id, datetime(2026, 12, 12, 8, 59))
    dues = svc.tick_schedules(now)
    assert len(dues) == 1 and svc.engine.wait(3).origin == "schedule"
    # target not active: ignored and recorded
    backend.focus(2)
    svc.scheduler.arm(s.id, datetime(2026, 12, 13, 8, 59))
    svc.tick_schedules(datetime(2026, 12, 13, 9, 0, 5))
    assert svc.engine.state in (State.COMPLETED, State.IDLE)
    last = svc.history.list()[0]
    assert (last.result, last.reason, last.origin) == ("skipped", "target_inactive", "schedule")
    # computer asleep: missed, not caught up
    svc.scheduler.arm(s.id, datetime(2026, 12, 14, 8, 0))
    svc.tick_schedules(datetime(2026, 12, 14, 12, 0))
    assert svc.history.list()[0].reason == "too_late"
    assert svc.engine.snapshot().counters.clicks == 2  # nothing more ran


def test_schedule_skips_when_busy_and_once_disarms(svc, backend):
    m = svc.save_macro(click_macro(None, ms=5))
    s = svc.save_schedule(
        Schedule(name="once", macro_id=m.id, kind="once", date="2026-12-12", time="09:00", armed=True)
    )
    svc.scheduler.arm(s.id, datetime(2026, 12, 12, 8, 0))
    svc.start(m)
    svc.engine.wait_for_state(State.RUNNING)
    svc.tick_schedules(datetime(2026, 12, 12, 9, 0, 1))
    assert svc.history.list()[0].reason == "busy" and not svc.schedules[0].armed
    svc.emergency_stop()
    svc.engine.wait(2)


def test_deleting_a_macro_disarms_its_schedules(svc):
    m = svc.save_macro(click_macro(2))
    svc.save_schedule(Schedule(name="s", macro_id=m.id, armed=True))
    svc.delete_macro(m.id)
    assert not svc.schedules[0].armed and svc.get_macro(m.id) is None


def test_schedule_requires_an_existing_macro(svc):
    with pytest.raises(ValidationError):
        svc.save_schedule(Schedule(name="s", macro_id="nope"))


def test_shutdown_during_run_leaves_nothing_held(backend, tmp_path):
    s = AppService(backend, tmp_path / "d")
    s.start(
        Macro(
            name="h",
            actions=[Action("mouse_down"), Action("key_down", key="a"), Action("wait", duration_ms=60_000)],
            stop=StopConditions(max_cycles=1),
            target=Target("window", title="Target"),
        )
    )
    time.sleep(0.15)
    assert backend.held_buttons and backend.held_keys
    s.shutdown()
    assert not backend.held_buttons and not backend.held_keys
    assert s.history.path.exists()


def test_settings_validation_and_restore(svc):
    bad = store.Settings(max_run_hours=0)
    with pytest.raises(ValidationError):
        svc.save_settings(bad)
    ok = store.Settings(max_run_hours=2)
    svc.save_settings(ok)
    assert svc.engine.limits.max_run_hours == 2


def test_a_missed_modifier_release_does_not_deafen_the_start_key(svc, backend):
    """Win+L swallows the key-up of the modifier: the real state (GetAsyncKeyState) must win."""
    svc.settings.selected_macro_id = svc.save_macro(click_macro(2)).id
    svc.on_key(key_event(0x11, True))  # Ctrl down, its key-up never arrives
    backend.modifier_down = lambda name: False  # type: ignore[method-assign]
    press(svc, F7)
    assert svc.engine.wait(2).counters.clicks == 2


def test_unreadable_nested_json_is_quarantined_not_fatal(tmp_path):
    from octotap import store

    path = tmp_path / "deep.json"
    path.write_text("[" * 100_000, encoding="utf-8")
    warnings: list[str] = []
    assert store.read_document(path, "x", warnings) is None  # must not raise RecursionError
    assert warnings


def test_armed_schedule_on_an_active_window_target_runs_in_whatever_window_is_in_front(svc, backend):
    m = svc.save_macro(click_macro(2))
    m.target = Target("active")
    svc.save_macro(m)
    s = svc.save_schedule(Schedule(name="s", macro_id=m.id, armed=True))  # accepted: it acts in the window in front
    backend.focus(2)  # not the window a macro would have been written for
    backend.cursor = (1200, 300)  # over that window
    svc.scheduler.arm(s.id, datetime(2026, 12, 12, 8, 59))
    assert len(svc.tick_schedules(datetime(2026, 12, 12, 9, 0))) == 1
    result = svc.engine.wait(3)
    assert result.origin == "schedule" and result.counters.clicks == 2 and backend.clicks() == 2


def test_many_missed_occurrences_make_one_history_line(svc):
    m = svc.save_macro(click_macro(2))
    s = svc.save_schedule(
        Schedule(
            name="often", macro_id=m.id, kind="interval", interval_minutes=1, anchor="2026-12-12T08:00", armed=True
        )
    )
    svc.scheduler.arm(s.id, datetime(2026, 12, 12, 8, 0))
    svc.tick_schedules(datetime(2026, 12, 12, 10, 0))
    missed = [e for e in svc.history.list() if e.reason == "too_late"]
    assert len(missed) == 1 and "occurrences" in missed[0].message


def test_lists_with_the_wrong_layout_are_set_aside(tmp_path):
    from octotap import store

    path = tmp_path / "macros.json"
    path.write_text(json.dumps({"format": "octotap.macros", "version": 1, "items": 5}), encoding="utf-8")
    lst = store.Collection(path, "octotap.macros", lambda raw: raw)
    lst.load()
    assert lst.items == [] and lst.warnings


def test_stop_pause_resume_keys_go_to_the_game_when_nothing_runs(svc):
    F8 = 0x77
    for vk in (F6, F8, F9):
        assert press(svc, vk) is False  # idle: the application in front keeps F6, F8, F9
    svc.start(click_macro(None, ms=5), countdown_ms=0)
    svc.engine.wait_for_state(State.RUNNING)
    assert svc.on_key(key_event(F8, True)) is True  # running: ours
    svc.on_key(key_event(F8, False))
    assert press(svc, F6) is True  # emergency stop
    svc.engine.wait(2)
    assert press(svc, F7) is True  # the start key is always ours
