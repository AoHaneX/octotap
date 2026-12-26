"""Recorder: conversion of physical events to actions, simplification, exclusions and replay."""

from __future__ import annotations

from octotap.backend import InputEvent
from octotap.recorder import Recorder, RecorderOptions, looks_sensitive, simplify_path

A, SHIFT, CTRL, F6 = 0x41, 0xA0, 0xA2, 0x75


def key(vk, down, t):
    return InputEvent("key", down, vk, t=t)


def button(name, down, x, y, t):
    return InputEvent("button", down, button=name, x=x, y=y, t=t)


def record(events, **opt):
    r = Recorder(RecorderOptions(**opt), {F6})
    r.start()
    for e in events:
        r.feed(e)
    return r.stop()


def test_key_press_and_combo_with_delays():
    actions = record(
        [
            key(A, True, 1.0),
            key(A, False, 1.05),
            key(CTRL, True, 2.0),
            key(A, True, 2.1),
            key(A, False, 2.15),
            key(CTRL, False, 2.2),
        ]
    )
    assert [a.kind for a in actions] == ["key_press", "key_combo"]
    assert actions[1].keys == ["ctrl", "a"] and actions[1].delay_before_ms == 950
    assert actions[0].delay_before_ms == 0


def test_lone_modifier_and_autorepeat():
    actions = record(
        [
            key(SHIFT, True, 0),
            key(SHIFT, False, 0.1),
            key(A, True, 1),
            key(A, True, 1.03),
            key(A, True, 1.06),
            key(A, False, 1.1),
        ]
    )
    assert [a.kind for a in actions] == ["key_press"]


def test_long_key_hold_keeps_down_and_up():
    actions = record([key(A, True, 0), key(A, False, 2)])
    assert [a.kind for a in actions] == ["key_down", "key_up"] and actions[1].delay_before_ms == 2000


def test_clicks_double_click_and_drag():
    ev = [
        button("left", True, 10, 10, 0),
        button("left", False, 10, 10, 0.05),
        button("left", True, 11, 10, 0.2),
        button("left", False, 11, 10, 0.25),
        button("right", True, 50, 50, 1),
        button("right", False, 50, 50, 1.05),
        button("left", True, 5, 5, 2),
        button("left", False, 300, 5, 2.5),
    ]
    a = record(ev)
    assert [(x.kind, x.clicks, x.button) for x in a[:2]] == [("mouse_click", 2, "left"), ("mouse_click", 1, "right")]
    assert a[2].kind == "mouse_drag" and a[2].to_position.points == [(300, 5)] and a[2].duration_ms == 500


def test_scroll_merges_and_keeps_position():
    ev = [
        InputEvent("wheel", x=5, y=6, dy=1, t=0),
        InputEvent("wheel", x=5, y=6, dy=1, t=0.1),
        InputEvent("wheel", x=5, y=6, dy=-1, t=0.15),
    ]
    a = record(ev)
    assert [x.dy for x in a] == [2, -1] and a[0].position.points == [(5, 6)]


def test_mouse_moves_are_simplified_and_optional():
    line = [InputEvent("move", x=i, y=i, t=i * 0.04) for i in range(200)]
    assert record(line) == []  # moves are off by default
    simplified = record(line, moves=True)
    assert 1 <= len(simplified) <= 3 and simplified[-1].position.points == [(199, 199)]
    corner = [InputEvent("move", x=i, y=0, t=i * 0.04) for i in range(100)] + [
        InputEvent("move", x=99, y=i, t=4 + i * 0.04) for i in range(100)
    ]
    assert 3 <= len(record(corner, moves=True)) <= 6


def test_move_leading_to_a_click_is_not_duplicated():
    ev = [
        InputEvent("move", x=1, y=1, t=0),
        InputEvent("move", x=100, y=100, t=0.5),
        button("left", True, 100, 100, 0.6),
        button("left", False, 100, 100, 0.65),
    ]
    kinds = [a.kind for a in record(ev, moves=True)]
    assert kinds == ["mouse_move", "mouse_click"]


def test_control_hotkey_is_not_recorded_and_pause_time_excluded():
    r = Recorder(RecorderOptions(), {F6})
    r.start()
    r.feed(key(F6, True, 98.5))
    r.feed(key(F6, False, 98.55))
    r.feed(key(A, True, 99.0))
    r.feed(key(A, False, 99.05))
    r._clock = lambda: 100.0
    r.pause()
    r.feed(key(A, True, 103.0))  # ignored while paused
    r._clock = lambda: 110.0
    r.resume()
    r.feed(key(A, True, 111.0))
    r.feed(key(A, False, 111.05))
    actions = r.stop()
    assert [a.kind for a in actions] == ["key_press", "key_press"]
    assert actions[1].delay_before_ms == 1950  # 11.95 s of wall time minus the 10 s of pause


def test_nothing_is_recorded_outside_a_session():
    r = Recorder()
    r.feed(key(A, True, 0))
    r.start()
    r.stop()
    r.feed(key(A, True, 1))
    assert r.event_count == 0 and r.stop() == []


def test_cancel_discards_and_sensitive_keys_are_skipped():
    r = Recorder()
    r.start()
    r.feed(key(A, True, 0), sensitive=True)
    r.feed(key(A, False, 0.1), sensitive=True)
    assert r.skipped_sensitive == 2 and r.event_count == 0
    r.feed(key(A, True, 1))
    r.cancel()
    assert r.stop() == []


def test_delays_can_be_turned_off():
    ev = [key(A, True, 0), key(A, False, 0.05), key(A, True, 5), key(A, False, 5.05)]
    assert [a.delay_before_ms for a in record(ev, delays=False)] == [0, 0]


def test_sensitive_titles_and_path_helper():
    assert (
        looks_sensitive("Connexion - Banque") and looks_sensitive("Enter Password") and not looks_sensitive("Notepad")
    )
    assert simplify_path([(0, 0, 0), (1, 5, 0), (2, 10, 0)], 1) == [(0, 0, 0), (2, 10, 0)]
