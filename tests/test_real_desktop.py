"""Opt-in tests on a REAL Windows desktop: they move the mouse and click. Run with OCTOTAP_REAL_DESKTOP=1.

    $env:OCTOTAP_REAL_DESKTOP = "1"; python -m pytest tests/test_real_desktop.py -q

Do not touch the mouse or the keyboard while they run. The emergency stop (F6) stays active.
"""

from __future__ import annotations

import sys

import pytest

pytestmark = [pytest.mark.real_desktop, pytest.mark.skipif(sys.platform != "win32", reason="Windows only")]


@pytest.fixture
def real_window(qtbot, tmp_path):
    from octotap import winapi
    from octotap.service import AppService
    from octotap.ui import theme
    from octotap.ui.window import MainWindow

    service = AppService(winapi.WindowsBackend(), tmp_path / "real", probe=lambda _t: True)
    window = MainWindow(service)
    window.tray.hide()
    qtbot.addWidget(window)
    window.show()
    window.show_page(5)
    # OctoTap never forces the foreground, so the test does it once (an Alt tap lifts Windows' focus lock).
    import ctypes

    user32 = ctypes.windll.user32
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(int(window.winId()))
    qtbot.waitUntil(lambda: window.isActiveWindow(), timeout=3000)
    qtbot.wait(700)  # the layout settles (auto height, first paint) before any point is computed
    yield window
    window.quitting = True
    window.close()
    service.shutdown()
    _ = theme


def test_fifty_clicks_are_exactly_fifty(real_window, qtbot):
    lab = real_window.lab
    lab.n_spin.setValue(50)
    lab.rate_spin.setValue(20)
    lab.run_exact_test()
    qtbot.waitUntil(lambda: lab.verdict.text().startswith(("✔", "✘")), timeout=20000)
    assert lab.clicks["left"] == 50, lab.verdict.text()
    assert lab.verdict.text().startswith("✔")


@pytest.mark.parametrize("button", ["right", "middle"])
def test_other_buttons_reach_the_lab(real_window, qtbot, button):
    import os

    from octotap.models import Action, Interval, Macro, Position, StopConditions, Target

    lab, window = real_window.lab, real_window
    dpr = window.devicePixelRatioF()
    center = lab.tap.mapTo(window, lab.tap.rect().center())
    point = (round(center.x() * dpr), round(center.y() * dpr))
    macro = Macro(
        name="buttons", kind="autotap",
        actions=[Action("mouse_click", button=button, position=Position("points", [point], relative=True))],
        interval=Interval(mode="fixed", ms=50), stop=StopConditions(max_actions=5),
        target=Target("window", title=window.windowTitle(), process=os.path.basename(sys.executable)), countdown_ms=300,
    )  # fmt: skip
    lab.reset()
    window.service.start(macro, origin="manual")
    qtbot.waitUntil(lambda: lab.clicks[button] >= 5, timeout=8000)
    assert lab.clicks[button] == 5


def _run_picker_in_modal_dialog(real_window, qtbot, action):
    """Open a real modal dialog, press "Choisir à l'écran", then perform ``action(backend, centre)`` with real input."""
    from PySide6.QtCore import QTimer

    from octotap.ui.pages_macros import ActionDialog
    from octotap.ui.widgets import PositionEditor, TargetPicker

    service = real_window.service
    dialog = ActionDialog(service, None, real_window, TargetPicker(service))
    dialog.move(300, 200)
    editor = dialog.findChildren(PositionEditor)[0]
    editor.mode.setCurrentIndex(editor._modes.index("points"))
    dpr = dialog.devicePixelRatioF()

    def centre() -> tuple[int, int]:
        c = dialog.geometry().center()
        return round(c.x() * dpr), round(c.y() * dpr)

    where: list[tuple[int, int]] = []

    def go() -> None:
        where.append(centre())  # fixed now: the dialog grows once a point is added
        service.backend.move_mouse(*where[0])  # over the dialog itself: a failing click would only hit our own window
        editor.pick_button.click()

    QTimer.singleShot(400, go)
    QTimer.singleShot(1200, lambda: action(service.backend, where[0]))
    QTimer.singleShot(2600, dialog.reject)
    dialog.exec()
    return editor, where[0]


def test_pick_on_screen_works_inside_a_modal_dialog(real_window, qtbot):
    def click(backend, _centre):
        backend.mouse_button("left", True)
        backend.mouse_button("left", False)

    editor, point = _run_picker_in_modal_dialog(real_window, qtbot, click)
    assert editor.points.count() == 1
    x, y = editor.points.item(0).data(0x0100)  # Qt.UserRole
    assert abs(x - point[0]) <= 2 and abs(y - point[1]) <= 2


def test_pick_on_screen_right_click_cancels(real_window, qtbot):
    def click(backend, _centre):
        backend.mouse_button("right", True)
        backend.mouse_button("right", False)

    editor, _ = _run_picker_in_modal_dialog(real_window, qtbot, click)
    assert editor.points.count() == 0


