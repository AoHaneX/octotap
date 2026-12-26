"""Clicks every enabled button on every page (dialogs auto-answered): any exception in a slot fails the test.

pytest-qt turns an unhandled exception raised inside a Qt slot into a test failure, so this finds the crashes a
person would meet by pressing buttons in an unusual order or state.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QAbstractButton, QDialog, QFileDialog, QMessageBox, QWidget
from test_ui import window  # noqa: F401  (fixture)

from octotap.machine import ACTIVE_STATES  # noqa: E402


def stop_runs(win) -> None:
    if win.service.engine.state in ACTIVE_STATES:
        win.service.engine.emergency_stop()
        win.service.engine.wait(1)


SKIP = {"close_button", "minimize_button", "estop"}


def buttons(root: QWidget) -> list[QAbstractButton]:
    return [b for b in root.findChildren(QAbstractButton) if b.isVisibleTo(root) and b.isEnabled()]


@pytest.fixture
def answered(monkeypatch):
    """Every blocking dialog is answered at once; nothing waits for a person."""
    from octotap.ui import widgets

    answers = {"exec": 0}
    monkeypatch.setattr(QDialog, "exec", lambda self: answers["exec"])
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(widgets.ScreenPicker, "start", lambda self: None)
    return answers


@pytest.mark.parametrize("accept", [0, 1], ids=["dialogs cancelled", "dialogs accepted"])
def test_clicking_every_button_never_raises(window, qtbot, answered, accept):  # noqa: F811
    answered["exec"] = accept
    clicked: list[str] = []
    for index in range(len(window.pages)):
        window.show_page(index)
        qtbot.wait(40)
        for button in buttons(window.pages[index]):
            if button.objectName() in SKIP or button in (window.menu_button, window.estop):
                continue
            if button.isCheckable() and button.text() in ("Sauvegarder et fermer",):
                continue
            clicked.append(button.text() or button.objectName())
            button.click()
            qtbot.wait(10)
            stop_runs(window)  # a Start button may have launched a run
    # the macro editor pop-up and its tabs
    page = window.macros
    page.new_macro()
    page.show_editor()
    for tab in range(page.tabs.count()):
        page.tabs.setCurrentIndex(tab)
        for button in buttons(page.dialog):
            if button is page.close_button:
                continue
            button.click()
            qtbot.wait(10)
            stop_runs(window)
    page.dialog.hide()
    window.show_page(0)
    assert len(clicked) > 25, clicked  # the walk really covered the pages


def test_random_values_in_the_autoclicker_never_raise(window, qtbot, answered):  # noqa: F811
    """Odd values in every field, then Start: a warning is fine, an exception is not."""
    import random

    rng = random.Random(7)
    q = window.quick
    texts = ["", "0", "-5", "abc", "1e9", "99999999999999", "0.001", "3", "100", " "]
    for _ in range(150):
        for field in (q.every, q.times, q.countdown, q.hold, q.vary_percent):
            field.setText(rng.choice(texts))
        for combo in (q.choice_box, q.kind, q.position, q.unit, q.repeat, q.target_mode):
            if combo.count():
                combo.setCurrentIndex(rng.randrange(combo.count()))
        q.vary.setChecked(rng.random() < 0.5)
        if rng.random() < 0.5:
            q.key_capture.set_key(rng.choice(["", "e", "space", "nonsense", "f13"]))
        q.countdown.setText("0")
        q.toggle()
        if window.service.engine.state in ACTIVE_STATES:
            window.service.engine.emergency_stop()
            window.service.engine.wait(1)
        qtbot.wait(5)
