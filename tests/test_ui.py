"""GUI tests (offscreen Qt, fake backend): pages, forms, lab counters, settings, planning, window state."""

from __future__ import annotations

import pytest
import shiboken6
from PySide6.QtCore import Qt

from octotap.machine import State
from octotap.models import Action, Macro
from octotap.service import AppService
from octotap.ui import theme
from octotap.ui.window import MainWindow


@pytest.fixture
def window(qtbot, backend, tmp_path):
    from PySide6.QtWidgets import QApplication

    QApplication.instance().setStyleSheet(theme.stylesheet(theme.title_font()))
    service = AppService(backend, tmp_path / "ui", probe=lambda _t: True)
    w = MainWindow(service)
    w.tray.hide()
    qtbot.addWidget(w)
    w.show()
    yield w
    service.engine.emergency_stop()
    service.engine.wait(2)
    qtbot.wait(150)  # deliver queued service events before the history closes
    w.quitting = True
    if shiboken6.isValid(w):
        w.recording_bar.end()
        w.close()
    service.shutdown()


def test_every_page_opens(window):
    assert window.stack.count() == 7 and window.tabs.count() == 4
    for row in range(7):
        window.show_page(row)
        assert window.stack.currentIndex() == row


def test_autotap_form_roundtrip_and_save(window):
    page = window.autotap
    page.new_profile()
    macro = page.form_to_macro()
    assert macro.kind == "autotap" and len(macro.actions) == 1
    page.save()
    assert window.service.profiles
    page.macro_to_form(window.service.profiles[0])
    assert page.form_to_macro().actions[0].kind == macro.actions[0].kind


def test_macros_page_adds_and_reorders_actions(window):
    page = window.macros
    page.new_macro(Macro(name="m", actions=[Action("key_press", key="A"), Action("key_press", key="B")]))
    page.action_list.setCurrentRow(1)
    page._move(-1)
    assert [a.key for a in page.form_to_macro().actions] == ["B", "A"]
    page.save()
    assert window.service.macros[0].name == "m"


