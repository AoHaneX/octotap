"""The Autoclicker tab: choose what to press, how often and how many times, then one big Start button.

Three cards (Action, Rythme, Durée), every row is a label on the left and a field on the right, so that
everything lines up. Intervals are typed, not stepped: a spin box is a poor fit for 5 ms .. 10 min.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QRegularExpression, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)  # fmt: skip

from ..engine import Snapshot
from ..keys import key_name_of_vk
from ..machine import State
from ..models import Action, Interval, Macro, Position, StopConditions, Target
from ..service import AppService
from ..store import Hotkeys
from .pages_run import QUICK_ID, bring_target_forward, start_with_messages
from .theme import tr
from .widgets import HotkeyEdit, ScreenPicker, pause_reason_text

UNITS = (("ms", 1.0), ("s", 1000.0), ("min", 60_000.0))
CHOICES = (
    ("left", tr("Clic gauche")), ("right", tr("Clic droit")), ("middle", tr("Clic milieu")),
    ("key", tr("Touche du clavier")),
)  # fmt: skip
NUMBER = QRegularExpressionValidator(QRegularExpression(r"[0-9]{0,7}([.,][0-9]{0,3})?"))
WHOLE = QRegularExpressionValidator(QRegularExpression(r"[0-9]{0,8}"))


def number(text: str, default: float = 0.0) -> float:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return default


def lab(text: str) -> QLabel:
    """Row label with a common width, so that the fields of the three cards line up."""
    label = QLabel(text)
    label.setFixedWidth(88)
    return label


def field(text: str, width: int = 90) -> QLineEdit:
    edit = QLineEdit(text)
    edit.setFixedWidth(width)
    return edit


def row(*widgets: QWidget, stretch: bool = True) -> QWidget:
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    if stretch:
        layout.addStretch(1)
    return holder


class KeyCapture(QWidget):
    """The key to repeat, drawn as a key cap. "Changer" waits for the next key press."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.key = ""
        self.cap = QLabel()
        self.cap.setObjectName("keycap")
        self.cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.button = QPushButton()
        self.button.setCheckable(True)
        self.button.toggled.connect(self._toggled)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.cap)
        layout.addWidget(self.button)
        layout.addStretch(1)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._show()

    def _show(self) -> None:
        waiting = self.button.isChecked()
        label = self.key.upper() if len(self.key) == 1 else self.key
        self.cap.setText(tr("Appuyez…") if waiting else label or "?")
        self.cap.setProperty("waiting", waiting)
        self.cap.style().unpolish(self.cap)
        self.cap.style().polish(self.cap)
        self.button.setText(tr("Annuler") if waiting else tr("Changer") if self.key else tr("Choisir"))

    def _toggled(self, on: bool) -> None:
        if on:
            self.setFocus()
            self.grabKeyboard()
        else:
            self.releaseKeyboard()
        self._show()

    def set_key(self, key: str) -> None:
        self.key = key
        self._show()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not self.button.isChecked() or event.isAutoRepeat():
            return super().keyPressEvent(event)
        name = key_name_of_vk(event.nativeVirtualKey())
        if name:
            self.key = name
            self.button.setChecked(False)
            self.changed.emit()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self.button.setChecked(False)
        super().focusOutEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.button.setChecked(False)  # a page change must not leave the keyboard grabbed
        super().hideEvent(event)


