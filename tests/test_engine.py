"""Engine integration tests with a fake backend: counting, pauses, focus, stop and held inputs."""

from __future__ import annotations

import threading
import time

import pytest
from conftest import click_macro

from octotap.engine import Engine, EngineBusy, StopReason
from octotap.machine import State
from octotap.models import Action, Interval, Macro, Position, StopConditions, Target, ValidationError


def run_to_end(engine, macro, timeout=10, **kw):
    engine.start(macro, **kw)
    result = engine.wait(timeout)
    assert result is not None, "run did not finish"
    return result


def test_exact_click_count(engine, backend):
    result = run_to_end(engine, click_macro(50))
    assert backend.clicks() == 50
    assert result.counters.clicks == 50 and result.counters.actions == 50
    assert result.reason == StopReason.CLICKS_REACHED and result.state == State.COMPLETED


def test_double_click_never_overshoots_exact_clicks(engine, backend):
    macro = click_macro(5)
    macro.actions[0].clicks = 2
    result = run_to_end(engine, macro)
    assert backend.clicks() == 5 and result.counters.clicks == 5
    assert result.counters.double_clicks == 2  # two double-clicks, then one single click


def test_max_actions_counts_actions_not_clicks(engine, backend):
    macro = click_macro(None, max_actions=4)
    macro.actions[0].clicks = 2
    result = run_to_end(engine, macro)
    assert result.counters.actions == 4 and backend.clicks() == 8