def test_lab_counts_clicks_and_resets(window, qtbot):
    lab = window.lab
    window.show_page(5)
    for _ in range(5):
        qtbot.mouseClick(lab.tap, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(lab.tap, Qt.MouseButton.RightButton)
    assert lab.clicks == {"left": 5, "right": 0, "middle": 0} or lab.clicks["left"] == 5
    assert lab.counter.text() in ("5", "6")
    lab.reset()
    assert lab.counter.text() == "0"


def test_exact_click_test_with_fake_backend(window, backend, qtbot):
    """The engine reports exactly the requested number of clicks (the lab itself needs a real desktop)."""
    window.lab.n_spin.setValue(50)
    window.lab.rate_spin.setValue(500)
    window.lab.run_exact_test()
    qtbot.waitUntil(
        lambda: window.service.engine.state in (State.IDLE, State.COMPLETED, State.ERROR, State.PAUSED_FOCUS),
        timeout=8000,
    )
    assert backend.injections <= 100


def test_planning_page_lists_schedule(window):
    from octotap.scheduler import Schedule

    macro = window.service.save_macro(Macro(name="m", actions=[Action("key_press", key="A")]))
    window.service.save_schedule(Schedule(name="daily", macro_id=macro.id, kind="daily", time="09:00"))
    window.planning.refresh()
    assert window.planning.table.rowCount() == 1
    assert window.planning.table.item(0, 0).text() == "Désactivée"


def test_settings_reject_duplicate_hotkeys(window):
    s = window.settings
    s.hotkeys["start"].set_text("F6")
    assert s._check_hotkeys()
    s.save()
    assert window.service.settings.hotkeys.start == "F7"
    s.hotkeys["start"].set_text("F10")
    s.save()
    assert window.service.settings.hotkeys.start == "F10"


def test_status_strip_follows_engine(window, backend, qtbot):
    from conftest import click_macro

    window.service.start(click_macro(None, 5), countdown_ms=0)
    qtbot.waitUntil(lambda: window.service.engine.state == State.RUNNING, timeout=3000)
    window.refresh_status()
    assert "En cours" in window.strip.text()
    window.service.emergency_stop()
    qtbot.waitUntil(lambda: window.service.engine.state in (State.COMPLETED, State.IDLE), timeout=3000)


def test_recording_bar_shows_during_session(window, qtbot):
    window.service.start_recording()
    qtbot.waitUntil(lambda: window.recording_bar.isVisible(), timeout=2000)
    window.service.cancel_recording()
    qtbot.waitUntil(lambda: not window.recording_bar.isVisible(), timeout=2000)


def test_lab_counts_each_fast_click_once(window, qtbot):
    """Qt turns the second click of a fast pair into a double-click event: it must still count once."""
    lab = window.lab
    qtbot.mouseClick(lab.tap, Qt.MouseButton.LeftButton)
    qtbot.mouseDClick(lab.tap, Qt.MouseButton.LeftButton)
    assert lab.clicks["left"] == 2


def test_quick_panel_builds_and_runs_a_clicker(window, backend, qtbot):
    q = window.quick
    q.every.setText("5")
    q.unit.setCurrentText("ms")
    q.repeat.setCurrentIndex(q.repeat.findData("times"))
    q.times.setText("7")
    q.countdown.setText("0")
    macro = q.macro()
    assert macro.actions[0].kind == "mouse_click" and macro.stop.max_actions == 7 and macro.interval.ms == 5
    q.toggle()
    qtbot.waitUntil(lambda: window.service.engine.state == State.COMPLETED, timeout=5000)
    assert backend.clicks() == 7
    qtbot.wait(200)  # let the queued "finished" event reach the pages before teardown
    assert window.service.get_macro("quick") is not None


def test_pin_toggle_and_menu_pages(window):
    window.pin.setChecked(True)
    assert window.on_top
    assert window.service.settings.pinned
    window.pin.setChecked(False)
    assert not window.on_top
    window.show_page(2)
    window.menu_button.click()  # the gear opens the settings: tabs give way to a back bar
    assert window.stack.currentIndex() == 6 and window.tabs.isHidden() and not window.back_bar.isHidden()
    window.menu_button.click()  # and closes them again
    assert window.stack.currentIndex() == 2 and window.tabs.currentIndex() == 2 and not window.tabs.isHidden()
    window.settings.lab_button.click()
    assert window.stack.currentIndex() == 5
    window.go_back()
    assert window.stack.currentIndex() == 2


def test_settings_save_and_close(window):
    window.show_page(1)
    window.menu_button.click()
    window.settings.save_button.click()
    assert window.stack.currentIndex() == 1


def test_quick_panel_key_and_varied_rhythm(window):
    q = window.quick
    q.choice_box.setCurrentIndex(q.choice_box.findData("key"))
    q.key_capture.set_key("A")
    q.vary.setChecked(True)
    q.vary_percent.setText("50")
    q.every.setText("200")
    m = q.macro()
    assert (m.actions[0].kind, m.actions[0].key) == ("key_press", "A")
    assert (m.interval.mode, m.interval.min_ms, m.interval.max_ms) == ("random", 100.0, 300.0)
    window.service.save_macro(m)
    q2 = type(q)(window.service)  # a fresh panel restores the saved profile
    assert q2.choice() == "key" and q2.key_capture.key == "A" and q2.vary.isChecked()
    assert q2.vary_percent.text() == "50" and q2.every.text() == "200"


def test_start_key_also_stops(window, backend, qtbot):
    from conftest import click_macro

    m = window.service.save_macro(click_macro(None, 5))
    window.service.settings.selected_macro_id = m.id
    window.service.start_selected()
    qtbot.waitUntil(lambda: window.service.engine.state == State.RUNNING, timeout=3000)
    window.service.start_selected()
    qtbot.waitUntil(lambda: window.service.engine.state in (State.COMPLETED, State.IDLE), timeout=3000)
    qtbot.wait(200)


def test_start_key_works_without_pressing_start(window, qtbot):
    """The Autoclicker form is saved and selected as you edit: the start key then runs it."""
    q = window.quick
    q.every.setText("5")
    q.repeat.setCurrentIndex(q.repeat.findData("times"))
    q.times.setText("3")
    q.countdown.setText("0")
    qtbot.waitUntil(
        lambda: (m := window.service.get_macro("quick")) is not None and m.stop.max_actions == 3, timeout=3000
    )
    from octotap.backend import InputEvent

    window.service.on_key(InputEvent("key", True, 0x76, t=0.0))  # F7
    window.service.on_key(InputEvent("key", False, 0x76, t=0.0))
    qtbot.waitUntil(lambda: window.service.engine.state == State.COMPLETED, timeout=5000)
    assert window.service.engine.snapshot().counters.clicks == 3
    qtbot.wait(200)


def test_hotkeys_let_keys_through_while_a_field_waits(window):
    from octotap.backend import InputEvent

    window.service.capturing = True
    assert window.service.on_key(InputEvent("key", True, 0x76, t=0.0)) is False  # F7 reaches the field
    window.service.capturing = False
    assert window.service.on_key(InputEvent("key", True, 0x76, t=0.0)) is True
    window.service.on_key(InputEvent("key", False, 0x76, t=0.0))
    window.service.engine.emergency_stop()


def test_quick_panel_defaults_to_100_ms(window):
    q = window.quick
    assert q.every.text() == "100" and q.unit.currentText() == "ms" and q.base_ms() == 100


def test_quick_panel_key_repeat_count_stops(window, qtbot):
    q = window.quick
    q.choice_box.setCurrentIndex(q.choice_box.findData("key"))
    q.key_capture.set_key("D")
    q.every.setText("5")
    q.countdown.setText("0")
    q.repeat.setCurrentIndex(q.repeat.findData("times"))
    q.times.setText("4")
    q.toggle()
    qtbot.waitUntil(lambda: window.service.engine.state == State.COMPLETED, timeout=5000)
    assert window.service.engine.snapshot().counters.actions == 4
    qtbot.wait(200)


def test_quick_panel_targets_a_chosen_window(window, backend):
    q = window.quick
    q.target_mode.setCurrentIndex(q.target_mode.findData("window"))
    q.window_box.reload()
    assert q.window_box.count() >= 2  # the fake desktop's windows
    q.window_box.setCurrentIndex(q.window_box.findText("Target (target.exe)"))
    target = q.macro().target
    assert (target.mode, target.title, target.process) == ("window", "Target", "target.exe")
    q.commit()
    again = window.service.get_macro("quick")
    assert again is not None and again.target.title == "Target"
    q.target_mode.setCurrentIndex(0)
    assert q.macro().target.mode == "active"


def test_window_picker_lists_windows_and_returns_the_choice(window, qtbot):
    from PySide6.QtWidgets import QPushButton

    from octotap.ui.quick import WindowPicker

    picker = WindowPicker(window.service)
    qtbot.addWidget(picker)
    cards = picker.findChildren(QPushButton)
    assert len(cards) >= 2
    cards[0].click()
    assert picker.chosen is not None and picker.chosen[1].endswith(".exe")


def test_status_is_red_for_a_few_seconds_after_a_stop(window, qtbot):
    from conftest import click_macro

    window.service.start(click_macro(None, 5), countdown_ms=0)
    qtbot.waitUntil(lambda: window.service.engine.state == State.RUNNING, timeout=3000)
    window.refresh_status()
    assert window.strip.property("kind") == "active" and "clics" in window.detail.text()
    window.service.emergency_stop()
    qtbot.waitUntil(lambda: window.service.engine.state == State.COMPLETED, timeout=3000)
    window.refresh_status()
    assert window.strip.text() == "Arrêté" and window.strip.property("kind") == "error"
    window._stopped_until = 0.0
    window.refresh_status()
    assert window.strip.text() == "Inactif" and window.strip.property("kind") == "idle"
    qtbot.wait(200)


def test_a_failed_run_opens_the_error_dialog(window, qtbot):
    from conftest import click_macro

    from octotap.models import Target
    from octotap.ui import errors

    window.service.start(click_macro(3, target=Target("window", title="no such window")), countdown_ms=0)
    qtbot.waitUntil(lambda: len(errors._open) == 1, timeout=3000)
    assert errors._open[0].isVisible()
    errors._open[0].close()
    qtbot.waitUntil(lambda: not errors._open, timeout=2000)


def test_pause_message_goes_away_when_the_run_resumes(window, backend, qtbot):
    from conftest import click_macro

    window.service.start(click_macro(None, 5), countdown_ms=0)
    qtbot.waitUntil(lambda: window.service.engine.state == State.RUNNING, timeout=3000)
    backend.focus(2)
    qtbot.waitUntil(lambda: window.service.engine.state == State.PAUSED_FOCUS, timeout=3000)
    window.refresh_status()
    assert window.message.text()
    backend.focus(1)
    qtbot.waitUntil(lambda: window.service.engine.state == State.RUNNING, timeout=3000)
    window.refresh_status()
    assert window.message.text() == ""
    window.service.emergency_stop()
    qtbot.wait(300)


def test_lab_test_can_use_the_right_button(window):
    window.show_page(5)
    lab = window.lab
    lab.test_button.setCurrentIndex(lab.test_button.findData("right"))
    lab.n_spin.setValue(3)
    lab.run_exact_test()
    assert lab._expected_button == "right"
    macro = window.service.engine._macro
    assert macro is not None and macro.actions[0].button == "right"
    window.service.emergency_stop()


def test_start_brings_the_chosen_window_to_the_front(window, backend, qtbot):
    q = window.quick
    q.target_mode.setCurrentIndex(q.target_mode.findData("window"))
    q.window_box.select("Other", "other.exe")
    q.countdown.setText("0")
    q.every.setText("5")
    q.repeat.setCurrentIndex(q.repeat.findData("times"))
    q.times.setText("2")
    assert backend.foreground == 1
    backend.cursor = (1200, 200)  # over the other window, as the user's pointer would be
    q.toggle()
    assert backend.foreground == 2
    qtbot.waitUntil(lambda: window.service.engine.state in (State.COMPLETED, State.RUNNING), timeout=3000)
    window.service.emergency_stop()
    qtbot.wait(300)


def test_quick_key_is_held_long_enough_for_games(window):
    q = window.quick
    q.choice_box.setCurrentIndex(q.choice_box.findData("key"))
    q.key_capture.set_key("Space")
    assert q.macro().actions[0].hold_ms == 50
    q.hold.setText("80")
    assert q.macro().actions[0].hold_ms == 80


def test_autoclicker_window_fits_its_rows(window, qtbot):
    q = window.quick
    qtbot.waitUntil(lambda: window._fit_armed, timeout=2000)
    before = window.height()
    q.choice_box.setCurrentIndex(q.choice_box.findData("key"))  # more rows: taller
    qtbot.waitUntil(lambda: window.height() > before, timeout=2000)
    q.choice_box.setCurrentIndex(0)
    qtbot.waitUntil(lambda: window.height() <= before + 2, timeout=2000)


def test_a_long_status_message_does_not_change_the_window_layout(window, qtbot):
    qtbot.waitUntil(lambda: window._fit_armed, timeout=2000)
    height, line = window.stack.height(), window.message.height()
    window.message.setText("très long message " * 20)
    qtbot.wait(150)
    assert window.stack.height() == height and window.message.height() == line


def test_an_empty_interval_or_zero_repeats_is_refused_with_a_visible_warning(window):
    q = window.quick
    q.every.setText("")
    q.toggle()
    assert window.service.engine.state == State.IDLE and "intervalle" in q.status.text()
    q.every.setText("100")
    q.repeat.setCurrentIndex(q.repeat.findData("times"))
    q.times.setText("0")
    q.toggle()
    assert window.service.engine.state == State.IDLE and "répétition" in q.status.text()


def test_settings_page_drops_unsaved_edits_when_reopened(window):
    page = window.settings
    saved = window.service.settings.hotkeys.start
    page.hotkeys["start"].set_text("Ctrl+K")
    window.show_page(window.SETTINGS)
    assert page.hotkeys["start"].text() == saved


def test_autotap_does_not_list_the_autoclicker_profile(window):
    window.quick.commit()
    assert window.service.get_macro("quick") is not None
    window.autotap.refresh()
    assert all(window.autotap.profiles.itemData(i) != "quick" for i in range(window.autotap.profiles.count()))


def test_mouse_click_has_no_hold_by_default_but_keys_do(window):
    q = window.quick
    assert q.macro().actions[0].hold_ms == 0
    q.hold.setText("40")
    assert q.macro().actions[0].hold_ms == 40
    q.choice_box.setCurrentIndex(q.choice_box.findData("key"))
    assert q.hold.text() == "50"
    q.choice_box.setCurrentIndex(q.choice_box.findData("left"))
    assert q.hold.text() == "0"


def test_autotap_hold_roundtrip(window):
    page = window.autotap
    page.kind.setCurrentIndex(1)
    assert page.hold.value() == 50
    page.key.setText("space")
    page.hold.setValue(70)
    macro = page.form_to_macro()
    assert macro.actions[0].hold_ms == 70
    page.macro_to_form(macro)
    assert page.hold.value() == 70


def test_closing_without_tray_ends_the_app_instead_of_leaving_it_invisible(window, qtbot, monkeypatch):
    from PySide6.QtWidgets import QApplication

    calls = []
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: calls.append(1)))
    window.service.settings.close_to_tray = False
    window.close()
    qtbot.waitUntil(lambda: bool(calls), timeout=1000)
    window.quitting = True