def test_pick_on_screen_escape_cancels(real_window, qtbot):
    from octotap import keys

    def escape(backend, _centre):
        backend.key(keys.resolve_key("esc"), True)
        backend.key(keys.resolve_key("esc"), False)

    editor, _ = _run_picker_in_modal_dialog(real_window, qtbot, escape)
    assert editor.points.count() == 0


def test_main_window_is_visible_again_after_picking(real_window, qtbot):
    """The windows are made transparent while picking: they must all come back, cancelled or not."""
    _run_picker_in_modal_dialog(
        real_window, qtbot, lambda b, c: (b.mouse_button("right", True), b.mouse_button("right", False))
    )
    assert real_window.windowOpacity() == 1.0


def test_draw_area_on_screen_works_inside_a_modal_dialog(real_window, qtbot):
    from PySide6.QtCore import QTimer

    from octotap.ui.pages_macros import ActionDialog
    from octotap.ui.widgets import PositionEditor, TargetPicker

    service = real_window.service
    dialog = ActionDialog(service, None, real_window, TargetPicker(service))
    dialog.move(300, 200)
    editor = dialog.findChildren(PositionEditor)[0]
    editor.mode.setCurrentIndex(editor._modes.index("area"))
    dpr = dialog.devicePixelRatioF()
    start: list[tuple[int, int]] = []

    def go() -> None:
        c = dialog.geometry().center()
        start.append((round(c.x() * dpr), round(c.y() * dpr)))
        service.backend.move_mouse(*start[0])
        editor.area_pick.click()

    backend = service.backend

    def press() -> None:
        backend.mouse_button("left", True)

    def move() -> None:
        backend.move_mouse(start[0][0] + 80, start[0][1] + 50)

    def release() -> None:
        backend.mouse_button("left", False)  # steps are spaced out: the picker reads the pointer when it handles each

    QTimer.singleShot(400, go)
    QTimer.singleShot(1200, press)
    QTimer.singleShot(1500, move)
    QTimer.singleShot(1800, release)
    QTimer.singleShot(2600, dialog.reject)
    dialog.exec()
    assert [s.value() for s in editor.area[2:]] in ([81, 51], [80, 50], [81, 50], [80, 51])


def _tap_key(vk: int) -> None:
    import ctypes

    user32 = ctypes.windll.user32
    scan = user32.MapVirtualKeyW(vk, 0)  # a real keyboard always reports a hardware scan code
    user32.keybd_event(vk, scan, 0, 0)
    user32.keybd_event(vk, scan, 2, 0)


def test_assigning_a_hotkey_does_not_trigger_it(real_window, qtbot):
    """With the real hook running, pressing the key to assign must reach the field instead of firing the action."""
    from octotap import winapi

    service = real_window.service
    fired: list[str] = []
    # F11 is used because a running OctoTap of the user swallows F6 to F9 for the whole system.
    service.hotkeys.register("probe", "F11", lambda: fired.append("F11"), probe=False)
    monitor = winapi.InputMonitor(service.on_key, service.on_mouse)
    monitor.start()
    service.monitor = monitor
    try:
        real_window.show_page(real_window.SETTINGS)
        field = real_window.settings.hotkeys["pause"]
        field.edit.setFocus()
        qtbot.waitUntil(lambda: service.capturing, timeout=2000)
        _tap_key(0x7A)
        qtbot.waitUntil(lambda: field.text() == "F11", timeout=3000)
        assert fired == []
    finally:
        monitor.stop()
        service.monitor = None


def test_window_buttons_work_on_the_real_desktop(real_window, qtbot):
    """Pin, minimize, bring back: real Windows window styles, not just Qt flags."""
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = int(real_window.winId())
    topmost = lambda: bool(user32.GetWindowLongW(hwnd, -20) & 0x8)  # noqa: E731  WS_EX_TOPMOST
    geometry = real_window.geometry()
    original, frame = hwnd, real_window.frameGeometry()
    real_window.set_pinned(True)
    qtbot.wait(150)
    hwnd = int(real_window.winId())
    assert real_window.isVisible() and topmost()
    real_window.set_pinned(False)
    qtbot.wait(150)
    hwnd = int(real_window.winId())
    assert real_window.isVisible() and not topmost()
    assert real_window.frameGeometry() == frame  # no jump, no resize
    assert hwnd == original  # the same native window all along: it was not destroyed and rebuilt (that is the blink)
    assert real_window.geometry().size() == geometry.size()
    real_window.minimize_button.click()
    qtbot.waitUntil(lambda: bool(user32.IsIconic(int(real_window.winId()))), timeout=2000)
    real_window.bring_up()
    qtbot.waitUntil(lambda: not user32.IsIconic(int(real_window.winId())), timeout=2000)
    assert real_window.isVisible()