def test_key_press_repeats_with_gaps_between_presses_only(engine, backend):
    macro = Macro(
        name="m", actions=[Action("key_press", key="a", count=3, gap_ms=60)],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    result = run_to_end(engine, macro)
    assert [c[2] for c in backend.calls if c[0] == "key" and c[1] == "a"] == [True, False] * 3
    assert result.counters.keys == 3 and result.counters.actions == 1
    assert 0.11 <= result.elapsed_s < 0.5  # two gaps, none after the last press


def test_macro_cycles(engine, backend):
    macro = Macro(
        name="m", actions=[Action("key_press", key="a"), Action("key_combo", keys=["ctrl", "c"])],
        stop=StopConditions(max_cycles=3), target=Target("window", title="Target"),
    )  # fmt: skip
    result = run_to_end(engine, macro)
    assert result.counters.cycles == 3 and result.counters.actions == 6 and result.reason == StopReason.CYCLES_REACHED
    names = [c[1] for c in backend.calls if c[0] == "key" and c[2]]
    assert names == ["a", "ctrl", "c"] * 3
    assert not backend.held_keys


def test_duration_limit(engine):
    result = run_to_end(engine, click_macro(None, ms=5, max_duration_ms=150))
    assert result.reason == StopReason.DURATION_REACHED
    assert 0.12 <= result.elapsed_s < 0.6


def test_pause_is_not_counted_as_active_time(engine, backend):
    engine.start(click_macro(None, ms=5, max_duration_ms=400))
    time.sleep(0.1)
    assert engine.pause()
    assert engine.wait_for_state(State.PAUSED_MANUAL)
    time.sleep(0.5)  # longer than the whole duration limit
    assert engine.state == State.PAUSED_MANUAL
    frozen = backend.clicks()
    time.sleep(0.1)
    assert backend.clicks() == frozen  # nothing is injected while paused
    engine.resume()
    result = engine.wait(5)
    assert result.reason == StopReason.DURATION_REACHED
    assert result.elapsed_s >= 0.38  # 0.4 s of *active* time, the 0.6 s of pause excluded


def test_no_burst_after_pause(engine, backend):
    engine.start(click_macro(None, ms=20))
    time.sleep(0.15)
    engine.pause()
    engine.wait_for_state(State.PAUSED_MANUAL)
    time.sleep(0.3)  # 15 intervals would be "late"
    before = backend.clicks()
    engine.resume()
    time.sleep(0.1)
    engine.stop()
    engine.wait(2)
    assert backend.clicks() - before <= 8  # ~5 expected; a catch-up burst would be 15+


def test_countdown_then_run(engine, backend):
    macro = click_macro(2)
    macro.countdown_ms = 150
    engine.start(macro)
    assert engine.state == State.COUNTDOWN
    assert 0 < engine.snapshot().countdown_s <= 0.15
    time.sleep(0.05)
    assert backend.clicks() == 0
    assert engine.wait(5).counters.clicks == 2


def test_stop_during_countdown(engine, backend):
    macro = click_macro(2)
    macro.countdown_ms = 60_000
    engine.start(macro)
    time.sleep(0.05)
    assert engine.stop()
    result = engine.wait(2)
    assert result.reason == StopReason.USER and backend.clicks() == 0


def test_stop_interrupts_long_delay(engine):
    macro = click_macro(None, ms=3_600_000)
    engine.start(macro)
    time.sleep(0.1)
    started = time.monotonic()
    engine.emergency_stop()
    result = engine.wait(2)
    assert result.reason == StopReason.EMERGENCY and time.monotonic() - started < 1


def test_stop_during_hold_releases_button(engine, backend):
    macro = Macro(
        name="hold", actions=[Action("mouse_down"), Action("wait", duration_ms=60_000)],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    engine.start(macro)
    time.sleep(0.15)
    assert "left" in backend.held_buttons
    engine.stop()
    engine.wait(2)
    assert not backend.held_buttons and not engine._held


def test_focus_loss_pauses_and_resumes_without_replaying(engine, backend):
    macro = Macro(
        name="seq", actions=[Action("key_down", key="shift"), Action("key_press", key="a", gap_ms=0, count=1),
                             Action("wait", duration_ms=300), Action("key_up", key="shift"),
                             Action("key_sequence", keys=list("bcd"), gap_ms=20)],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    engine.start(macro)
    time.sleep(0.1)
    backend.focus(2)  # focus lost while shift is held and the wait runs
    assert engine.wait_for_state(State.PAUSED_FOCUS)
    assert not backend.held_keys  # held input released immediately
    assert engine.snapshot().pause_reason == "focus_lost"
    time.sleep(0.4)
    backend.focus(1)
    result = engine.wait(5)
    assert result.reason == StopReason.CYCLES_REACHED
    presses = [c[1] for c in backend.calls if c[0] == "key" and c[2]]
    assert presses.count("a") == 1  # "a" was already done: never replayed
    assert presses.count("shift") == 2  # shift held again after the focus came back
    assert [p for p in presses if p in "bcd"] == ["b", "c", "d"]
    assert not backend.held_keys


def test_pause_mid_sequence_continues_with_the_next_key(engine, backend):
    macro = Macro(
        name="seq", actions=[Action("key_sequence", keys=list("abcdef"), gap_ms=40)],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    engine.start(macro)
    time.sleep(0.09)
    backend.focus(2)
    engine.wait_for_state(State.PAUSED_FOCUS)
    time.sleep(0.1)
    backend.focus(1)
    engine.wait(5)
    assert [c[1] for c in backend.calls if c[0] == "key" and c[2]] == list("abcdef")


def test_manual_pause_while_focus_lost_then_resume_waits_for_focus(engine, backend):
    engine.start(click_macro(None, ms=5))
    time.sleep(0.05)
    backend.focus(2)
    engine.wait_for_state(State.PAUSED_FOCUS)
    engine.pause()
    assert engine.wait_for_state(State.PAUSED_MANUAL)
    engine.resume()
    assert engine.wait_for_state(State.PAUSED_FOCUS)
    backend.focus(1)
    assert engine.wait_for_state(State.RUNNING)
    engine.stop()
    engine.wait(2)


def test_target_closed_is_a_definitive_error(engine, backend):
    engine.start(click_macro(None, ms=5))
    time.sleep(0.05)
    backend.remove_window(1)
    result = engine.wait(3)
    assert result.state == State.ERROR and result.reason == StopReason.TARGET_CLOSED
    time.sleep(0.05)
    count = backend.clicks()
    backend.add_window(1, "Target", "target.exe")
    backend.focus(1)
    time.sleep(0.1)
    assert backend.clicks() == count  # a stopped automation never resumes by itself


def test_session_lock_stops(engine, backend):
    engine.start(click_macro(None, ms=5))
    time.sleep(0.05)
    backend.locked = True
    result = engine.wait(3)
    assert result.reason == StopReason.SESSION_LOCKED and result.state == State.ERROR


def test_injection_failure_releases_inputs_and_errors(engine, backend):
    macro = Macro(
        name="m", actions=[Action("key_combo", keys=["ctrl", "shift", "x"])],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    backend.fail_after = 2  # ctrl and shift go down, the third injection fails
    result = run_to_end(engine, macro)
    assert result.state == State.ERROR and result.reason == StopReason.INPUT_ERROR
    # release itself fails too because every injection now fails: reported, not hidden
    assert "could not be released" in result.message


def test_injection_failure_releases_when_release_works(engine, backend):
    macro = Macro(
        name="m", actions=[Action("key_combo", keys=["ctrl", "shift", "x"])],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    calls = {"n": 0}

    def hook(call):
        calls["n"] += 1

    backend.hook = hook
    real_key = backend.key

    def key(spec, down):
        if spec.name == "x" and down:
            from octotap.backend import InputError

            raise InputError("blocked")
        real_key(spec, down)

    backend.key = key  # type: ignore[method-assign]
    result = run_to_end(engine, macro)
    assert result.reason == StopReason.INPUT_ERROR
    assert not backend.held_keys  # ctrl and shift were released


def test_only_one_run_at_a_time(engine):
    engine.start(click_macro(None, ms=10))
    with pytest.raises(EngineBusy):
        engine.start(click_macro(3))
    with pytest.raises(EngineBusy):
        engine.arm(click_macro(3))
    engine.stop()
    engine.wait(2)


def test_invalid_macro_is_refused(engine):
    with pytest.raises(ValidationError):
        engine.start(Macro(name="", actions=[]))


def test_target_not_found(engine):
    result = run_to_end(engine, click_macro(3, target=Target("window", title="Nope")))
    assert result.reason == StopReason.TARGET_NOT_FOUND and result.state == State.ERROR


def test_active_window_at_start_is_locked(engine, backend):
    macro = click_macro(None, ms=5, target=Target("active"))
    engine.start(macro)
    time.sleep(0.05)
    assert engine.state == State.RUNNING
    backend.focus(2)
    assert engine.wait_for_state(State.PAUSED_FOCUS)
    engine.stop()
    engine.wait(2)


def test_app_target_matches_process_windows(engine, backend):
    backend.add_window(3, "Second", "target.exe")
    backend.focus(3)
    macro = click_macro(3, target=Target("app", process="TARGET.exe"))
    assert run_to_end(engine, macro).counters.clicks == 3


def test_click_outside_target_pauses_instead_of_clicking_elsewhere(engine, backend):
    macro = click_macro(None, ms=5)
    macro.actions[0].position = Position("points", points=[(1100, 200)])  # inside "Other", not the target
    engine.start(macro)
    assert engine.wait_for_state(State.PAUSED_FOCUS)
    assert engine.snapshot().pause_reason == "pointer_outside"
    assert backend.clicks() == 0
    engine.stop()
    engine.wait(2)


def test_window_relative_position(engine, backend):
    macro = click_macro(2)
    macro.actions[0].position = Position("points", points=[(10, 20)], relative=True)
    run_to_end(engine, macro)
    assert [c for c in backend.calls if c[0] == "move"][0] == ("move", 110, 120)  # client origin (100, 100)


def test_points_are_used_in_turn_and_area_stays_inside(engine, backend):
    macro = click_macro(4)
    macro.actions[0].position = Position("points", points=[(200, 200), (300, 300)])
    run_to_end(engine, macro)
    assert [c[1:] for c in backend.calls if c[0] == "move"] == [(200, 200), (300, 300)] * 2
    backend.calls.clear()
    macro.actions[0].position = Position("area", area=(300, 300, 20, 10))
    run_to_end(engine, macro)
    assert all(300 <= c[1] < 320 and 300 <= c[2] < 310 for c in backend.calls if c[0] == "move")


def test_off_screen_point_is_an_error_not_a_click(engine, backend):
    macro = click_macro(2)
    macro.actions[0].position = Position("points", points=[(5000, 5000)])
    backend.add_window(9, "Wide", "target.exe", rect=(0, 0, 6000, 6000))
    backend.focus(9)
    macro.target = Target("window", title="Wide")
    result = run_to_end(engine, macro)
    assert result.reason == StopReason.OFF_SCREEN and backend.clicks() == 0


def test_dry_run_injects_nothing(engine, backend):
    macro = click_macro(10, target=Target("window", title="Does not exist"))
    result = run_to_end(engine, macro, dry_run=True)
    assert backend.calls == [] and result.dry_run and result.counters.clicks == 10
    assert len(engine.simulation_log) > 0


def test_type_text_uses_characters_and_special_keys(engine, backend):
    macro = Macro(
        name="t", actions=[Action("type_text", text="Aé!\n")], stop=StopConditions(max_cycles=1),
        target=Target("window", title="Target"),
    )  # fmt: skip
    run_to_end(engine, macro)
    assert backend.typed() == "Aé!"
    assert ("key", "enter", True) in backend.calls


def test_hold_trigger_release_stops(engine):
    macro = click_macro(None, ms=5)
    macro.trigger.kind, macro.trigger.hotkey = "hold", "F9"
    engine.start(macro)
    time.sleep(0.05)
    engine.trigger_released()
    assert engine.wait(2).reason == StopReason.TRIGGER_RELEASED


def test_first_condition_reached_wins(engine):
    result = run_to_end(engine, click_macro(1000, ms=5, max_duration_ms=100))
    assert result.reason == StopReason.DURATION_REACHED


def test_state_changes_are_valid_and_complete(backend):
    seen = []
    e = Engine(backend, poll_s=0.01, on_state=lambda old, new: seen.append(new))
    macro = click_macro(2)
    macro.countdown_ms = 30
    e.start(macro)
    e.wait(3)
    assert seen == [State.COUNTDOWN, State.RUNNING, State.STOPPING, State.COMPLETED]
    e.acknowledge()
    assert e.state == State.IDLE


def test_arm_disarm_and_start_armed(engine):
    engine.arm(click_macro(2))
    assert engine.state == State.ARMED
    engine.disarm()
    assert engine.state == State.IDLE
    engine.arm(click_macro(2))
    engine.start()
    assert engine.wait(3).counters.clicks == 2


def test_rapid_state_changes_do_not_break(engine, backend):
    engine.start(click_macro(None, ms=2))
    for _ in range(30):
        engine.pause()
        engine.resume()
    engine.pause()
    engine.wait_for_state(State.PAUSED_MANUAL)
    engine.stop()
    result = engine.wait(3)
    assert result is not None and not backend.held_buttons


def test_no_thread_left_after_runs(backend):
    before = threading.active_count()
    for _ in range(5):
        e = Engine(backend, poll_s=0.01)
        e.start(click_macro(3))
        e.wait(3)
    time.sleep(0.1)
    assert threading.active_count() <= before


def test_shutdown_during_run_releases_everything(backend):
    e = Engine(backend, poll_s=0.01)
    macro = Macro(
        name="h", actions=[Action("key_down", key="a"), Action("wait", duration_ms=60_000)],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    e.start(macro)
    time.sleep(0.1)
    assert backend.held_keys
    e.shutdown()
    assert not backend.held_keys and e.state in (State.COMPLETED, State.ERROR)


def test_random_interval_stays_in_bounds(engine, backend):
    macro = click_macro(8)
    macro.interval = Interval(mode="random", min_ms=5, max_ms=15)
    result = run_to_end(engine, macro)
    assert result.counters.clicks == 8


def test_stall_stops_run(backend):
    clock = {"jump": 0.0}
    e = Engine(backend, poll_s=0.01, monotonic=lambda: time.monotonic() + clock["jump"])
    e.start(click_macro(None, ms=5))
    time.sleep(0.05)
    clock["jump"] = 60.0  # the machine "slept" for a minute
    assert e.wait(3).reason == StopReason.SYSTEM_SUSPENDED


def test_active_target_refuses_octotap_itself(engine, backend):
    backend.add_window(9, "OctoTap", "octotap.exe", own=True)
    backend.focus(9)
    engine.start(click_macro(5, target=Target("active")))
    result = engine.wait(2)
    assert result.state == State.ERROR and result.reason == StopReason.OWN_WINDOW
    assert backend.clicks() == 0


def test_stop_after_resume_releases_keys_held_again(engine, backend):
    macro = Macro(
        name="held", actions=[Action("key_down", key="shift"), Action("wait", duration_ms=60_000)],
        stop=StopConditions(max_cycles=1), target=Target("window", title="Target"),
    )  # fmt: skip
    engine.start(macro)
    time.sleep(0.15)
    backend.focus(2)
    assert engine.wait_for_state(State.PAUSED_FOCUS)
    backend.focus(1)
    assert engine.wait_for_state(State.RUNNING)
    time.sleep(0.1)
    assert "shift" in backend.held_keys  # pressed again after the pause
    engine.stop()
    engine.wait(2)
    assert not backend.held_keys