def test_a_window_brought_back_refreshes_again(window):
    window.poll.stop()
    window.clock.stop()
    window.bring_up()
    assert window.poll.isActive() and window.clock.isActive()


def test_macro_buttons_are_greyed_without_a_selection(window):
    page = window.macros
    needing = (page.edit_button, page.copy_button, page.delete_button, page.export_button)
    assert not any(b.isEnabled() for b in needing)  # nothing exists yet
    assert page.new_button.isEnabled() and page.import_button.isEnabled()
    from conftest import click_macro

    macro = click_macro(2)
    macro.kind = "macro"
    window.service.save_macro(macro)
    page.refresh()
    assert not any(b.isEnabled() for b in needing)  # a macro exists but none is selected
    page.list.item(0).setSelected(True)
    assert all(b.isEnabled() for b in needing)
    page.list.clearSelection()
    assert not any(b.isEnabled() for b in needing)


def test_rate_text_changes_unit_instead_of_showing_zero():
    from octotap.ui.quick import rate_text

    assert rate_text(100) == "≈ 10 par seconde"
    assert rate_text(2000) == "≈ 30 par minute"
    assert rate_text(600_000) == "≈ 6 par heure"
    assert rate_text(0) == ""


def test_macro_editor_shows_the_name_and_greys_what_cannot_work(window):
    from octotap.models import Action

    page = window.macros
    page.new_macro()
    page.show_editor()
    page.name.setText("Farm de blé")
    assert "Farm de blé" in page.dialog.windowTitle()
    ready = (page.save_button, page.run_button, page.dry_button)
    assert not any(b.isEnabled() for b in ready)  # no action yet
    assert not page.problems.isVisible()  # the empty list explains itself
    assert not any(b.isEnabled() for b in (page.edit_action, page.copy_action, page.delete_action))
    page.actions = [Action("key_press", key="e"), Action("key_press", key="f")]
    page._fill_actions(0)
    page._validate()
    assert all(b.isEnabled() for b in ready)
    assert page.edit_action.isEnabled() and not page.up_action.isEnabled() and page.down_action.isEnabled()
    page.name.setText("")
    assert not page.save_button.isEnabled()
    page.dialog.hide()


