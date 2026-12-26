"""Home and AutoTap pages."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)  # fmt: skip

from ..engine import EngineBusy, target_matches
from ..models import (
    BUTTONS,
    Action,
    Interval,
    Macro,
    StopConditions,
    Target,
    ValidationError,
    new_id,
    validate_macro,
)
from ..service import AppService
from .errors import show_error
from .theme import tr
from .widgets import (
    DurationEdit,
    IntervalEditor,
    PositionEditor,
    StopEditor,
    TargetPicker,
    TriggerEditor,
    boxed,
    button_row,
    confirm,
    labeled,
)  # fmt: skip

RESULT_LABELS = {"completed": "Terminée", "error": "Erreur", "skipped": "Ignorée", "missed": "Manquée"}


def scrolling(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(content)
    return area


def page_layout(page: QWidget, title: str, subtitle: str = "") -> QVBoxLayout:
    page.setObjectName("page")
    root = QVBoxLayout(page)
    heading = QLabel(title)
    heading.setObjectName("title")
    heading.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    root.addWidget(heading)
    if subtitle:
        note = QLabel(subtitle)
        note.setObjectName("muted")
        note.setWordWrap(True)
        note.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        root.addWidget(note)
    return root


QUICK_ID = "quick"  # the profile behind the Autoclicker tab: AutoTap does not list it


def bring_target_forward(service: AppService, target: Target) -> None:
    """The window was chosen explicitly, so Start puts it in front: no need to click in it during the countdown."""
    try:
        for info in service.backend.list_windows():
            if target_matches(target, info):  # same rule as the engine's focus gate
                service.backend.activate_window(info.hwnd)
                return
    except Exception:  # noqa: BLE001 - best effort: the engine waits for the window to be in front anyway
        pass


def start_with_messages(parent: QWidget, service: AppService, macro: Macro, *, dry_run: bool = False) -> bool:
    """Start from a button: explain a refusal in a dialog. Returns True when the run started."""
    try:
        service.start(macro, dry_run=dry_run, origin="manual")
        return True
    except EngineBusy:
        QMessageBox.information(
            parent, "OctoTap", tr("Une automatisation est déjà active : une seule peut tourner à la fois.")
        )
    except ValidationError as error:
        show_error(parent, tr("Configuration invalide :") + "\n• " + "\n• ".join(error.problems))
    return False


class AutoTapPage(QWidget):
    """Autoclicker and key repeater: a profile is a macro with a single action."""

    BUTTON_NAMES = (tr("Gauche"), tr("Droit"), tr("Milieu"), tr("Bouton précédent (4)"), tr("Bouton suivant (5)"))

    def __init__(self, service: AppService):
        super().__init__()
        self.service = service
        self.current_id = new_id()
        root = page_layout(
            self, tr("AutoTap"), tr("Répète un clic ou une touche. Un profil AutoTap est une macro à une seule action.")
        )
        content = QWidget()
        content.setObjectName("page")
        body = QVBoxLayout(content)

        bar = QHBoxLayout()
        self.profiles = QComboBox()
        self.name = QLineEdit()
        self.name.setPlaceholderText(tr("Nom du profil"))
        self.new_button, self.save_button = QPushButton(tr("Nouveau")), QPushButton(tr("Sauvegarder"))
        self.copy_button, self.delete_button = QPushButton(tr("Dupliquer")), QPushButton(tr("Supprimer"))
        for widget in (self.profiles, self.name):
            bar.addWidget(widget, 1)
        body.addLayout(bar)
        body.addLayout(button_row(self.new_button, self.save_button, self.copy_button, self.delete_button))

        left, right = QVBoxLayout(), QVBoxLayout()
        body.addLayout(left)
        body.addLayout(right)

        what = QGroupBox(tr("Action"))
        what_layout = QGridLayout(what)
        self.kind = QComboBox()
        self.kind.addItems([tr("Clic de souris"), tr("Touche du clavier")])
        self.button = QComboBox()
        self.button.addItems(self.BUTTON_NAMES)
        self.click_type = QComboBox()
        self.click_type.addItems([tr("Clic simple"), tr("Double-clic")])
        self.key = QLineEdit()
        self.key.setPlaceholderText(tr("Touche : a, enter, space, f5, num5, ctrl…"))
        self.position = PositionEditor(service)
        what_layout.addWidget(self.kind, 0, 0, 1, 2)
        self.mouse_widgets = [self.button, self.click_type, self.position]
        what_layout.addWidget(self.button, 1, 0)
        what_layout.addWidget(self.click_type, 1, 1)
        what_layout.addWidget(self.position, 2, 0, 1, 2)
        what_layout.addWidget(self.key, 3, 0, 1, 2)
        self.hold = QSpinBox()
        self.hold.setRange(0, 5000)
        self.hold.setSuffix(" ms")
        self.hold.setToolTip(
            tr("Temps pendant lequel la touche ou le bouton reste enfoncé (les jeux ont besoin de 30 à 50 ms).")
        )
        what_layout.addWidget(QLabel(tr("Appui")), 4, 0)
        what_layout.addWidget(self.hold, 4, 1)
        left.addWidget(what)

        cadence = QGroupBox(tr("Cadence"))
        cadence_layout = QVBoxLayout(cadence)
        self.interval = IntervalEditor()
        self.countdown = DurationEdit(3000, 3_600_000)
        cadence_layout.addWidget(self.interval)
        cadence_layout.addWidget(labeled(tr("Compte à rebours initial"), self.countdown))
        left.addWidget(cadence)
        left.addStretch(1)

        self.stop = StopEditor(cycles=False)
        right.addWidget(boxed(tr("Conditions d'arrêt"), self.stop))
        self.target = TargetPicker(service)
        right.addWidget(boxed(tr("Fenêtre cible"), self.target))
        self.trigger = TriggerEditor(service)
        right.addWidget(boxed(tr("Activation par raccourci"), self.trigger))
        right.addStretch(1)

        self.problems = QLabel()
        self.problems.setObjectName("error")
        self.problems.setWordWrap(True)
        body.addWidget(self.problems)
        actions = QHBoxLayout()
        self.start_button = QPushButton(tr("Démarrer"))
        self.start_button.setObjectName("primary")
        self.dry_button = QPushButton(tr("Simulation (aucune entrée réelle)"))
        actions.addWidget(self.start_button)
        actions.addWidget(self.dry_button, 1)
        body.addLayout(actions)
        root.addWidget(scrolling(content), 1)

        self.position.origin_provider = self.target.window_origin
        self.kind.currentIndexChanged.connect(self._sync)
        self.trigger.changed.connect(lambda: self.stop.allow_release(self.trigger.get().kind == "hold"))
        for signal in (
            self.interval.changed,
            self.stop.changed,
            self.target.changed,
            self.trigger.changed,
            self.position.changed,
        ):
            signal.connect(self._validate)
        self.key.textChanged.connect(lambda _t: self._validate())
        self.profiles.activated.connect(self._load_selected)
        self.new_button.clicked.connect(self.new_profile)
        self.save_button.clicked.connect(self.save)
        self.copy_button.clicked.connect(self._duplicate)
        self.delete_button.clicked.connect(self._delete)
        self.start_button.clicked.connect(lambda: self._start(False))
        self.dry_button.clicked.connect(lambda: self._start(True))
        self.new_profile()
        self.refresh()

    def _sync(self) -> None:
        mouse = self.kind.currentIndex() == 0
        for widget in self.mouse_widgets:
            widget.setVisible(mouse)
        self.key.setVisible(not mouse)
        if getattr(self, "_mouse_mode", None) != mouse:  # each kind has its own sensible default
            self._mouse_mode = mouse
            self.hold.setValue(0 if mouse else 50)
        self._validate()

    def form_to_macro(self) -> Macro:
        if self.kind.currentIndex() == 0:
            action = Action(
                "mouse_click", button=BUTTONS[self.button.currentIndex()], clicks=1 + self.click_type.currentIndex(),
                position=self.position.get(), hold_ms=float(self.hold.value()),
            )  # fmt: skip
        else:
            action = Action("key_press", key=self.key.text().strip(), hold_ms=float(self.hold.value()))
        trigger = self.trigger.get()
        stop = self.stop.get()
        stop.until_release = stop.until_release and trigger.kind == "hold"
        return Macro(
            id=self.current_id, name=self.name.text().strip() or tr("Profil AutoTap"), kind="autotap", actions=[action],
            interval=self.interval.get(), stop=stop, target=self.target.get(), trigger=trigger, countdown_ms=self.countdown.value_ms(),
        )  # fmt: skip

    def macro_to_form(self, m: Macro) -> None:
        self.current_id = m.id
        self.trigger.binding_id = f"macro:{m.id}"
        action = m.actions[0]
        self.name.setText(m.name)
        self.kind.setCurrentIndex(0 if action.kind == "mouse_click" else 1)
        if action.kind == "mouse_click":
            self.button.setCurrentIndex(BUTTONS.index(action.button))
            self.click_type.setCurrentIndex(action.clicks - 1)
            self.position.set(action.position)
        else:
            self.key.setText(action.key)
        self._sync()  # switches the default hold first, then the saved value wins
        self.hold.setValue(round(action.hold_ms))
        self.interval.set(m.interval)
        self.stop.set(m.stop)
        self.target.set(m.target)
        self.trigger.set(m.trigger)
        self.countdown.set_ms(m.countdown_ms)
        self._sync()

    def _validate(self) -> list[str]:
        problems = validate_macro(self.form_to_macro(), self.service.limits)
        self.problems.setText("• " + "\n• ".join(problems) if problems else "")
        return problems

    def new_profile(self) -> None:
        self.current_id = new_id()
        self.profiles.setCurrentIndex(-1)
        fresh = Macro(
            id=self.current_id, name=tr("Nouveau profil"), kind="autotap", actions=[Action("mouse_click")],
            interval=Interval(ms=100.0), stop=StopConditions(max_clicks=50),
            countdown_ms=self.service.settings.default_countdown_ms,
        )  # fmt: skip
        self.macro_to_form(fresh)

    def refresh(self) -> None:
        self.profiles.blockSignals(True)
        self.profiles.clear()
        for m in self.service.profiles:
            if m.id == QUICK_ID:  # the Autoclicker tab owns that profile
                continue
            self.profiles.addItem(m.name, m.id)
        self.profiles.setCurrentIndex(self.profiles.findData(self.current_id))
        self.profiles.blockSignals(False)

    def _load_selected(self, index: int) -> None:
        macro = self.service.get_macro(self.profiles.itemData(index))
        if macro is not None:
            self.macro_to_form(macro)

    def save(self) -> None:
        try:
            self.service.save_macro(self.form_to_macro())
        except ValidationError as error:
            show_error(self, tr("Profil invalide :") + "\n• " + "\n• ".join(error.problems))
            return
        self.refresh()

    def _duplicate(self) -> None:
        if self.service.get_macro(self.current_id) is not None:
            self.macro_to_form(self.service.duplicate_macro(self.current_id))
            self.refresh()

    def _delete(self) -> None:
        if self.service.get_macro(self.current_id) is None:
            return
        if confirm(self, tr("Supprimer ce profil ?")):
            self.service.delete_macro(self.current_id)
            self.new_profile()
            self.refresh()

    def _start(self, dry: bool) -> None:
        start_with_messages(self, self.service, self.form_to_macro(), dry_run=dry)


__all__ = ["AutoTapPage", "page_layout", "scrolling", "start_with_messages"]
