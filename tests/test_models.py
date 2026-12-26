"""Models: validation, JSON codec, keys and coordinates."""

from __future__ import annotations

import json

import pytest

from octotap import coords, keys
from octotap.machine import TRANSITIONS, InvalidTransition, State, StateMachine
from octotap.models import (
    Action,
    Interval,
    Macro,
    Position,
    StopConditions,
    Target,
    Trigger,
    ValidationError,
    dump,
    from_ms,
    load,
    macro_from_dict,
    to_ms,
    validate_action,
    validate_macro,
)  # fmt: skip


def good() -> Macro:
    return Macro(name="m", actions=[Action("mouse_click"), Action("key_press", key="a")])


def test_valid_macro_has_no_problem():
    assert validate_macro(good()) == []


@pytest.mark.parametrize(
    "mutate, text",
    [
        (lambda m: setattr(m, "name", " "), "name"),
        (lambda m: setattr(m, "actions", []), "at least one action"),
        (lambda m: m.actions.append(Action("bogus")), "unknown action kind"),
        (lambda m: setattr(m.actions[0], "button", "side"), "button"),
        (lambda m: setattr(m.actions[0], "clicks", 3), "clicks"),
        (lambda m: setattr(m.actions[1], "key", "nokey"), "unknown key"),
        (lambda m: setattr(m.actions[1], "count", 0), "count"),
        (lambda m: setattr(m, "interval", Interval(mode="random", min_ms=9, max_ms=2)), "minimum interval exceeds"),
        (lambda m: setattr(m, "interval", Interval(mode="rate", per_second=5000)), "rate"),
        (lambda m: setattr(m, "countdown_ms", -1), "countdown"),
        (lambda m: setattr(m, "stop", StopConditions(max_clicks=0)), "max_clicks"),
        (lambda m: setattr(m, "stop", StopConditions(end_time="tomorrow")), "end_time"),
        (lambda m: setattr(m, "stop", StopConditions(max_duration_ms=10**12)), "max_duration"),
        (lambda m: setattr(m, "target", Target("app")), "process name"),
        (lambda m: setattr(m, "trigger", Trigger("hotkey", "A")), "hotkey"),
        (lambda m: setattr(m, "stop", StopConditions(until_release=True)), "hold trigger"),
        (lambda m: setattr(m, "kind", "autotap"), "exactly one action"),
    ],
)
def test_invalid_macro_is_reported(mutate, text):
    m = good()
    mutate(m)
    assert any(text in p for p in validate_macro(m))


def test_action_specific_rules():
    assert validate_action(Action("scroll"), "a")  # nothing to scroll
    assert validate_action(Action("mouse_move"), "a")  # absolute move needs a position
    assert validate_action(Action("mouse_drag"), "a")  # needs a drop position
    assert validate_action(Action("type_text", text="a\x00"), "a")
    assert validate_action(Action("type_text", text="é\n\t"), "a") == []
    assert validate_action(Action("wait"), "a")
    assert validate_action(Action("mouse_click", position=Position("area", area=(0, 0, 0, 5))), "a")
    assert validate_action(Action("key_combo", keys=[]), "a")


def test_json_roundtrip_is_lossless():
    m = good()
    m.actions[0].position = Position("points", [(1, -2), (3, 4)], relative=True)
    m.actions.append(
        Action("mouse_drag", position=Position("points", [(0, 0)]), to_position=Position("points", [(9, 9)]))
    )
    m.stop = StopConditions(max_clicks=5, end_time="2030-01-01T10:00")
    again = macro_from_dict(json.loads(json.dumps(dump(m))))
    assert dump(again) == dump(m)
    assert again.actions[0].position.points == [(1, -2), (3, 4)]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(bogus=1),
        lambda d: d["actions"][0].update(code="print(1)"),
        lambda d: d["actions"][0].update(clicks="2"),
        lambda d: d["actions"][0].update(kind="python"),
        lambda d: d.update(actions="x"),
        lambda d: d["stop"].update(max_clicks=True),
        lambda d: d["actions"][0]["position"].update(points=[[1]]),
    ],
)
def test_import_refuses_anything_but_data(mutate):
    d = dump(good())
    mutate(d)
    with pytest.raises(ValidationError):
        macro_from_dict(d)