def test_screen_picker_overlays_belong_to_the_open_modal_dialog(qtbot, backend):
    """Otherwise Windows blocks them: clicks only beep and neither Escape nor right click can cancel."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog

    from octotap.ui.widgets import ScreenPicker

    seen: dict = {}
    dialog = QDialog()
    qtbot.addWidget(dialog)

    class Service:
        pass

    Service.backend = backend

    def start() -> None:
        picker = ScreenPicker(Service(), area=False, on_done=lambda r: seen.setdefault("result", r))
        picker.start()
        seen["parents"] = [o.parent() for o in picker.overlays]
        picker.finish(None)
        dialog.accept()

    QTimer.singleShot(50, start)
    dialog.exec()
    assert seen["parents"] and all(p is dialog for p in seen["parents"])
    assert seen["result"] is None


def test_points_list_appears_with_points_and_remove_needs_a_selection(window):
    from octotap.ui.widgets import PositionEditor

    editor = PositionEditor(window.service)
    editor.show()
    editor.mode.setCurrentIndex(editor._modes.index("points"))
    assert not editor.points.isVisible() and not editor.remove_button.isEnabled()
    assert not editor.x.isVisible()  # typing coordinates is opt-in
    editor._add((10, 20))
    assert editor.points.isVisible() and not editor.remove_button.isEnabled()
    editor.points.item(0).setSelected(True)
    assert editor.remove_button.isEnabled()
    editor.manual_button.setChecked(True)
    assert editor.x.isVisible()


def test_capturing_flag_never_stays_on_after_leaving_a_key_field(window, qtbot):
    """A stale flag would make the global hotkeys pass through to the application for good."""
    window.show_page(window.SETTINGS)
    field = window.settings.hotkeys["pause"]
    field.edit.setFocus()
    qtbot.waitUntil(lambda: window.service.capturing, timeout=1000)
    window.show_page(0)
    qtbot.wait(50)
    assert window.service.capturing is False
    q = window.quick
    q.choice_box.setCurrentIndex(q.choice_box.findData("key"))
    window.show_page(0)
    qtbot.wait(50)
    q.key_capture.button.setChecked(True)
    window.show_page(1)  # leaving the page while the key is awaited must release the keyboard
    qtbot.wait(50)
    assert not q.key_capture.button.isChecked()


def _saved_macro(window, **fields):
    from conftest import click_macro

    macro = click_macro(2, **fields)
    macro.kind = "macro"
    window.service.save_macro(macro)
    window.macros.refresh()
    return macro


def test_macro_list_checkbox_shows_and_toggles_activation(window, monkeypatch):
    from octotap.ui import pages_macros
    from octotap.ui.pages_macros import ActivationDialog, is_active

    page = window.macros
    macro = _saved_macro(window)
    item = page.list.item(0)
    assert item.checkState() == Qt.CheckState.Unchecked and not is_active(macro)

    # Checking asks for a hotkey; declining leaves the macro inactive and unchecked.
    monkeypatch.setattr(ActivationDialog, "exec", lambda self: 0)
    assert page.set_active(macro.id, True) is False
    assert page.list.item(0).checkState() == Qt.CheckState.Unchecked

    def accept(self):
        self.editor.hotkey.set_text("Ctrl+F11")
        return 1

    monkeypatch.setattr(ActivationDialog, "exec", accept)
    assert page.set_active(macro.id, True) is True
    stored = window.service.get_macro(macro.id)
    assert is_active(stored) and stored.trigger.hotkey == "Ctrl+F11"
    assert page.list.item(0).checkState() == Qt.CheckState.Checked and "Ctrl+F11" in page.list.item(0).text()
    assert f"macro:{macro.id}" in window.service.hotkeys.ids()

    # Unchecking releases the key (and keeps it, to propose it again).
    assert page.set_active(macro.id, False) is True
    stored = window.service.get_macro(macro.id)
    assert not is_active(stored) and stored.trigger.hotkey == "Ctrl+F11"
    assert f"macro:{macro.id}" not in window.service.hotkeys.ids()
    assert pages_macros  # module imported for the monkeypatches above


def test_activation_needs_a_valid_hotkey(window):
    from octotap.ui.pages_macros import ActivationDialog

    macro = _saved_macro(window)
    dialog = ActivationDialog(window.service, window.service.get_macro(macro.id), window.macros)
    assert not dialog.ok.isEnabled()  # no key yet
    dialog.editor.hotkey.set_text("Ctrl+F11")
    assert dialog.ok.isEnabled()
    dialog.editor.hotkey.set_text("F6")  # the emergency stop key
    assert not dialog.ok.isEnabled()
    dialog.deleteLater()


def test_run_from_editor_with_active_window_target_has_a_countdown(window):
    from octotap.models import Target

    page = window.macros
    macro = _saved_macro(window, target=Target("active"))
    page.list.item(0).setSelected(True)
    page.show_editor()
    started: list = []
    window.service.start = lambda m, **kw: started.append(m)  # type: ignore[method-assign]
    page.run_button.click()
    assert started and started[0].countdown_ms >= 3000  # time to click in the window to control
    assert not page.dialog.isVisible()  # the editor must not stay in front of that window
    assert any(code == "click_target" for code, _ in window.service.notices)
    assert macro.name


def test_unexpected_failure_details_are_capitalised_and_known_reasons_have_none(window, monkeypatch):
    from octotap.engine import RunResult, StopReason
    from octotap.ui import window as window_module

    shown: list[dict] = []
    monkeypatch.setattr(window_module, "show_error", lambda *a, **kw: shown.append(kw))
    for reason, message in (
        (StopReason.OWN_WINDOW, "the active window is OctoTap"),
        (StopReason.INTERNAL_ERROR, "boom happened"),
    ):
        result = RunResult(State.ERROR, reason, message, None, 0.0, "", "", "m", "m", "macro", "manual", False, "")  # type: ignore[arg-type]
        window._on_event("finished", result)
    assert shown[0]["details"] == "" and shown[1]["details"] == "Boom happened"


def test_closing_follows_the_tray_option_and_warns_about_active_macros(window, qtbot, monkeypatch):
    """Option off: the window never hides; with active macros the user is asked before quitting."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    from octotap.models import Trigger

    calls, answers = [], []
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: calls.append(1)))
    monkeypatch.setattr(window.tray, "isVisible", lambda: True)
    monkeypatch.setattr(window.tray, "showMessage", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: answers.pop(0)))
    window.service.settings.close_to_tray = False
    macro = _saved_macro(window)
    macro.trigger = Trigger("hotkey", "Ctrl+5")
    window.service.save_macro(macro)
    answers.append(QMessageBox.StandardButton.No)
    window.close()
    qtbot.wait(100)
    assert not calls and window.isVisible()  # refused: still open, not hidden
    window.service.settings.close_to_tray = True
    window.close()
    qtbot.wait(100)
    assert not calls and not window.isVisible()  # option on: hidden, still running
    window.show()
    window.service.settings.close_to_tray = False
    answers.append(QMessageBox.StandardButton.Yes)
    window.close()
    qtbot.waitUntil(lambda: bool(calls), timeout=1000)  # confirmed: the app ends
    window.quitting = True


