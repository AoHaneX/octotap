"""Reusable form widgets shared by the AutoTap, Macros, Planning and Settings pages, and the screen picker."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QDateTime, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)  # fmt: skip

from ..engine import StopReason, target_matches
from ..keys import key_name_of_vk
from ..models import Interval, Position, StopConditions, Target, Trigger, from_ms, to_ms
from ..service import AppService
from .theme import ASSETS, tr

UNITS = ("ms", "s", "min", "h")


def paint_backdrop(widget: QWidget, image: QPixmap, dim: int = 0, *, scrim: bool = True) -> None:
    """Draw a pixel-art background cropped to fill ``widget``, anchored bottom-right, inside its rounded corners.

    A scrim darkens the bottom (status text sits on bright sand); ``dim`` (0-255) darkens everything, for text-heavy windows.
    """
    if image.isNull():
        return
    painter = QPainter(widget)
    path = QPainterPath()
    path.addRoundedRect(QRectF(widget.rect()).adjusted(1, 1, -1, -1), 11, 11)
    painter.setClipPath(path)
    size = image.size().scaled(widget.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawPixmap(
        widget.width() - size.width(), widget.height() - size.height(), size.width(), size.height(), image
    )
    if dim:
        painter.fillRect(widget.rect(), QColor(4, 24, 42, dim))
    if scrim:
        shade = QLinearGradient(0, widget.height() - 110, 0, widget.height())
        shade.setColorAt(0, QColor(4, 24, 42, 0))
        shade.setColorAt(1, QColor(4, 24, 42, 200))
        painter.fillRect(widget.rect(), shade)


class BackdropDialog(QDialog):
    """A dialog on a pixel-art background (``assets/backgrounds/<background>``), dimmed by ``dim`` (0-255)."""

    def __init__(self, parent: QWidget, background: str, dim: int):
        super().__init__(parent)
        self.image = QPixmap(str(ASSETS / "backgrounds" / background))
        self._dim = dim

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        paint_backdrop(self, self.image, dim=self._dim)


def confirm(parent: QWidget, text: str) -> bool:
    return QMessageBox.question(parent, "OctoTap", text) == QMessageBox.StandardButton.Yes


def boxed(title: str, widget: QWidget) -> QGroupBox:
    box = QGroupBox(title)
    QVBoxLayout(box).addWidget(widget)
    return box


def button_row(*buttons: QPushButton) -> QHBoxLayout:
    layout = QHBoxLayout()
    for button in buttons:
        layout.addWidget(button)
    return layout


def make_table(headers: list[str]) -> QTableWidget:
    """A read-only, row-selecting table with striped rows and left-aligned headers."""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.verticalHeader().hide()
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return table


def paint_framed(widget: QWidget, image: QPixmap, corner: tuple[int, int]) -> None:
    """Draw a framed picture in nine parts: corners keep their shape, edges and middle stretch with the window.

    ``corner`` is the (width, height) of a corner in the picture's own pixels; it is scaled to the window's width.
    """
    if image.isNull():
        return
    painter = QPainter(widget)
    w, h, iw, ih = widget.width(), widget.height(), image.width(), image.height()
    scale = w / iw
    cw, ch = min(corner[0] * scale, w / 2), min(corner[1] * scale, h / 2)
    sw, sh = corner
    xs, ys = [0.0, cw, w - cw, float(w)], [0.0, ch, h - ch, float(h)]
    sx, sy = [0, sw, iw - sw, iw], [0, sh, ih - sh, ih]
    for row in range(3):
        for col in range(3):
            target = QRectF(xs[col], ys[row], xs[col + 1] - xs[col], ys[row + 1] - ys[row])
            source = QRectF(sx[col], sy[row], sx[col + 1] - sx[col], sy[row + 1] - sy[row])
            painter.drawPixmap(target, image, source)


def stop_reason_text(reason: StopReason | None) -> str:
    return {
        None: "", StopReason.USER: tr("Arrêtée par l'utilisateur"), StopReason.EMERGENCY: tr("Arrêt d'urgence"),
        StopReason.CLICKS_REACHED: tr("Nombre de clics atteint"), StopReason.ACTIONS_REACHED: tr("Nombre d'actions atteint"),
        StopReason.CYCLES_REACHED: tr("Nombre de cycles atteint"), StopReason.DURATION_REACHED: tr("Durée atteinte"),
        StopReason.END_TIME_REACHED: tr("Heure de fin atteinte"), StopReason.TRIGGER_RELEASED: tr("Touche de déclenchement relâchée"),
        StopReason.LIMIT_REACHED: tr("Durée maximale autorisée atteinte"), StopReason.SYSTEM_SUSPENDED: tr("Arrêtée : l'ordinateur s'est mis en veille"),
        StopReason.APP_CLOSING: tr("Arrêtée : fermeture de l'application"), StopReason.TARGET_CLOSED: tr("La fenêtre cible a été fermée"),
        StopReason.TARGET_NOT_FOUND: tr("Fenêtre cible introuvable"),
        StopReason.OWN_WINDOW: tr("OctoTap était la fenêtre active : cliquez dans la fenêtre à contrôler pendant le départ"), StopReason.SESSION_LOCKED: tr("Session verrouillée"),
        StopReason.INPUT_ERROR: tr("Windows a refusé l'injection (fenêtre protégée ?)"),
        StopReason.OFF_SCREEN: tr("Position en dehors des écrans"), StopReason.INTERNAL_ERROR: tr("Erreur interne"),
    }[reason]  # fmt: skip


def pause_reason_text(code: str) -> str:
    return {
        "manual": tr("Pause manuelle"), "focus_lost": tr("La fenêtre cible n'est pas active"),
        "pointer_outside": tr("Le pointeur n'est pas sur la fenêtre cible"),
    }.get(code, code)  # fmt: skip


def format_duration(seconds: float) -> str:
    total = int(seconds)
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def line_edit(placeholder: str) -> QLineEdit:
    edit = QLineEdit()
    edit.setPlaceholderText(placeholder)
    return edit


def counted(text: str) -> tuple[QCheckBox, QSpinBox]:
    spin = QSpinBox()
    spin.setRange(1, 10_000_000)
    spin.setValue(50)
    return QCheckBox(text), spin


def coord_spin() -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(-100_000, 100_000)
    return spin


def labeled(text: str, widget: QWidget) -> QWidget:
    box = QWidget()
    column = QVBoxLayout(box)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    column.addWidget(label)
    column.addWidget(widget)
    return box


class NumberSpin(QDoubleSpinBox):
    """A decimal spin box that shows 3 rather than 3,000 (trailing zeros dropped)."""

    def textFromValue(self, value: float) -> str:  # noqa: N802
        text = f"{value:.{self.decimals()}f}".rstrip("0").rstrip(".")
        return text.replace(".", self.locale().decimalPoint())


class DurationEdit(QWidget):
    """A number and a unit (ms, s, min, h) editing a duration kept in milliseconds."""

    changed = Signal()

    def __init__(self, ms: float = 0.0, maximum_ms: float = 86_400_000.0, parent: QWidget | None = None):
        super().__init__(parent)
        self._max = maximum_ms
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.spin = NumberSpin()
        self.spin.setDecimals(3)
        self.spin.setRange(0, 1e9)
        self.unit = QComboBox()
        self.unit.addItems(UNITS)
        row.addWidget(self.spin, 1)
        row.addWidget(self.unit)
        self.spin.valueChanged.connect(lambda _v: self.changed.emit())
        self.unit.currentTextChanged.connect(lambda _u: self.changed.emit())
        self.set_ms(ms)

    def value_ms(self) -> float:
        return min(to_ms(self.spin.value(), self.unit.currentText()), self._max)

    def set_ms(self, ms: float) -> None:
        value, unit = from_ms(ms)
        for widget in (self.spin, self.unit):
            widget.blockSignals(True)
        self.unit.setCurrentText(unit)
        self.spin.setValue(value)
        for widget in (self.spin, self.unit):
            widget.blockSignals(False)
        self.changed.emit()


# Keypad keys a hotkey can use ("num+" is left out: its "+" cannot be told from the separator in "Ctrl+Num+").
KEYPAD_CHARS = {**{f"num{i}": str(i) for i in range(10)}, "num-": "-", "num*": "*", "num/": "/", "num.": "."}


class _CaptureEdit(QKeySequenceEdit):
    """Tells the application while it waits for a key: global hotkeys must not swallow that key."""

    pressed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.keypad = ""  # "num5" when the last key pressed was the keypad's 5: a QKeySequence cannot tell it from "5"

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not event.isAutoRepeat():
            name = key_name_of_vk(event.nativeVirtualKey())
            self.keypad = name if name in KEYPAD_CHARS else ""
        super().keyPressEvent(event)
        self.pressed.emit()

    def focusInEvent(self, event) -> None:  # noqa: N802
        HotkeyEdit.capture_hook(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        HotkeyEdit.capture_hook(False)
        super().focusOutEvent(event)


class HotkeyEdit(QWidget):
    """Captures one key combination (Ctrl, Alt, Shift, Win + a key)."""

    changed = Signal()
    # Installed by the main window: called with True while a key field has the focus.
    capture_hook: Callable[[bool], None] = staticmethod(lambda _on: None)  # type: ignore[assignment]

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.edit = _CaptureEdit()
        self.edit.setMaximumSequenceLength(1)
        clear = QPushButton(tr("Effacer"))
        clear.clicked.connect(self.edit.clear)
        self.pad = QLabel(tr("pavé num."))
        self.pad.setObjectName("muted")
        self.pad.setVisible(False)
        row.addWidget(self.edit, 1)
        row.addWidget(self.pad)
        row.addWidget(clear)
        self.edit.keySequenceChanged.connect(self._sequence_changed)
        self.edit.pressed.connect(self._show_pad)

    def _show_pad(self) -> None:
        self.pad.setVisible(bool(self.edit.keypad) and not self.edit.keySequence().isEmpty())

    def _sequence_changed(self, _sequence=None) -> None:
        self._show_pad()
        self.changed.emit()

    def text(self) -> str:
        sequence = self.edit.keySequence()
        text = sequence.toString(QKeySequence.SequenceFormat.PortableText).replace("Meta", "Win")
        if self.edit.keypad and not sequence.isEmpty():  # "Ctrl+5" was typed on the keypad: "Ctrl+Num5"
            mods = sequence[0].keyboardModifiers()
            names = ((Qt.KeyboardModifier.ControlModifier, "Ctrl"), (Qt.KeyboardModifier.AltModifier, "Alt"),
                     (Qt.KeyboardModifier.ShiftModifier, "Shift"), (Qt.KeyboardModifier.MetaModifier, "Win"))  # fmt: skip
            return "+".join(
                [name for flag, name in names if mods & flag] + ["Num" + KEYPAD_CHARS[self.edit.keypad][-1]]
            )
        return text

    def set_text(self, text: str) -> None:
        self.edit.keypad = ""
        main = text.rsplit("+", 1)[-1] if "+" in text.rstrip("+") else text
        for name, char in KEYPAD_CHARS.items():
            if main.lower() == name:  # "Ctrl+Num5": shown as Ctrl+5, remembered as the keypad key
                self.edit.keypad = name
                text = text[: len(text) - len(main)] + char
                break
        self.edit.setKeySequence(QKeySequence(text.replace("Win", "Meta")))
        self._sequence_changed()


class IntervalEditor(QWidget):
    changed = Signal()
    MODES = ("fixed", "rate", "random")

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.mode = QComboBox()
        self.mode.addItems([tr("Intervalle fixe"), tr("Fréquence (actions par seconde)"), tr("Intervalle variable")])
        self.fixed = DurationEdit(100)
        self.rate = NumberSpin()
        self.rate.setRange(0.001, 1000)
        self.rate.setDecimals(3)
        self.rate.setValue(10)
        self.rate.setSuffix(tr(" /s"))
        self.low, self.high = DurationEdit(50), DurationEdit(150)
        self.low_label, self.high_label = QLabel(tr("Entre")), QLabel(tr("et"))
        grid.addWidget(self.mode, 0, 0, 1, 2)
        grid.addWidget(self.fixed, 1, 0, 1, 2)
        grid.addWidget(self.rate, 1, 0, 1, 2)
        grid.addWidget(self.low_label, 2, 0)
        grid.addWidget(self.low, 2, 1)
        grid.addWidget(self.high_label, 3, 0)
        grid.addWidget(self.high, 3, 1)
        self.mode.currentIndexChanged.connect(self._sync)
        for signal in (self.fixed.changed, self.low.changed, self.high.changed, self.rate.valueChanged):
            signal.connect(lambda *_a: self.changed.emit())
        self._sync()

    def _sync(self) -> None:
        mode = self.mode.currentIndex()
        self.fixed.setVisible(mode == 0)
        self.rate.setVisible(mode == 1)
        for widget in (self.low, self.high, self.low_label, self.high_label):
            widget.setVisible(mode == 2)
        self.changed.emit()

    def get(self) -> Interval:
        mode = self.MODES[self.mode.currentIndex()]
        return Interval(mode, self.fixed.value_ms(), self.rate.value(), self.low.value_ms(), self.high.value_ms())

    def set(self, iv: Interval) -> None:
        self.mode.setCurrentIndex(self.MODES.index(iv.mode))
        self.fixed.set_ms(iv.ms)
        self.rate.setValue(iv.per_second)
        self.low.set_ms(iv.min_ms)
        self.high.set_ms(iv.max_ms)


class TargetPicker(QWidget):
    """Which window the automation may act in: a given window, an application, or the active window at start."""

    changed = Signal()
    MODES = ("window", "app", "active")

    def __init__(self, service: AppService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.mode = QComboBox()
        self.mode.addItems([tr("Fenêtre précise"), tr("Application précise"), tr("Fenêtre active au démarrage")])
        self.windows = QComboBox()
        self.refresh_button = QPushButton(tr("Actualiser"))
        self.title = line_edit(tr("Le titre de la fenêtre contient…"))
        self.process = line_edit(tr("Programme, par exemple notepad.exe"))
        self.pick_label = QLabel(tr("Choisir parmi les fenêtres ouvertes"))
        self.note = QLabel(tr("L'automatisation n'agit que lorsque cette cible est la fenêtre active."))
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        grid.addWidget(self.mode, 0, 0, 1, 2)
        grid.addWidget(self.pick_label, 1, 0, 1, 2)
        grid.addWidget(self.windows, 2, 0)
        grid.addWidget(self.refresh_button, 2, 1)
        grid.addWidget(self.title, 3, 0, 1, 2)
        grid.addWidget(self.process, 4, 0, 1, 2)
        grid.addWidget(self.note, 5, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        self.mode.currentIndexChanged.connect(self._sync)
        self.refresh_button.clicked.connect(self.refresh)
        self.windows.activated.connect(self._chosen)
        self.title.textChanged.connect(lambda _t: self.changed.emit())
        self.process.textChanged.connect(lambda _t: self.changed.emit())
        self.refresh()
        self._sync()

    def refresh(self) -> None:
        self.windows.clear()
        try:
            found = self.service.backend.list_windows()
        except Exception:  # noqa: BLE001 - listing is best effort
            found = []
        for info in found:
            self.windows.addItem(info.label, (info.title, info.process))
        self.windows.setCurrentIndex(-1)

    def _chosen(self, index: int) -> None:
        title, process = self.windows.itemData(index)
        self.title.setText(title)
        self.process.setText(process)

    def _sync(self) -> None:
        mode = self.mode.currentIndex()
        for widget in (self.pick_label, self.windows, self.refresh_button, self.title):
            widget.setVisible(mode == 0)
        self.process.setVisible(mode in (0, 1))
        self.changed.emit()

    def get(self) -> Target:
        mode = self.MODES[self.mode.currentIndex()]
        return Target(
            mode, self.title.text().strip() if mode == "window" else "", self.process.text().strip() if mode != "active" else ""
        )  # fmt: skip

    def set(self, target: Target) -> None:
        self.mode.setCurrentIndex(self.MODES.index(target.mode))
        self.title.setText(target.title)
        self.process.setText(target.process)

    def window_origin(self) -> tuple[int, int] | None:
        """Client origin of the window this target designates right now (for window-relative coordinates)."""
        target = self.get()
        if target.mode == "active":
            return None
        for info in self.service.backend.list_windows():
            if target_matches(target, info):
                return info.client_origin
        return None


class StopEditor(QWidget):
    changed = Signal()

    def __init__(self, *, cycles: bool, parent: QWidget | None = None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.clicks = counted(tr("Nombre exact de clics"))
        self.actions = counted(tr("Nombre d'actions réussies"))
        self.cycles = counted(tr("Nombre de cycles de la macro")) if cycles else None
        self.duration_check = QCheckBox(tr("Durée d'exécution"))
        self.duration = DurationEdit(60_000)
        self.end_check = QCheckBox(tr("Heure de fin"))
        self.end = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.end.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.end.setCalendarPopup(True)
        self.release = QCheckBox(tr("Au relâchement de la touche"))
        self.release.setToolTip(tr("Disponible avec le déclencheur « Pendant le maintien d'une touche »."))
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        self.summary.setWordWrap(True)
        rows = [self.clicks, self.actions] + ([self.cycles] if self.cycles else [])
        for row, (check, spin) in enumerate(rows):
            grid.addWidget(check, row, 0)
            grid.addWidget(spin, row, 1)
            check.toggled.connect(spin.setEnabled)
            spin.setEnabled(False)
            check.toggled.connect(self._changed)
            spin.valueChanged.connect(self._changed)
        row = len(rows)
        grid.addWidget(self.duration_check, row, 0, 1, 2)  # wide editors sit under their check box
        grid.addWidget(self.duration, row + 1, 0, 1, 2)
        grid.addWidget(self.end_check, row + 2, 0, 1, 2)
        grid.addWidget(self.end, row + 3, 0, 1, 2)
        grid.addWidget(self.release, row + 4, 0, 1, 2)
        grid.addWidget(self.summary, row + 5, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        for check, widget in ((self.duration_check, self.duration), (self.end_check, self.end)):
            check.toggled.connect(widget.setEnabled)
            widget.setEnabled(False)
            check.toggled.connect(self._changed)
        self.duration.changed.connect(self._changed)
        self.end.dateTimeChanged.connect(self._changed)
        self.release.toggled.connect(self._changed)
        self._changed()

    def _changed(self, *_args) -> None:
        continuous = self.get().is_continuous and not self.release.isChecked()
        self.summary.setText(
            tr("Aucune condition : l'exécution continue jusqu'à l'arrêt (durée maximale réglable dans les paramètres).")
            if continuous else tr("La première condition atteinte arrête l'exécution.")
        )  # fmt: skip
        self.changed.emit()

    def allow_release(self, allowed: bool) -> None:
        self.release.setEnabled(allowed)
        if not allowed:
            self.release.setChecked(False)

    def get(self) -> StopConditions:
        def count(pair):
            return int(pair[1].value()) if pair is not None and pair[0].isChecked() else None

        return StopConditions(
            count(self.clicks), count(self.actions), count(self.cycles),
            self.duration.value_ms() if self.duration_check.isChecked() else None,
            self.end.dateTime().toString("yyyy-MM-ddTHH:mm") if self.end_check.isChecked() else None,
            self.release.isChecked(),
        )  # fmt: skip

    def set(self, s: StopConditions) -> None:
        for pair, value in ((self.clicks, s.max_clicks), (self.actions, s.max_actions), (self.cycles, s.max_cycles)):
            if pair is not None:
                pair[0].setChecked(value is not None)
                pair[1].setValue(value or 50)
        self.duration_check.setChecked(s.max_duration_ms is not None)
        if s.max_duration_ms is not None:
            self.duration.set_ms(s.max_duration_ms)
        self.end_check.setChecked(s.end_time is not None)
        if s.end_time:
            self.end.setDateTime(QDateTime.fromString(s.end_time, "yyyy-MM-ddTHH:mm"))
        self.release.setChecked(s.until_release)


class TriggerEditor(QWidget):
    changed = Signal()
    KINDS = ("manual", "hotkey", "toggle", "hold", "delayed")

    def __init__(self, service: AppService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.binding_id = "macro:new"
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.kind = QComboBox()
        self.kind.addItems([
            tr("Inactive (lancée par le bouton)"), tr("Raccourci global"), tr("Bascule marche/arrêt"),
            tr("Pendant le maintien d'une touche"), tr("Raccourci avec délai"),
        ])  # fmt: skip
        self.hotkey = HotkeyEdit()
        self.hotkey_label = QLabel(tr("Raccourci"))
        self.delay = DurationEdit(3000)
        self.delay_label = QLabel(tr("Délai avant le départ"))
        self.problem = QLabel()
        self.problem.setObjectName("error")
        self.problem.setWordWrap(True)
        grid.addWidget(self.kind, 0, 0, 1, 2)
        grid.addWidget(self.hotkey_label, 1, 0)
        grid.addWidget(self.hotkey, 1, 1)
        grid.addWidget(self.delay_label, 2, 0)
        grid.addWidget(self.delay, 2, 1)
        grid.addWidget(self.problem, 3, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        self.kind.currentIndexChanged.connect(self._sync)
        self.hotkey.changed.connect(self._sync)
        self.delay.changed.connect(lambda: self.changed.emit())
        self._sync()

    def _sync(self) -> None:
        index = self.kind.currentIndex()
        for widget in (self.hotkey, self.hotkey_label):
            widget.setVisible(index > 0)
        for widget in (self.delay, self.delay_label):
            widget.setVisible(index == 4)
        text = self.hotkey.text()
        problem = self.service.hotkey_problem(self.binding_id, text) if index > 0 and text else ""
        self.problem.setText(tr("Raccourci indisponible : ") + problem if problem else "")
        self.changed.emit()

    def get(self) -> Trigger:
        kind = self.KINDS[self.kind.currentIndex()]
        return Trigger(
            kind, self.hotkey.text(), self.delay.value_ms() if kind == "delayed" else 0.0
        )  # an inactive macro keeps its key, so activating it again proposes it

    def set(self, t: Trigger) -> None:
        self.kind.setCurrentIndex(self.KINDS.index(t.kind))
        self.hotkey.set_text(t.hotkey)
        self.delay.set_ms(t.delay_ms or 3000)


class PositionEditor(QWidget):
    """Where a mouse action happens: under the pointer, at one or several points, or in a random area."""

    changed = Signal()

    def __init__(self, service: AppService, *, allow_current: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.origin_provider: Callable[[], tuple[int, int] | None] = lambda: None
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.mode = QComboBox()
        self._modes = (["current"] if allow_current else []) + ["points", "area"]
        labels = {
            "current": tr("Position actuelle du curseur"),
            "points": tr("Coordonnées (une ou plusieurs positions successives)"),
            "area": tr("Position aléatoire dans une zone"),
        }
        self.mode.addItems([labels[m] for m in self._modes])
        self.relative = QCheckBox(tr("Relatives à la fenêtre cible (coin supérieur gauche de sa zone utile)"))
        self.points = QListWidget()  # only shown once there is a point to list
        self.x, self.y = coord_spin(), coord_spin()
        self.add_button = QPushButton(tr("Ajouter"))
        self.pick_button = QPushButton(tr("Choisir à l'écran"))
        self.pick_button.setObjectName("primary")
        self.remove_button = QPushButton(tr("Retirer"))
        self.manual_button = QPushButton(tr("Saisir manuellement"))
        self.manual_button.setCheckable(True)
        self.area = [coord_spin() for _ in range(4)]
        for spin in self.area[2:]:
            spin.setRange(1, 100_000)
            spin.setValue(100)
        self.area_pick = QPushButton(tr("Dessiner la zone à l'écran"))
        self.note = QLabel()
        self.note.setToolTip(
            tr("Pixels physiques : les écrans à gauche ou au-dessus de l'écran principal ont des valeurs négatives.")
        )
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        grid.addWidget(self.mode, 0, 0, 1, 4)
        grid.addWidget(self.relative, 1, 0, 1, 4)
        grid.addWidget(self.points, 2, 0, 1, 4)
        grid.addWidget(self.pick_button, 3, 0, 1, 2)
        grid.addWidget(self.manual_button, 3, 2, 1, 1)
        grid.addWidget(self.remove_button, 3, 3, 1, 1)
        self.xy_labels = [QLabel("X"), QLabel("Y")]
        grid.addWidget(self.xy_labels[0], 4, 0)
        grid.addWidget(self.x, 4, 1)
        grid.addWidget(self.xy_labels[1], 4, 2)
        grid.addWidget(self.y, 4, 3)
        grid.addWidget(self.add_button, 5, 0, 1, 4)
        self._area_labels = []
        for index, (name, spin) in enumerate(zip(("X", "Y", tr("Largeur"), tr("Hauteur")), self.area, strict=True)):
            label = QLabel(name)
            self._area_labels.append(label)
            grid.addWidget(label, 6 + index // 2, (index % 2) * 2)
            grid.addWidget(spin, 6 + index // 2, (index % 2) * 2 + 1)
        grid.addWidget(self.area_pick, 8, 0, 1, 4)
        grid.addWidget(self.note, 9, 0, 1, 4)
        self.mode.currentIndexChanged.connect(self._sync)
        self.relative.toggled.connect(lambda _c: self.changed.emit())
        self.add_button.clicked.connect(lambda: self._add((self.x.value(), self.y.value())))
        self.remove_button.clicked.connect(self._remove)
        self.manual_button.toggled.connect(lambda _c: self._sync())
        self.points.itemSelectionChanged.connect(self._sync_points)
        self.pick_button.clicked.connect(self._pick_point)
        self.area_pick.clicked.connect(self._pick_area)
        for spin in self.area:
            spin.valueChanged.connect(lambda _v: self.changed.emit())
        self._sync()

    def _current_mode(self) -> str:
        return self._modes[self.mode.currentIndex()]

    def _sync(self) -> None:
        mode = self._current_mode()
        for widget in (self.pick_button, self.manual_button, self.remove_button):
            widget.setVisible(mode == "points")
        for widget in (self.x, self.y, self.add_button, *self.xy_labels):
            widget.setVisible(mode == "points" and self.manual_button.isChecked())
        self._sync_points()
        for widget in (*self.area, self.area_pick, *self._area_labels):
            widget.setVisible(mode == "area")
        self.relative.setVisible(mode != "current")
        self.note.setText(
            tr("Le clic a lieu sous le pointeur actuel ; il doit se trouver sur la fenêtre cible.") if mode == "current"
            else tr("Les positions sont utilisées l'une après l'autre, en boucle.")
        )  # fmt: skip
        self.changed.emit()

    def _sync_points(self) -> None:
        """Show the list only when it has points, sized to them; Retirer needs a selected point."""
        count = self.points.count()
        self.points.setVisible(self._current_mode() == "points" and count > 0)
        row = self.points.sizeHintForRow(0) if count else 0
        self.points.setFixedHeight(min(count, 4) * max(row, 26) + 2 * self.points.frameWidth() + 6)
        self.remove_button.setEnabled(bool(self.points.selectedItems()))

    def _add(self, point: tuple[int, int]) -> None:
        self.points.addItem(f"{point[0]}, {point[1]}")
        self.points.item(self.points.count() - 1).setData(Qt.ItemDataRole.UserRole, point)
        self._sync_points()
        self.changed.emit()

    def _remove(self) -> None:
        for item in self.points.selectedItems():
            self.points.takeItem(self.points.row(item))
        self._sync_points()
        self.changed.emit()

    def _to_local(self, x: int, y: int) -> tuple[int, int]:
        if self.relative.isChecked():
            origin = self.origin_provider()
            if origin is not None:
                return x - origin[0], y - origin[1]
        return x, y

    def _pick_point(self) -> None:
        ScreenPicker(self.service, area=False, on_done=lambda p: p and self._add(self._to_local(*p))).start()

    def _pick_area(self) -> None:
        def done(rect: tuple | None) -> None:
            if rect:
                x, y = self._to_local(rect[0], rect[1])
                for spin, value in zip(self.area, (x, y, rect[2], rect[3]), strict=True):
                    spin.setValue(value)

        ScreenPicker(self.service, area=True, on_done=done).start()

    def get(self) -> Position:
        mode = self._current_mode()
        if mode == "current":
            return Position()
        if mode == "points":
            pts = [tuple(self.points.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.points.count())]
            return Position("points", pts, relative=self.relative.isChecked())  # type: ignore[arg-type]
        return Position("area", area=tuple(s.value() for s in self.area), relative=self.relative.isChecked())  # type: ignore[arg-type]

    def set(self, pos: Position) -> None:
        mode = pos.mode if pos.mode in self._modes else self._modes[0]
        self.mode.setCurrentIndex(self._modes.index(mode))
        self.relative.setChecked(pos.relative)
        self.points.clear()
        for point in pos.points:
            self._add(tuple(point))  # type: ignore[arg-type]
        self._sync_points()
        if pos.area:
            for spin, value in zip(self.area, pos.area, strict=True):
                spin.setValue(value)


# ---------------------------------------------------------------------------------------------- picker


class _Overlay(QWidget):
    def __init__(self, owner: ScreenPicker, screen, parent: QWidget | None = None) -> None:
        # A parent matters when a modal dialog is open: Windows-wise Qt blocks every window outside the dialog's own
        # hierarchy (clicks make the "error" beep), so the overlays must belong to it.
        super().__init__(
            parent, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        )
        self.owner = owner
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(4, 20, 36, 110))
        local = self.mapFromGlobal(self.cursor().pos())
        p.setPen(QPen(QColor("#27E0FF"), 1))
        p.drawLine(0, local.y(), self.width(), local.y())
        p.drawLine(local.x(), 0, local.x(), self.height())
        if self.owner.area and self.owner.start_logical is not None:
            rect = QRect(self.mapFromGlobal(self.owner.start_logical), local).normalized()
            p.setPen(QPen(QColor("#FFC266"), 2))
            p.drawRect(rect)
        x, y = self.owner.physical()
        text = f"{x}, {y}   {self.owner.help}"
        p.fillRect(QRect(local.x() + 14, local.y() + 14, 380, 24), QColor(6, 29, 48, 230))
        p.setPen(QColor("#E0F2FC"))
        p.drawText(local.x() + 20, local.y() + 31, text)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.owner.pressed()
        else:
            self.owner.finish(None)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.owner.released()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.owner.finish(None)


class ScreenPicker:
    """Full-screen overlay on every monitor returning physical pixel coordinates (negative ones included)."""

    def __init__(self, service: AppService, *, area: bool, on_done: Callable[[tuple | None], None]):
        self.service, self.area, self.on_done = service, area, on_done
        self.help = (
            tr("Glisser : dessiner · Échap : annuler") if area else tr("Clic : choisir · Échap ou clic droit : annuler")
        )
        self.start_physical: tuple[int, int] | None = None
        self.start_logical: QPoint | None = None
        self.overlays: list[_Overlay] = []
        self._hidden: list[QWidget] = []
        self._timer = QTimer()
        self._timer.timeout.connect(lambda: [o.update() for o in self.overlays])

    def physical(self) -> tuple[int, int]:
        return self.service.backend.cursor_pos()

    def start(self) -> None:
        for top in QApplication.topLevelWidgets():
            if top.isVisible():
                top.setWindowOpacity(0.0)  # not hide(): hiding a modal dialog would end it
                self._hidden.append(top)
        modal = QApplication.activeModalWidget()
        for screen in QApplication.screens():
            overlay = _Overlay(self, screen, modal)
            overlay.show()
            self.overlays.append(overlay)
        if self.overlays:
            self.overlays[0].activateWindow()
            self.overlays[0].setFocus()
            self.overlays[0].grabKeyboard()  # Escape must cancel whichever monitor the pointer is on
        self._timer.start(30)
        _alive.append(self)

    def pressed(self) -> None:
        if self.area:
            self.start_physical, self.start_logical = self.physical(), self.overlays[0].cursor().pos()
        else:
            self.finish(self.physical())

    def released(self) -> None:
        if self.area and self.start_physical is not None:
            (x0, y0), (x1, y1) = self.start_physical, self.physical()
            self.finish((min(x0, x1), min(y0, y1), abs(x1 - x0) + 1, abs(y1 - y0) + 1))

    def finish(self, result: tuple | None) -> None:
        self._timer.stop()
        for overlay in self.overlays:
            overlay.releaseKeyboard()
            overlay.close()
            overlay.deleteLater()  # a child of the open dialog: it must not pile up there
        self.overlays = []
        for top in self._hidden:
            top.setWindowOpacity(1.0)
        if self in _alive:
            _alive.remove(self)
        self.on_done(result)


_alive: list[ScreenPicker] = []  # pickers stay referenced while their overlays are shown