def test_recording_catches_real_key_presses(real_window, qtbot):
    from octotap import winapi
    from octotap.recorder import RecorderOptions

    service = real_window.service
    monitor = winapi.InputMonitor(service.on_key, service.on_mouse)
    monitor.start()
    service.monitor = monitor
    try:
        real_window.show_page(real_window.SETTINGS)
        service.start_recording(RecorderOptions())
        qtbot.wait(300)
        for vk in (0x45, 0x46):  # E, F
            _tap_key(vk)
            qtbot.wait(120)
        macro = service.finish_recording()
    finally:
        monitor.stop()
        service.monitor = None
    keys_seen = [a.key or "".join(a.keys) for a in macro.actions if a.kind.startswith("key")]
    assert "e" in keys_seen and "f" in keys_seen, macro.actions


@pytest.mark.parametrize("cancel", [False, True], ids=["pick", "right click cancels"])
def test_autoclicker_pick_point_on_the_real_screen(real_window, qtbot, cancel):
    from PySide6.QtCore import QTimer

    real_window.show_page(0)
    q = real_window.quick
    q.position.setCurrentIndex(q.position.findData("fixed"))
    backend = real_window.service.backend
    target = (700, 400)

    def click() -> None:
        button = "right" if cancel else "left"
        backend.mouse_button(button, True)
        backend.mouse_button(button, False)

    QTimer.singleShot(200, lambda: (backend.move_mouse(*target), q.pick.click()))
    QTimer.singleShot(900, click)
    qtbot.wait(1600)
    if cancel:
        assert q.point is None
    else:
        assert q.point is not None and abs(q.point[0] - target[0]) <= 2 and abs(q.point[1] - target[1]) <= 2
    assert real_window.windowOpacity() == 1.0  # the window came back


@pytest.mark.parametrize(
    ("kind", "keys"),
    [("hotkey", (("Ctrl+F11", 0x7A), ("Ctrl+F12", 0x7B))), ("toggle", (("Ctrl+F11", 0x7A), ("Ctrl+F12", 0x7B))),
     ("hotkey", (("Ctrl+5", 0x35), ("Ctrl+8", 0x38))), ("hotkey", (("Ctrl+Num5", 0x65), ("Ctrl+Num8", 0x68)))],
)  # fmt: skip
def test_a_macro_hotkey_starts_the_macro_with_the_real_hook(real_window, qtbot, kind, keys):
    """Ctrl+F11 / Ctrl+F12 (not F6-F9, which the user's own OctoTap swallows) must start an active macro."""
    import ctypes

    from octotap import winapi
    from octotap.models import Action, Macro, StopConditions, Target, Trigger

    service = real_window.service
    ids = {}
    for key, vk in keys:
        macro = Macro(
            name=f"m-{key}", actions=[Action("wait", duration_ms=50)], stop=StopConditions(max_cycles=1),
            target=Target("active"), trigger=Trigger(kind, key), countdown_ms=0,
        )  # fmt: skip
        service.save_macro(macro)
        ids[vk] = macro.name
    started: list[str] = []
    service.subscribe(lambda k, p: started.append(p.macro_name) if k == "finished" else None)
    monitor = winapi.InputMonitor(service.on_key, service.on_mouse)
    monitor.start()
    service.monitor = monitor
    user32 = ctypes.windll.user32
    try:
        for vk, name in ids.items():
            before = len(started)
            user32.keybd_event(0x11, user32.MapVirtualKeyW(0x11, 0), 0, 0)
            _tap_key(vk)
            user32.keybd_event(0x11, user32.MapVirtualKeyW(0x11, 0), 2, 0)
            qtbot.waitUntil(lambda n=before: len(started) > n, timeout=5000)
            assert started[-1] == name
    finally:
        monitor.stop()
        service.monitor = None


def test_a_macro_made_in_the_editor_starts_from_its_hotkey(real_window, qtbot):
    """The whole user path: editor form -> Enregistrer -> real key combination -> the macro runs."""
    import ctypes

    from octotap import winapi
    from octotap.models import Action

    service, page = real_window.service, real_window.macros
    finished: list[str] = []
    service.subscribe(lambda k, p: finished.append(p.macro_name) if k == "finished" else None)
    monitor = winapi.InputMonitor(service.on_key, service.on_mouse)
    monitor.start()
    service.monitor = monitor
    try:
        real_window.show_page(1)
        page.new_macro()
        page.show_editor()
        page.name.setText("from-editor")
        page.actions.append(Action("wait", duration_ms=50))
        page._fill_actions()
        page.tabs.setCurrentIndex(2)
        page.trigger.kind.setCurrentIndex(1)
        page.trigger.hotkey.edit.setFocus()
        qtbot.waitUntil(lambda: service.capturing, timeout=2000)
        page.trigger.hotkey.set_text("Ctrl+F11")
        qtbot.waitUntil(lambda: page.save_button.isEnabled(), timeout=2000)
        page.save_button.click()
        qtbot.wait(300)
        assert not service.capturing  # a stuck flag would let every hotkey through to the application
        user32 = ctypes.windll.user32
        user32.keybd_event(0x11, user32.MapVirtualKeyW(0x11, 0), 0, 0)
        _tap_key(0x7A)
        user32.keybd_event(0x11, user32.MapVirtualKeyW(0x11, 0), 2, 0)
        qtbot.waitUntil(lambda: "from-editor" in finished, timeout=5000)
    finally:
        monitor.stop()
        service.monitor = None