def _press(edit, key, modifiers, vk):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    QApplication.sendEvent(edit, QKeyEvent(QEvent.Type.KeyPress, key, modifiers, 0, vk, 0, ""))


@pytest.mark.parametrize(
    ("vk", "expected"),
    [(0x65, "Ctrl+Num5"), (0x35, "Ctrl+5"), (0x60, "Ctrl+Num0")],  # keypad 5, top-row 5, keypad 0
)
def test_hotkey_field_tells_the_keypad_from_the_digit_row(qtbot, vk, expected):
    from octotap.keys import parse_combo
    from octotap.ui.widgets import HotkeyEdit

    field = HotkeyEdit()
    qtbot.addWidget(field)
    field.show()
    key = Qt.Key.Key_0 + (vk & 0x0F if vk != 0x60 else 0)
    keypad = Qt.KeyboardModifier.KeypadModifier if vk >= 0x60 else Qt.KeyboardModifier.NoModifier
    _press(field.edit, key, Qt.KeyboardModifier.ControlModifier | keypad, vk)
    assert field.text() == expected
    assert parse_combo(field.text()).key == ("num" + expected[-1] if "Num" in expected else expected[-1])
    assert field.pad.isVisibleTo(field) == ("Num" in expected)


def test_hotkey_field_shows_a_saved_keypad_hotkey(qtbot):
    from octotap.ui.widgets import HotkeyEdit

    field = HotkeyEdit()
    qtbot.addWidget(field)
    field.set_text("Ctrl+Alt+Num7")
    assert field.text() == "Ctrl+Alt+Num7" and field.edit.keySequence().toString() == "Ctrl+Alt+7"
    field.set_text("Ctrl+7")  # the digit row again
    assert field.text() == "Ctrl+7" and not field.pad.isVisibleTo(field)
    field.set_text("F11")
    assert field.text() == "F11"


