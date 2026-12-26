"""Layout sanity: nothing is squeezed below its minimum size or cut off, on every page and every dialog.

This catches the family of "text cut off", "button hidden under another" defects that unit tests never see.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QWidget,
)
from test_ui import window  # noqa: F401  (fixture)

from octotap.models import ACTION_KINDS, Action
from octotap.ui.errors import ErrorDialog
from octotap.ui.pages_macros import ActionDialog, RecordDialog
from octotap.ui.pages_other import ScheduleDialog
from octotap.ui.quick import WindowPicker
from octotap.ui.widgets import TargetPicker

CHECKED = (QLabel, QPushButton, QComboBox, QLineEdit, QCheckBox)


def problems(root: QWidget) -> list[str]:
    """Visible controls smaller than their minimum size, or sticking out of a parent that does not scroll."""
    found: list[str] = []
    for w in root.findChildren(QWidget):
        if not isinstance(w, CHECKED) or not w.isVisibleTo(root) or w.width() <= 0:
            continue
        label = f"{type(w).__name__}({(getattr(w, 'text', lambda: '')() or w.objectName())[:40]!r})"
        hint = w.minimumSizeHint()
        wrapped = isinstance(w, QLabel) and w.wordWrap()
        if w.width() + 1 < hint.width() and not (
            wrapped or isinstance(w, QLabel) and w.sizePolicy().horizontalPolicy().name == "Ignored"
        ):
            found.append(f"{label} too narrow: {w.width()} < {hint.width()}")
        if w.height() + 1 < hint.height() and not isinstance(w, QLabel):
            found.append(f"{label} too short: {w.height()} < {hint.height()}")
        if isinstance(w, QLabel) and w.wordWrap() and w.height() + 1 < w.heightForWidth(w.width()):
            found.append(f"{label} wrapped text cut: {w.height()} < {w.heightForWidth(w.width())}")
        # outside a non-scrolling parent
        parent = w.parentWidget()
        scrolled = False
        p = parent
        while p is not None and p is not root:
            if isinstance(p, (QScrollArea, QAbstractScrollArea)):
                scrolled = True
                break
            p = p.parentWidget()
        if parent is not None and not scrolled and w.geometry().bottom() > parent.height() + 2:
            found.append(f"{label} sticks out of its parent: bottom {w.geometry().bottom()} > {parent.height()}")
    return found


def settle(qtbot, widget: QWidget) -> None:
    widget.show()
    qtbot.waitExposed(widget)
    qtbot.wait(60)


def test_every_main_page_is_laid_out(window, qtbot):  # noqa: F811
    for index in range(len(window.pages)):
        window.show_page(index)
        qtbot.wait(80)
        assert problems(window.pages[index]) == [], f"page {index}"
    window.show_page(0)


@pytest.mark.parametrize("kind", ACTION_KINDS)
def test_every_action_dialog_is_laid_out(window, qtbot, kind):  # noqa: F811
    dialog = ActionDialog(window.service, Action(kind), window, TargetPicker(window.service))
    qtbot.addWidget(dialog)
    settle(qtbot, dialog)
    assert problems(dialog) == [], kind
    dialog.close()


def test_other_dialogs_are_laid_out(window, qtbot):  # noqa: F811
    dialogs = [
        ScheduleDialog(window.service, None, window),
        RecordDialog(window.service, window),
        WindowPicker(window.service, window),
        ErrorDialog(window, "OctoTap", "Titre", "Un message assez long pour passer à la ligne " * 4, "détails"),
    ]
    for dialog in dialogs:
        qtbot.addWidget(dialog)
        settle(qtbot, dialog)
        assert problems(dialog) == [], type(dialog).__name__
        dialog.close()


def test_macro_editor_tabs_are_laid_out(window, qtbot):  # noqa: F811
    page = window.macros
    page.new_macro()
    page.show_editor()
    qtbot.wait(80)
    for index in range(page.tabs.count()):
        page.tabs.setCurrentIndex(index)
        qtbot.wait(60)
        assert problems(page.dialog) == [], f"tab {index}"
    page.dialog.hide()


def test_the_checker_itself_sees_a_squeezed_control(qtbot):
    from PySide6.QtWidgets import QVBoxLayout

    root = QWidget()
    qtbot.addWidget(root)
    layout = QVBoxLayout(root)
    button = QPushButton("Un bouton avec un long texte")
    layout.addWidget(button)
    label = QLabel("Un texte long qui doit passer à la ligne " * 6)
    label.setWordWrap(True)
    layout.addWidget(label)
    root.resize(200, 60)
    root.show()
    qtbot.waitExposed(root)
    button.setFixedWidth(40)
    label.setFixedHeight(10)
    qtbot.wait(50)
    found = problems(root)
    assert any("too narrow" in f for f in found) and any("wrapped text cut" in f for f in found)


def test_window_cannot_be_narrowed_past_what_its_pages_need(window, qtbot):  # noqa: F811
    window.resize(200, 700)
    qtbot.wait(100)  # the width floor is set once the first layout is done
    chrome = window.width() - window.stack.width()
    assert window.width() >= max(p.minimumSizeHint().width() for p in window.pages) + chrome
    assert window.width() >= window.tabs.sizeHint().width() + chrome  # no tab is cut off
    for row in range(len(window.pages)):
        window.show_page(row)
        area = window.stack.currentWidget()
        if isinstance(area, QScrollArea):
            qtbot.wait(20)
            assert not area.horizontalScrollBar().isVisible(), f"page {row} scrolls sideways at the narrowest width"