class WindowPicker(QDialog):
    """Open windows as pictures, like a screen-share picker. ``chosen`` holds (title, process) once one is clicked."""

    THUMB = QSize(200, 125)

    def __init__(self, service: AppService, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Choisir une fenêtre"))
        self.resize(480, 520)
        self.chosen: tuple[str, str] | None = None
        outer = QVBoxLayout(self)
        outer.addWidget(QLabel(tr("Cliquez sur la fenêtre à contrôler.")))
        holder = QWidget()
        holder.setObjectName("page")
        grid = QGridLayout(holder)
        try:
            found = [w for w in service.backend.list_windows() if not w.own]
        except Exception:  # noqa: BLE001 - listing is best effort
            found = []
        for index, info in enumerate(found):
            grid.addWidget(self._card(service, info), index // 2, index % 2)
        grid.setRowStretch(len(found) // 2 + 1, 1)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setWidget(holder)
        outer.addWidget(scroller, 1)

    def _card(self, service: AppService, info) -> QPushButton:
        button = QPushButton()
        button.setObjectName("seg")
        button.setToolTip(info.label)
        button.setStyleSheet(f"QPushButton {{ min-height: {self.THUMB.height() + 50}px; padding: 0; }}")
        layout = QVBoxLayout(button)
        layout.setContentsMargins(6, 6, 6, 6)
        picture = QLabel()
        picture.setFixedSize(self.THUMB)
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        raw = None
        try:
            raw = service.backend.capture_window(info.hwnd)
        except Exception:  # noqa: BLE001 - a window that cannot be drawn shows its name instead
            pass
        if raw:
            width, height, pixels = raw
            image = QImage(pixels, width, height, width * 4, QImage.Format.Format_RGB32).copy()
            picture.setPixmap(QPixmap.fromImage(image).scaled(
                self.THUMB, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))  # fmt: skip
        else:
            picture.setText(info.process or "?")
        name = QLabel(button.fontMetrics().elidedText(info.title or info.process, Qt.TextElideMode.ElideRight, 190))
        name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(picture)
        layout.addWidget(name)
        button.clicked.connect(lambda: self._pick(info.title, info.process))
        return button

    def _pick(self, title: str, process: str) -> None:
        self.chosen = (title, process)
        self.accept()


class WindowCombo(QComboBox):
    """The open windows, listed again each time the list opens (like a screen-share picker)."""

    def __init__(self, service: AppService) -> None:
        super().__init__()
        self.service = service
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def reload(self) -> None:
        current = self.currentData()
        self.blockSignals(True)
        self.clear()
        try:
            found = [w for w in self.service.backend.list_windows() if not w.own]
        except Exception:  # noqa: BLE001 - listing is best effort
            found = []
        for info in found:
            self.addItem(info.label, (info.title, info.process))
        if current is not None:
            self.select(*current)
        else:
            self.setCurrentIndex(-1)
        self.blockSignals(False)

    def select(self, title: str, process: str) -> None:
        """Show this window; a window that is not open right now stays listed so that the choice is not lost."""
        index = self.findData((title, process))
        if index < 0:
            self.addItem(f"{title} ({process})" if process else title, (title, process))
            index = self.count() - 1
        self.setCurrentIndex(index)

    def showPopup(self) -> None:  # noqa: N802
        self.reload()
        super().showPopup()


def card(title: str) -> tuple[QFrame, QFormLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    outer = QVBoxLayout(frame)
    outer.setContentsMargins(12, 8, 12, 10)
    outer.setSpacing(4)
    heading = QLabel(title)
    heading.setObjectName("heading")
    outer.addWidget(heading)
    form = QFormLayout()
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(6)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    outer.addLayout(form)
    return frame, form


def rate_text(ms: float) -> str:
    """The pace as a rate, in the unit that keeps the number readable (never "0 per second")."""
    if ms <= 0:
        return ""
    per_second = 1000 / ms
    if per_second >= 1:
        return tr("≈ {r:g} par seconde").format(r=round(per_second, 2))
    if per_second * 60 >= 1:
        return tr("≈ {r:g} par minute").format(r=round(per_second * 60, 1))
    return tr("≈ {r:g} par heure").format(r=round(per_second * 3600, 1))


class QuickPanel(QWidget):
    layoutChanged = Signal()  # rows were shown or hidden: the window may want another height

    def __init__(self, service: AppService):
        super().__init__()
        self.setObjectName("page")
        self.service = service
        self.point: tuple[int, int] | None = None
        self._note = ""  # a form problem to show instead of the state
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # Action ----------------------------------------------------------------------------------
        action_card, action = card(tr("Action"))
        self.choice_box = QComboBox()
        for value, label in CHOICES:
            self.choice_box.addItem(label, value)
        self.key_capture = KeyCapture()
        self.kind = QComboBox()
        self.kind.addItem(tr("Simple"), 1)
        self.kind.addItem(tr("Double"), 2)
        self.position = QComboBox()
        self.position.addItem(tr("Sous le curseur"), "here")
        self.position.addItem(tr("Point fixe"), "fixed")
        self.pick = QPushButton(tr("Choisir le point"))
        self.point_label = QLabel()
        self.point_label.setObjectName("muted")
        action.addRow(lab(tr("Bouton")), self.choice_box)
        action.addRow(lab(tr("Touche")), self.key_capture)
        action.addRow(lab(tr("Clic")), row(self.kind, self.position, stretch=False))
        action.addRow(lab(""), row(self.pick, self.point_label))
        self.choice_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for combo in (self.kind, self.position):
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.target_mode = QComboBox()
        self.target_mode.addItem(tr("Celle où je clique après le départ"), "active")
        self.target_mode.addItem(tr("Une fenêtre précise"), "window")
        self.target_mode.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.window_box = WindowCombo(service)
        self.window_box.setToolTip(tr("OctoTap n'agit que lorsque cette fenêtre est au premier plan."))
        action.addRow(lab(tr("Fenêtre")), self.target_mode)
        self.browse = QPushButton(tr("Aperçus…"))
        self.browse.clicked.connect(self._browse)
        action.addRow(lab(""), row(self.window_box, self.browse, stretch=False))
        self.action_form = action
        root.addWidget(action_card)

        # Rhythm ----------------------------------------------------------------------------------
        rhythm_card, rhythm = card(tr("Rythme"))
        self.every = field("100")
        self.every.setValidator(NUMBER)
        self.unit = QComboBox()
        self.unit.addItems([u for u, _f in UNITS])
        self.unit.setFixedWidth(90)
        self.rate = QLabel()
        self.rate.setObjectName("muted")
        self.vary = QCheckBox(tr("Varier le rythme"))
        self.vary.setToolTip(tr("Chaque délai change un peu, au hasard, pour une cadence moins régulière"))
        self.vary_percent = field("30", 60)
        self.vary_percent.setValidator(WHOLE)
        self.vary_percent.setEnabled(False)
        rhythm.addRow(lab(tr("Toutes les")), row(self.every, self.unit, self.rate))
        rhythm.addRow(lab(""), row(self.vary, QLabel("±"), self.vary_percent, QLabel("%")))
        self.hold = field("0", 60)  # keys get 50 ms in _sync: games read the key state once per tick
        self.hold.setValidator(WHOLE)
        self.hold.setToolTip(
            tr("Temps pendant lequel la touche ou le bouton reste enfoncé. Les jeux ont besoin d'au moins 30 à 50 ms.")
        )
        rhythm.addRow(lab(tr("Appui")), row(self.hold, QLabel("ms")))
        root.addWidget(rhythm_card)

        # Duration --------------------------------------------------------------------------------
        duration_card, duration = card(tr("Durée"))
        self.repeat = QComboBox()
        self.repeat.addItem(tr("Jusqu'à l'arrêt"), "forever")
        self.repeat.addItem(tr("Un nombre de fois"), "times")
        self.times = field("100", 90)
        self.times.setValidator(WHOLE)
        self.countdown = field(str(max(0, round(service.settings.default_countdown_ms / 1000))), 60)
        self.countdown.setValidator(WHOLE)
        self.control = HotkeyEdit()
        self.times_unit = QLabel(tr("fois"))
        duration.addRow(lab(tr("Répéter")), row(self.repeat, self.times, self.times_unit))
        duration.addRow(lab(tr("Départ après")), row(self.countdown, QLabel(tr("secondes"))))
        duration.addRow(lab(tr("Raccourci")), self.control)
        root.addWidget(duration_card)

        # Start -----------------------------------------------------------------------------------
        self.start = QPushButton()
        self.start.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # a stray Space or Enter must never press Start
        self.start.setStyleSheet("min-height: 42px; font-size: 17px; border-radius: 10px;")
        root.addWidget(self.start)
        self.status = QLabel()
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.control_problem = QLabel()
        self.control_problem.setObjectName("error")
        self.control_problem.setWordWrap(True)
        self.control_problem.setVisible(False)
        root.addWidget(self.control_problem)
        root.addStretch(1)

        self.pick.clicked.connect(self._pick)
        self.start.clicked.connect(self.toggle)
        self.control.changed.connect(self._control_changed)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(300)
        self._save_timer.timeout.connect(self.commit)
        for signal in (  # these change the form (layout, hints) and the saved settings
            self.choice_box.currentIndexChanged, self.position.currentIndexChanged,
            self.target_mode.currentIndexChanged, self.repeat.currentIndexChanged, self.unit.currentIndexChanged,
            self.key_capture.changed, self.vary.toggled, self.every.textChanged,
        ):  # fmt: skip
            signal.connect(self._touched)
        for signal in (  # these only change the saved settings
            self.kind.currentIndexChanged, self.window_box.currentIndexChanged, self.times.textChanged,
            self.countdown.textChanged, self.vary_percent.textChanged, self.hold.textChanged,
        ):  # fmt: skip
            signal.connect(lambda *_args: self._save_timer.start())
        if (saved := service.get_macro(QUICK_ID)) is not None:
            self.load(saved)
        self._show_point()
        self._sync()
        self.refresh()
        self.update_from(service.engine.snapshot())

    # -- form state
    def choice(self) -> str:
        return self.choice_box.currentData()

    def base_ms(self) -> float:
        return number(self.every.text()) * UNITS[self.unit.currentIndex()][1]

    def _touched(self, *_args) -> None:
        self._sync()
        self._save_timer.start()

    def _sync(self) -> None:
        keyboard = self.choice() == "key"
        fixed = not keyboard and self.position.currentData() == "fixed"
        form = self.action_form
        form.setRowVisible(1, keyboard)
        form.setRowVisible(2, not keyboard)
        form.setRowVisible(3, fixed)
        form.setRowVisible(5, self.target_mode.currentData() == "window")
        if getattr(self, "_keyboard_mode", None) != keyboard:  # each mode has its own sensible default
            self._keyboard_mode = keyboard
            self.hold.setText("50" if keyboard else "0")
        self.layoutChanged.emit()
        self.times.setVisible(self.repeat.currentData() == "times")
        self.times_unit.setVisible(self.repeat.currentData() == "times")
        self.vary_percent.setEnabled(self.vary.isChecked() and self.vary.isEnabled())
        ms = self.base_ms()
        self.rate.setText(rate_text(ms))

    def _control_changed(self) -> None:
        text = self.control.text()
        current = self.service.settings.hotkeys.start
        problem = self.service.hotkey_problem("control:start", text) if text and text != current else ""
        self.control_problem.setText(problem)
        self.control_problem.setVisible(bool(problem))
        if problem or text == current:
            return
        s = self.service.settings
        self.service.save_settings(replace(s, hotkeys=Hotkeys(**{**s.hotkeys.__dict__, "start": text})))

    # -- macro <-> form
    def macro(self) -> Macro:
        choice = self.choice()
        if choice == "key":
            action = Action("key_press", key=self.key_capture.key, hold_ms=number(self.hold.text()))
        else:
            fixed = self.position.currentData() == "fixed" and self.point is not None
            position = Position("points", [self.point]) if fixed else Position()
            action = Action(
                "mouse_click", button=choice, clicks=self.kind.currentData(), position=position,
                hold_ms=number(self.hold.text()),
            )  # fmt: skip
        target = Target("active")
        if self.target_mode.currentData() == "window" and self.window_box.currentData():
            target = Target("window", *self.window_box.currentData())
        base = self.base_ms()
        if self.vary.isChecked():
            spread = min(90, number(self.vary_percent.text(), 30)) / 100
            interval = Interval(mode="random", min_ms=max(1.0, base * (1 - spread)), max_ms=base * (1 + spread))
        else:
            interval = Interval(mode="fixed", ms=base)
        times = int(number(self.times.text(), 1))
        return Macro(
            id=QUICK_ID, name=tr("Clic rapide"), kind="autotap", actions=[action], interval=interval,
            stop=StopConditions(max_actions=times) if self.repeat.currentData() == "times" else StopConditions(),
            target=target, countdown_ms=number(self.countdown.text()) * 1000.0,
        )  # fmt: skip

    def load(self, m: Macro) -> None:
        iv = m.interval
        base = (iv.min_ms + iv.max_ms) / 2 if iv.mode == "random" else iv.ms
        self.vary.setChecked(iv.mode == "random")
        if iv.mode == "random" and base > 0:
            self.vary_percent.setText(str(max(1, min(90, round((iv.max_ms - iv.min_ms) / 2 / base * 100)))))
        index = max((i for i, (_u, factor) in enumerate(UNITS) if base >= factor), default=0)
        self.unit.setCurrentIndex(index)
        self.every.setText(f"{base / UNITS[index][1]:.3f}".rstrip("0").rstrip("."))
        if m.actions:
            a = m.actions[0]
            if a.kind == "key_press":
                self.choice_box.setCurrentIndex(self.choice_box.findData("key"))
                self.key_capture.set_key(a.key)
                self.hold.setText(f"{a.hold_ms or 50:g}")  # profiles saved before this field had 0
            else:
                self.choice_box.setCurrentIndex(max(0, self.choice_box.findData(a.button)))
                self.kind.setCurrentIndex(max(0, self.kind.findData(a.clicks)))
                if a.position.mode == "points" and a.position.points:
                    self.point = tuple(a.position.points[0])  # type: ignore[assignment]
                    self.position.setCurrentIndex(self.position.findData("fixed"))
                self.hold.setText(f"{a.hold_ms:g}")
        if count := m.stop.max_actions or m.stop.max_clicks:  # a key press is an action, not a click
            self.times.setText(str(count))
            self.repeat.setCurrentIndex(self.repeat.findData("times"))
        self.countdown.setText(str(round(m.countdown_ms / 1000)))
        if m.target.mode == "window":
            self.window_box.select(m.target.title, m.target.process)
            self.target_mode.setCurrentIndex(self.target_mode.findData("window"))

    def refresh(self) -> None:
        hot = self.service.settings.hotkeys
        self.control.edit.blockSignals(True)
        self.control.set_text(hot.start)
        self.control.edit.blockSignals(False)
        self.start.setToolTip(
            tr("Après Démarrer, cliquez dans la fenêtre à contrôler : OctoTap agit dans la fenêtre active à la fin "
               "du départ différé, jamais ailleurs.  {stop} = arrêt d'urgence.").format(stop=hot.emergency_stop or "—")
        )  # fmt: skip

    # -- actions
    def _show_point(self) -> None:
        self.point_label.setText(
            tr("X {x}   Y {y}").format(x=self.point[0], y=self.point[1]) if self.point else tr("aucun point choisi")
        )

    def _browse(self) -> None:
        picker = WindowPicker(self.service, self)
        if picker.exec() and picker.chosen:
            self.window_box.reload()
            self.window_box.select(*picker.chosen)
        picker.deleteLater()  # a child of this panel: it would otherwise stay in memory after every opening

    def _pick(self) -> None:
        def done(p: tuple | None) -> None:
            if p:
                self.point = (int(p[0]), int(p[1]))
                self._show_point()
                self.commit()

        ScreenPicker(self.service, area=False, on_done=done).start()

    def commit(self) -> None:
        """Keep the profile up to date, so that the start key runs what the form shows (no click on Start needed)."""
        if self.service.engine.state not in (State.IDLE, State.COMPLETED, State.ERROR):
            return
        if self._problem():
            return
        try:
            self.service.save_macro(self.macro())
        except Exception:  # noqa: BLE001, S110 - an incomplete form is simply not saved yet
            return
        self.service.settings.selected_macro_id = QUICK_ID

    def _problem(self) -> str:
        """What stops the form from running, as a sentence ("" when it is fine)."""
        if self.choice() == "key" and not self.key_capture.key:
            return tr("Choisissez d'abord la touche à répéter.")
        if self.choice() != "key" and self.position.currentData() == "fixed" and self.point is None:
            return tr("Choisissez d'abord le point à cliquer.")
        if self.target_mode.currentData() == "window" and not self.window_box.currentData():
            return tr("Choisissez d'abord la fenêtre à contrôler.")
        if self.base_ms() <= 0:
            return tr("Indiquez un intervalle supérieur à 0.")
        if self.repeat.currentData() == "times" and number(self.times.text()) < 1:
            return tr("Indiquez au moins 1 répétition.")
        return ""

    def _warn(self, text: str) -> None:
        self._note = text
        self.status.setText(text)

    def toggle(self) -> None:
        self._note = ""
        if self.service.engine.state not in (State.IDLE, State.COMPLETED, State.ERROR):
            self.service.stop("Stop button")
            return
        if problem := self._problem():
            self._warn(problem)
            return
        macro = self.macro()
        try:
            self.service.save_macro(macro)
        except Exception as error:  # noqa: BLE001 - ValidationError carries readable problems
            self._warn("• " + "\n• ".join(getattr(error, "problems", [str(error)])))
            return
        self.service.settings.selected_macro_id = QUICK_ID
        if macro.target.mode == "window":
            bring_target_forward(self.service, macro.target)
        start_with_messages(self, self.service, macro)

    def update_from(self, s: Snapshot) -> None:
        idle = s.state in (State.IDLE, State.COMPLETED, State.ERROR)
        key = self.service.settings.hotkeys.start
        self.start.setText((tr("Démarrer") if idle else tr("Arrêter")) + (f"   ·   {key}" if key else ""))
        if self.start.objectName() != ("primary" if idle else "stop"):  # restyling every tick could eat a click
            self.start.setObjectName("primary" if idle else "stop")
            self.start.style().unpolish(self.start)
            self.start.style().polish(self.start)
        for widget in (self.every, self.unit, self.vary, self.times, self.countdown, self.key_capture, self.kind,
                       self.choice_box, self.position, self.repeat, self.pick, self.target_mode, self.window_box, self.browse,
                       self.hold):  # fmt: skip
            widget.setEnabled(idle)
        self.vary_percent.setEnabled(idle and self.vary.isChecked())
        text = ""
        if s.state == State.COUNTDOWN:
            hint = (
                tr("La fenêtre choisie passe au premier plan.")
                if self.target_mode.currentData() == "window"
                else tr("Cliquez maintenant dans la fenêtre à contrôler.")
            )
            text = tr("Départ dans {s:.1f} s").format(s=s.countdown_s) + "\n" + hint
        elif s.pause_reason:
            text = pause_reason_text(s.pause_reason)
        shown = self._note if self._note and s.state in (State.IDLE, State.COMPLETED, State.ERROR) else text
        self.status.setText(shown)
        self.status.setVisible(bool(shown))