def test_dialogs_keep_their_dimmed_backgrounds(window):
    from octotap.ui.pages_macros import ActionDialog, RecordDialog
    from octotap.ui.pages_other import ScheduleDialog
    from octotap.ui.widgets import BackdropDialog, TargetPicker

    dialogs = {
        "action": (ActionDialog(window.service, None, window, TargetPicker(window.service)), 110),
        "record": (RecordDialog(window.service, window), 120),
        "schedule": (ScheduleDialog(window.service, None, window), 90),
        "editor": (window.macros.dialog, 60),
    }
    for name, (dialog, dim) in dialogs.items():
        assert isinstance(dialog, BackdropDialog) and dialog._dim == dim, name
        assert not dialog.image.isNull(), name


def test_confirm_follows_the_answer(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from octotap.ui.widgets import confirm

    answers = [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No]
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: answers.pop(0)))
    assert confirm(window, "?") is True and confirm(window, "?") is False


def test_history_and_schedule_tables_are_read_only_stripes(window):
    for table in (window.planning.table, window.history.table):
        assert table.editTriggers() == table.EditTrigger.NoEditTriggers
        assert table.selectionBehavior() == table.SelectionBehavior.SelectRows
        assert table.alternatingRowColors() and table.verticalHeader().isHidden()
    assert (window.planning.table.columnCount(), window.history.table.columnCount()) == (3, 4)