@pytest.mark.parametrize(("value", "expected"), [(3, 3), (3.0, 3), (3.5, None), (True, None), ("3", None)])
def test_integer_fields_accept_whole_numbers_only(value, expected):
    data = {"max_clicks": value}
    if expected is None:
        with pytest.raises(ValidationError):
            load(StopConditions, data)
    else:
        result = load(StopConditions, data).max_clicks
        assert result == expected and type(result) is int


def test_units():
    assert to_ms(2, "min") == 120_000 and to_ms(1.5, "h") == 5_400_000
    assert from_ms(90_000) == (1.5, "min") and from_ms(120_000) == (2.0, "min") and from_ms(250) == (250, "ms")


def test_interval_modes():
    import random

    rng = random.Random(1)
    assert Interval(mode="rate", per_second=20).pick_ms(rng) == 50
    assert all(10 <= Interval(mode="random", min_ms=10, max_ms=20).pick_ms(rng) <= 20 for _ in range(50))
    assert Interval(ms=7).pick_ms(rng) == 7


def test_state_machine_transitions():
    seen = []
    machine = StateMachine(lambda old, new: seen.append((old, new)))
    machine.go(State.RUNNING)
    machine.go(State.PAUSED_FOCUS)
    machine.go(State.PAUSED_MANUAL)
    machine.go(State.RUNNING)
    machine.go(State.STOPPING)
    machine.go(State.COMPLETED)
    assert len(seen) == 6
    for bad in (State.PAUSED_MANUAL, State.STOPPING, State.RUNNING if False else State.ERROR):
        with pytest.raises(InvalidTransition):
            machine.go(bad)
    machine.go(State.COMPLETED)  # same state: no-op


def test_every_state_can_reach_a_resting_state():
    resting = {State.IDLE, State.COMPLETED, State.ERROR}
    for start in State:
        seen, frontier = {start}, [start]
        while frontier:
            for nxt in TRANSITIONS[frontier.pop()]:
                if nxt not in seen:
                    seen.add(nxt)
                    frontier.append(nxt)
        assert seen & resting, start


def test_keys_and_combos():
    assert keys.resolve_key("Ctrl").vk == 0x11 and keys.resolve_key("F6").vk == 0x75
    assert keys.resolve_key("é").char == "é" and keys.resolve_key("a").vk == ord("A")
    assert keys.resolve_key("num7").vk == 0x67 and keys.resolve_key("Del").extended
    assert not keys.is_valid_key("nope")
    assert keys.parse_combo("ctrl + alt + f6").text == "Ctrl+Alt+F6"
    assert keys.parse_combo("shift+F6").mods == {"shift"}
    for bad in ("", "a", "Ctrl", "Shift+a", "Ctrl+Shift", "Ctrl+nope"):
        with pytest.raises(keys.ComboError):
            keys.parse_combo(bad)


def test_multi_monitor_negative_coordinates_and_normalization():
    left, main, right = (
        coords.Monitor(-1920, 6, 0, 1086),
        coords.Monitor(0, 0, 1920, 1080),
        coords.Monitor(1920, 6, 3840, 1086, 1.5),
    )
    ms = [left, main, right]
    assert coords.virtual_screen(ms) == (-1920, 0, 3840, 1086)
    assert coords.on_screen(-1, 500, ms) and not coords.on_screen(-1921, 500, ms) and not coords.on_screen(-5, 2, ms)
    assert coords.monitor_at(2000, 100, ms).scale == 1.5
    assert coords.to_normalized(-1920, 0, ms) == (0, 0) and coords.to_normalized(3839, 1085, ms) == (65535, 65535)
    for point in [(-1920, 6), (-1, 500), (1919, 1079), (2500, 800)]:
        back = coords.from_normalized(*coords.to_normalized(*point, ms), ms)
        assert abs(back[0] - point[0]) <= 1 and abs(back[1] - point[1]) <= 1


def test_resolve_point_modes():
    import random

    rng = random.Random(3)
    cursor = (7, 8)
    assert coords.resolve_point(Position(), origin=None, cursor=cursor, rng=rng, index=0) == cursor
    pts = Position("points", [(1, 2), (3, 4)], relative=True)
    assert coords.resolve_point(pts, origin=(100, 200), cursor=cursor, rng=rng, index=3) == (103, 204)
    area = Position("area", area=(10, 10, 5, 5))
    for _ in range(100):
        x, y = coords.resolve_point(area, origin=None, cursor=cursor, rng=rng, index=0)
        assert 10 <= x < 15 and 10 <= y < 15
    assert coords.path_points((0, 0), (10, 0), 5)[-1] == (10, 0)