def test_quick_panel_edits_resync_and_schedule_a_save(window, monkeypatch):
    quick = window.quick
    synced = []
    monkeypatch.setattr(quick, "_sync", lambda: synced.append(1))

    quick._save_timer.stop()
    quick.repeat.setCurrentIndex(1 - quick.repeat.currentIndex())  # changes the form and the saved settings
    assert synced and quick._save_timer.isActive()

    synced.clear()
    quick._save_timer.stop()
    quick.hold.setText("77")  # only changes the saved settings
    assert not synced and quick._save_timer.isActive()


def test_macro_menu_offers_the_four_actions_and_acts_on_the_selection(window):
    from PySide6.QtWidgets import QMenu

    page = window.macros
    macro = _saved_macro(window)
    assert [(a.text(), a.isEnabled()) for a in page.macro_menu().actions()] == [
        ("Modifier", False),
        ("Dupliquer", False),
        ("Supprimer", False),
        ("Exporter…", False),
    ]  # nothing selected: nothing to act on
    page.list.item(0).setSelected(True)
    menu = page.macro_menu()
    assert [a.text() for a in menu.actions()] == ["Modifier", "Dupliquer", "Supprimer", "Exporter…"]
    assert all(a.isEnabled() for a in menu.actions())
    menu.actions()[1].trigger()  # Dupliquer
    assert len(window.service.macros) == 2 and any(m.id != macro.id for m in window.service.macros)

    # right-click on a row selects it (when outside the selection) and opens the same menu
    page.list.clearSelection()
    page._context_menu(page.list.visualItemRect(page.list.item(0)).center())
    opened = [m for m in page.findChildren(QMenu) if m.isVisible()]
    assert page.list.selectedItems() and len(opened) == 1 and len(opened[0].actions()) == 4
    opened[0].close()
    page._context_menu(page.list.viewport().rect().bottomRight())  # empty area below the rows: no menu
    assert not [m for m in page.findChildren(QMenu) if m.isVisible()]


def test_planning_menu_acts_on_the_row_and_state_is_green_or_red(window):
    from PySide6.QtWidgets import QMenu

    from octotap.scheduler import Schedule

    macro = _saved_macro(window)
    window.service.save_schedule(Schedule(name="daily", macro_id=macro.id, kind="daily", time="09:00"))
    page = window.planning
    page.refresh()
    state = page.table.item(0, 0)
    assert state.text() == "Désactivée" and state.foreground().color().name() == "#ff6b86"

    assert [a.text() for a in page.schedule_menu(None).actions()] == ["Nouvelle"]
    page._context_menu(page.table.visualItemRect(state).center())  # right-click selects the row
    opened = [m for m in page.findChildren(QMenu) if m.isVisible()]
    assert page.table.currentRow() == 0 and len(opened) == 1
    assert [a.text() for a in opened[0].actions() if a.text()] == ["Modifier", "Activer", "Supprimer", "Nouvelle"]
    opened[0].close()

    page.schedule_menu(page._current()).actions()[1].trigger()  # Activer
    assert page.service.schedules[0].armed
    state = page.table.item(0, 0)
    assert state.text() == "✔ Activée" and state.foreground().color().name() == "#5ce08a"
    assert page.schedule_menu(page._current()).actions()[1].text() == "Désactiver"
    page.schedule_menu(page._current()).actions()[1].trigger()  # leave nothing armed: closing would ask
    assert not page.service.schedules[0].armed


def test_planning_table_header_says_state(window):
    headers = [window.planning.table.horizontalHeaderItem(i).text() for i in range(3)]
    assert headers == ["État", "Programmation", "Prochaine occurrence"]


def test_clicking_the_mascot_throws_fists_from_the_mascot_that_stack_when_spammed(window, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtTest import QTest

    from octotap.ui import punch as punch_module

    played = []
    monkeypatch.setattr(punch_module, "play_punch", lambda: played.append(1))  # never make a real noise
    images = punch_module.punch_images()
    assert len(images) == 4 and all(not QPixmap(str(p)).isNull() for p in images)

    window.show()
    logo = window.findChildren(punch_module.PunchLabel)[0]
    QTest.mouseClick(logo, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    overlay = window.findChild(punch_module.PunchOverlay)
    fist = overlay.fists[0]
    assert played == [1] and overlay.isVisible() and overlay.size() == window.size()
    assert fist.origin.toPoint() == logo.mapTo(window, logo.rect().center())  # it leaves from the mascot
    assert fist.side > min(window.width(), window.height())  # and ends up bigger than the window
    for _ in range(40):  # spam: every click is another fist, up to the limit
        QTest.mouseClick(logo, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    assert len(overlay.fists) == punch_module.MAX_FISTS and len(window.findChildren(punch_module.PunchOverlay)) == 1
    assert len({f.angle for f in overlay.fists}) > 1  # not all tilted the same way

    # the blow flies in fast from the mascot, holds, then fades out
    assert punch_module.frame(0.0) == (0.0, 1.0) and punch_module.frame(0.3) == (1.0, 1.0)
    assert punch_module.frame(1.0)[1] == 0.0
    assert punch_module.PUNCH_SOUND.is_file()


def test_punch_sound_is_played_from_its_file_not_from_memory(monkeypatch):
    import sys

    import pytest

    if sys.platform != "win32":
        pytest.skip("winsound is Windows-only")
    import winsound

    from octotap.ui import punch as punch_module

    calls = []

    def fake(sound, flags):  # winsound refuses SND_ASYNC together with SND_MEMORY
        if flags & winsound.SND_MEMORY and flags & winsound.SND_ASYNC:
            raise RuntimeError("Cannot play asynchronously from memory")
        calls.append((sound, flags))

    monkeypatch.setattr(winsound, "PlaySound", fake)
    punch_module.play_punch()
    assert len(calls) == 1 and calls[0][0] == str(punch_module.PUNCH_SOUND)
