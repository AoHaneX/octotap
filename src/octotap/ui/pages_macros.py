"""Macros page: list, editor with drag-and-drop actions, action dialog, import/export and recording options."""

from __future__ import annotations

import copy
from datetime import datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)  # fmt: skip

from ..engine import EngineBusy
from ..models import (
    ACTION_KINDS,
    BUTTONS,
    Action,
    Macro,
    StopConditions,
    Target,
    Trigger,
    ValidationError,
    new_id,
    validate_action,
    validate_macro,
)
from ..recorder import RecorderOptions
from ..service import MAX_IMPORT_BYTES, AppService
from .errors import show_error
from .pages_run import bring_target_forward, page_layout, scrolling, start_with_messages
from .theme import tr
from .widgets import (
    BackdropDialog,
    DurationEdit,
    IntervalEditor,
    PositionEditor,
    StopEditor,
    TargetPicker,
    TriggerEditor,
    boxed,
    button_row,
    confirm,
    coord_spin,
    labeled,
)

KIND_LABELS = {
    "mouse_click": tr("Clic de souris"), "mouse_down": tr("Maintenir un bouton"), "mouse_up": tr("Relâcher un bouton"),
    "scroll": tr("Défilement"), "mouse_move": tr("Déplacer le curseur"), "mouse_drag": tr("Glisser-déposer"),
    "key_press": tr("Appui sur une touche"), "key_down": tr("Maintenir une touche"), "key_up": tr("Relâcher une touche"),
    "key_combo": tr("Combinaison de touches"), "key_sequence": tr("Séquence de touches"), "type_text": tr("Saisie de texte"),
    "wait": tr("Attente"),
}  # fmt: skip
BUTTON_LABELS = {
    "left": tr("gauche"),
    "right": tr("droit"),
    "middle": tr("milieu"),
    "x1": tr("précédent"),
    "x2": tr("suivant"),
}
# Which form rows each kind uses.
USES = {
    "mouse_click": {"button", "clicks", "hold", "position"}, "mouse_down": {"button", "position"},
    "mouse_up": {"button", "position"}, "scroll": {"scroll", "position"}, "mouse_move": {"relative", "offset", "position"},
    "mouse_drag": {"button", "position", "to", "duration"}, "key_press": {"key", "count", "hold", "gap"},
    "key_down": {"key"}, "key_up": {"key"}, "key_combo": {"combo", "hold"}, "key_sequence": {"sequence", "hold", "gap"},
    "type_text": {"text", "gap"}, "wait": {"duration"},
}  # fmt: skip


def describe_action(a: Action) -> str:
    """One-line French description for the action list. Typed text is never shown."""
    where = ""
    if a.position.mode == "points" and a.position.points:
        where = tr(" en ({x}, {y})").format(x=a.position.points[0][0], y=a.position.points[0][1]) + (
            f" +{len(a.position.points) - 1}" if len(a.position.points) > 1 else ""
        )
    elif a.position.mode == "area":
        where = tr(" dans une zone")
    button = BUTTON_LABELS.get(a.button, a.button)
    text = {
        "mouse_click": (tr("Double-clic {b}") if a.clicks == 2 else tr("Clic {b}")).format(b=button) + where,
        "mouse_down": tr("Maintenir le bouton {b}").format(b=button) + where,
        "mouse_up": tr("Relâcher le bouton {b}").format(b=button) + where,
        "scroll": tr("Défilement vertical {y}, horizontal {x}").format(y=a.dy, x=a.dx) + where,
        "mouse_move": tr("Déplacer de ({x}, {y}) px").format(x=a.dx, y=a.dy)
        if a.relative
        else tr("Déplacer le curseur") + where,
        "mouse_drag": tr("Glisser-déposer (bouton {b})").format(b=button) + where,
        "key_press": tr("Touche {k} ×{n}").format(k=a.key, n=a.count),
        "key_down": tr("Maintenir {k}").format(k=a.key),
        "key_up": tr("Relâcher {k}").format(k=a.key),
        "key_combo": tr("Combinaison {k}").format(k="+".join(a.keys)),
        "key_sequence": tr("Séquence de {n} touches").format(n=len(a.keys)),
        "type_text": tr("Saisie de {n} caractères").format(n=len(a.text)),
        "wait": tr("Attendre {ms} ms").format(ms=round(a.duration_ms)),
    }[a.kind]
    delays = []
    if a.delay_before_ms:
        delays.append(tr("délai avant {ms} ms").format(ms=round(a.delay_before_ms)))
    if a.delay_after_ms:
        delays.append(tr("délai après {ms} ms").format(ms=round(a.delay_after_ms)))
    return text + ("   [" + ", ".join(delays) + "]" if delays else "")


def split_keys(text: str) -> list[str]:
    return [part for part in text.replace("+", " ").replace(",", " ").split() if part]


class ActionDialog(BackdropDialog):
    def __init__(self, service: AppService, action: Action | None, parent: QWidget, target: TargetPicker):
        super().__init__(parent, "action.webp", dim=110)  # dense form: the picture stays behind it
        self.setWindowTitle(tr("Action"))
        self.service = service
        self.rows: dict[str, QWidget] = {}
        layout = QVBoxLayout(self)
        self.kind = QComboBox()
        for kind in ACTION_KINDS:
            self.kind.addItem(KIND_LABELS[kind], kind)
        layout.addWidget(self.kind)
        form = QVBoxLayout()
        layout.addLayout(form)

        def row(name: str, label: str, widget: QWidget) -> QWidget:
            box = labeled(label, widget)
            self.rows[name] = box
            form.addWidget(box)
            return widget

        self.button = row("button", tr("Bouton"), QComboBox())
        self.button.addItems([BUTTON_LABELS[b] for b in BUTTONS])  # type: ignore[attr-defined]
        self.clicks = row("clicks", tr("Type de clic"), QComboBox())
        self.clicks.addItems([tr("Clic simple"), tr("Double-clic")])  # type: ignore[attr-defined]
        self.hold = row("hold", tr("Durée de maintien"), DurationEdit(0))
        self.position = row("position", tr("Position"), PositionEditor(service))
        self.to_position = row("to", tr("Position de dépôt"), PositionEditor(service, allow_current=False))
        self.relative = row(
            "relative", "", QCheckBox(tr("Déplacement relatif : décaler le curseur actuel de (X, Y) pixels"))
        )
        self.dx = row("offset", tr("Décalage horizontal (pixels)"), coord_spin())
        self.dy = coord_spin()
        self.scroll_x = row("scroll", tr("Défilement horizontal (crans, + vers la droite)"), coord_spin())
        self.scroll_y = coord_spin()
        self.rows["offset"].layout().addWidget(QLabel(tr("Décalage vertical (pixels)")))  # type: ignore[union-attr]
        self.rows["offset"].layout().addWidget(self.dy)  # type: ignore[union-attr]
        self.rows["scroll"].layout().addWidget(QLabel(tr("Défilement vertical (crans, + vers le haut)")))  # type: ignore[union-attr]
        self.rows["scroll"].layout().addWidget(self.scroll_y)  # type: ignore[union-attr]
        self.key = row("key", tr("Touche (a, enter, space, f5, num5, ctrl…)"), QLineEdit())
        self.count = row("count", tr("Nombre de répétitions"), QSpinBox())
        self.count.setRange(1, 1_000_000)  # type: ignore[attr-defined]
        self.combo = row("combo", tr("Touches pressées ensemble (ex. ctrl+shift+t)"), QLineEdit())
        self.sequence = row("sequence", tr("Touches à la suite (ex. h e l l o, enter)"), QLineEdit())
        self.text = row(
            "text", tr("Texte à saisir (indépendant de la disposition du clavier, AZERTY compris)"), QPlainTextEdit()
        )
        self.text.setMaximumHeight(90)  # type: ignore[attr-defined]
        self.gap = row("gap", tr("Délai entre répétitions, touches ou caractères"), DurationEdit(0))
        self.duration = row("duration", tr("Durée"), DurationEdit(500))
        self.before = DurationEdit(0)
        self.after = DurationEdit(0)
        form.addWidget(labeled(tr("Délai avant l'action"), self.before))
        form.addWidget(labeled(tr("Délai après l'action"), self.after))
        self.problems = QLabel()
        self.problems.setObjectName("error")
        self.problems.setWordWrap(True)
        layout.addWidget(self.problems)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for editor in (self.position, self.to_position):
            editor.origin_provider = target.window_origin  # type: ignore[attr-defined]
        self.kind.currentIndexChanged.connect(self._sync)
        self.relative.toggled.connect(self._sync)  # type: ignore[attr-defined]
        if action is not None:
            self.set(action)
        self._sync()

    def _sync(self) -> None:
        kind = self.kind.currentData()
        used = USES[kind]
        for name, box in self.rows.items():
            box.setVisible(name in used)
        if kind == "mouse_move":
            relative = self.relative.isChecked()  # type: ignore[attr-defined]
            self.rows["offset"].setVisible(relative)
            self.rows["position"].setVisible(not relative)

    def get(self) -> Action:
        kind = self.kind.currentData()
        position = self.position.get()  # type: ignore[attr-defined]
        return Action(
            kind, BUTTONS[self.button.currentIndex()], 1 + self.clicks.currentIndex(), position,  # type: ignore[attr-defined]
            self.to_position.get() if kind == "mouse_drag" else None,  # type: ignore[attr-defined]
            self.scroll_x.value() if kind == "scroll" else self.dx.value(),  # type: ignore[attr-defined]
            self.scroll_y.value() if kind == "scroll" else self.dy.value(),  # type: ignore[attr-defined]
            self.relative.isChecked() and kind == "mouse_move",  # type: ignore[attr-defined]
            self.key.text().strip(), split_keys(self.combo.text() if kind == "key_combo" else self.sequence.text()),  # type: ignore[attr-defined]
            self.text.toPlainText(), self.count.value(), self.hold.value_ms(), self.gap.value_ms(),  # type: ignore[attr-defined]
            self.duration.value_ms(), self.before.value_ms(), self.after.value_ms(),  # type: ignore[attr-defined]
        )  # fmt: skip

    def set(self, a: Action) -> None:
        self.kind.setCurrentIndex(ACTION_KINDS.index(a.kind))
        self.button.setCurrentIndex(BUTTONS.index(a.button))  # type: ignore[attr-defined]
        self.clicks.setCurrentIndex(a.clicks - 1)  # type: ignore[attr-defined]
        self.position.set(a.position)  # type: ignore[attr-defined]
        if a.to_position:
            self.to_position.set(a.to_position)  # type: ignore[attr-defined]
        self.scroll_x.setValue(a.dx if a.kind == "scroll" else 0)  # type: ignore[attr-defined]
        self.scroll_y.setValue(a.dy if a.kind == "scroll" else 0)  # type: ignore[attr-defined]
        self.dx.setValue(0 if a.kind == "scroll" else a.dx)  # type: ignore[attr-defined]
        self.dy.setValue(0 if a.kind == "scroll" else a.dy)  # type: ignore[attr-defined]
        self.relative.setChecked(a.relative)  # type: ignore[attr-defined]
        self.key.setText(a.key)  # type: ignore[attr-defined]
        (self.combo if a.kind == "key_combo" else self.sequence).setText(
            "+".join(a.keys) if a.kind == "key_combo" else " ".join(a.keys)
        )  # type: ignore[attr-defined]
        self.text.setPlainText(a.text)  # type: ignore[attr-defined]
        self.count.setValue(a.count)  # type: ignore[attr-defined]
        self.hold.set_ms(a.hold_ms)  # type: ignore[attr-defined]
        self.gap.set_ms(a.gap_ms)  # type: ignore[attr-defined]
        self.duration.set_ms(a.duration_ms)  # type: ignore[attr-defined]
        self.before.set_ms(a.delay_before_ms)
        self.after.set_ms(a.delay_after_ms)

    def _accept(self) -> None:
        problems = validate_action(self.get(), "action", self.service.limits)
        if problems:
            self.problems.setText("• " + "\n• ".join(problems))
            return
        self.accept()


class RecordDialog(BackdropDialog):
    """Explains what a recording captures, then lets the user choose; nothing is captured before OK."""

    def __init__(self, service: AppService, parent: QWidget):
        super().__init__(parent, "record.png", dim=120)  # the warning is long: the picture stays in the background
        self.setWindowTitle(tr("Enregistrer une macro"))
        layout = QVBoxLayout(self)
        warning = QLabel(
            tr("L'enregistrement capture vos clics et vos touches dans TOUTES les fenêtres tant qu'il est actif, sauf si vous limitez l'enregistrement à une seule fenêtre ci-dessous.\n\n"
               "Ne saisissez aucun mot de passe, code ni information confidentielle pendant l'enregistrement. "
               "OctoTap ignore les champs de mot de passe Windows classiques et les fenêtres dont le titre évoque une connexion, "
               "mais cette détection ne couvre pas tous les cas (navigateurs, applications personnalisées).\n\n"
               "Les raccourcis de contrôle d'OctoTap ne sont pas enregistrés. Rien n'est capturé en dehors de cette session.")
        )  # fmt: skip
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.scope = QComboBox()
        self.scope.addItems([tr("Libre : toutes les fenêtres"), tr("Une seule fenêtre")])
        self.picker = TargetPicker(service)
        self.picker.mode.setCurrentIndex(0)
        self.picker.mode.hide()
        self.picker.note.setText(tr("Seules les actions faites dans cette fenêtre seront enregistrées."))
        self.picker.setVisible(False)
        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel(tr("Enregistrer dans :")))
        scope_row.addWidget(self.scope, 1)
        layout.addLayout(scope_row)
        layout.addWidget(self.picker)
        s = service.settings
        self.checks = {
            "clicks": QCheckBox(tr("Clics")),
            "keys": QCheckBox(tr("Touches et combinaisons")),
            "moves": QCheckBox(tr("Déplacements du curseur (simplifiés)")),
            "scrolls": QCheckBox(tr("Défilements")),
            "delays": QCheckBox(tr("Délais entre les événements")),
        }
        defaults = {"clicks": True, "keys": True, "moves": s.record_moves, "scrolls": True, "delays": s.record_delays}
        for name, box in self.checks.items():
            box.setChecked(defaults[name])
            layout.addWidget(box)
        self.remember = QCheckBox(
            tr("J'ai compris : ne plus afficher cet avertissement avant un enregistrement au raccourci")
        )
        layout.addWidget(self.remember)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.start = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.start.setText(tr("Démarrer l'enregistrement"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.scope.currentIndexChanged.connect(self._sync_scope)
        self.picker.changed.connect(self._sync_scope)

    def _sync_scope(self) -> None:
        one_window = self.scope.currentIndex() == 1
        self.picker.setVisible(one_window)
        target = self.picker.get()
        self.start.setEnabled(not one_window or bool(target.title or target.process))
        self.adjustSize()

    def target(self) -> Target | None:
        """The window to record in, or None for a free recording."""
        return self.picker.get() if self.scope.currentIndex() == 1 else None

    def options(self, service: AppService) -> RecorderOptions:
        c = {name: box.isChecked() for name, box in self.checks.items()}
        return RecorderOptions(
            clicks=c["clicks"], keys=c["keys"], moves=c["moves"], scrolls=c["scrolls"], delays=c["delays"],
            move_epsilon_px=service.settings.record_move_epsilon_px,
        )  # fmt: skip


def is_active(macro: Macro) -> bool:
    """A macro is active when its hotkey is bound: a trigger other than the button, with a key."""
    return macro.trigger.kind != "manual" and bool(macro.trigger.hotkey)


class ActivationDialog(QDialog):
    """Asks for the hotkey of a macro being activated: an active macro always has one."""

    def __init__(self, service: AppService, macro: Macro, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle(tr("Activer « {n} »").format(n=macro.name))
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        intro = QLabel(tr("Une macro active se lance avec son raccourci, même quand OctoTap est en arrière-plan."))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.editor = TriggerEditor(service)
        self.editor.binding_id = f"macro:{macro.id}"
        self.editor.set(macro.trigger)
        if macro.trigger.kind == "manual":
            self.editor.kind.setCurrentIndex(1)  # "Raccourci global": the simplest mode
        self.editor.kind.model().item(0).setEnabled(False)  # activating means choosing a key
        layout.addWidget(self.editor)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText(tr("Activer"))
        self.ok.setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Annuler"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.editor.changed.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        self.ok.setEnabled(bool(self.editor.hotkey.text()) and not self.editor.problem.text())

    def trigger(self) -> Trigger:
        return self.editor.get()


class MacrosPage(QWidget):
    def __init__(self, service: AppService):
        super().__init__()
        self.service = service
        self.current_id = new_id()
        self.actions: list[Action] = []
        root = page_layout(
            self,
            tr("Macros"),
            tr("Cochez une macro pour l'activer : elle se lance avec son raccourci. Double-clic pour la modifier."),
        )
        left = QWidget()
        left.setObjectName("page")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        root.addWidget(left, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Rechercher une macro…"))
        self.sort = QComboBox()
        self.sort.addItems([tr("Tri : nom"), tr("Tri : plus récentes"), tr("Tri : nombre d'actions")])
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        left_layout.addWidget(self.search)
        left_layout.addWidget(self.sort)
        left_layout.addWidget(self.list, 1)
        self.new_button, self.edit_button = QPushButton(tr("Saisir manuellement…")), QPushButton(tr("Modifier"))
        self.copy_button, self.delete_button = QPushButton(tr("Dupliquer")), QPushButton(tr("Supprimer"))
        self.record_button = QPushButton(tr("Enregistrer une macro…"))
        self.record_button.setObjectName("primary")
        self.import_button, self.export_button = QPushButton(tr("Importer…")), QPushButton(tr("Exporter…"))
        # Recording is the easy way to get a macro, so it comes first; writing one by hand is one step below.
        for group in (
            (self.edit_button, self.copy_button, self.delete_button, self.export_button),  # need a selection
            (self.record_button,),
            (self.new_button, self.import_button),  # other ways in: always available
        ):
            left_layout.addLayout(button_row(*group))

        # The editor is a pop-up with a fixed header (name), tabs for the three kinds of settings, and a fixed
        # footer: nothing scrolls, nothing is cropped, and the primary action is always in the same place.
        self.dialog = BackdropDialog(self, "editor.png", dim=60)  # the macro editor, on the sea floor
        self.dialog.setWindowTitle(tr("Macro"))
        self.dialog.setMinimumSize(560, 520)
        self.dialog.resize(640, 700)
        body = QVBoxLayout(self.dialog)
        body.setContentsMargins(18, 16, 18, 14)
        body.setSpacing(10)

        self.name = QLineEdit()
        self.name.setObjectName("macroName")
        self.name.setPlaceholderText(tr("Nom de la macro"))
        self.description = QPlainTextEdit()
        self.description.setPlaceholderText(tr("Description (facultative)"))
        self.description.setFixedHeight(52)
        body.addWidget(self.name)
        body.addWidget(self.description)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("editorTabs")
        body.addWidget(self.tabs, 1)

        # Tab 1: the actions --------------------------------------------------------------------
        actions_page = QWidget()
        actions_layout = QVBoxLayout(actions_page)
        actions_layout.setContentsMargins(0, 10, 0, 0)
        actions_layout.setSpacing(8)
        self.action_list = QListWidget()
        self.action_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.action_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.action_hint = QLabel(
            tr("Aucune action. Utilisez « + Ajouter », ou « Enregistrer une macro… » depuis la liste.")
        )
        self.action_hint.setObjectName("muted")
        self.action_hint.setWordWrap(True)
        self.action_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        centred = QVBoxLayout(self.action_list.viewport())  # the empty list explains itself, in its middle
        centred.setContentsMargins(24, 0, 24, 0)
        centred.addWidget(self.action_hint, 0, Qt.AlignmentFlag.AlignCenter)
        # The list's own tools sit on its header line, small and flat: they act on the list, the footer acts on the macro.
        self.actions_title = QLabel()
        self.actions_title.setObjectName("heading")
        self.add_action, self.edit_action = QPushButton(tr("+ Ajouter")), QPushButton(tr("Modifier"))
        self.add_action.setObjectName("toolAccent")
        self.copy_action, self.delete_action = QPushButton(tr("Dupliquer")), QPushButton(tr("Supprimer"))
        self.up_action, self.down_action = QPushButton("▲"), QPushButton("▼")
        for button in (self.edit_action, self.copy_action, self.delete_action, self.up_action, self.down_action):
            button.setObjectName("tool")
        for button in (self.up_action, self.down_action):
            button.setFixedWidth(34)
            button.setToolTip(tr("Monter") if button is self.up_action else tr("Descendre"))
        header = QHBoxLayout()
        header.setSpacing(4)
        header.addWidget(self.actions_title)
        header.addStretch(1)
        for button in (
            self.edit_action, self.copy_action, self.delete_action, self.up_action, self.down_action, self.add_action
        ):  # fmt: skip
            header.addWidget(button)
        actions_layout.addLayout(header)
        actions_layout.addWidget(self.action_list, 1)
        self.tabs.addTab(actions_page, tr("Actions"))

        # Tab 2: pace and stop -------------------------------------------------------------------
        rhythm_page = QWidget()
        rhythm_page.setObjectName("page")
        rhythm_layout = QVBoxLayout(rhythm_page)
        rhythm_layout.setContentsMargins(0, 10, 0, 0)
        timing = QGroupBox(tr("Rythme"))
        timing_layout = QVBoxLayout(timing)
        self.interval = IntervalEditor()
        self.cycle_delay = DurationEdit(0)
        self.countdown = DurationEdit(0, 3_600_000)
        timing_layout.addWidget(labeled(tr("Délai entre deux actions"), self.interval))
        timing_layout.addWidget(labeled(tr("Délai entre deux cycles"), self.cycle_delay))
        timing_layout.addWidget(labeled(tr("Compte à rebours avant le départ"), self.countdown))
        rhythm_layout.addWidget(timing)
        self.stop = StopEditor(cycles=True)
        rhythm_layout.addWidget(boxed(tr("Arrêt automatique"), self.stop))
        rhythm_layout.addStretch(1)
        self.tabs.addTab(scrolling(rhythm_page), tr("Rythme et arrêt"))

        # Tab 3: where and when ---------------------------------------------------------------------
        where_page = QWidget()
        where_page.setObjectName("page")
        where_layout = QVBoxLayout(where_page)
        where_layout.setContentsMargins(0, 10, 0, 0)
        self.target = TargetPicker(service)
        where_layout.addWidget(boxed(tr("Fenêtre cible"), self.target))
        self.trigger = TriggerEditor(service)
        where_layout.addWidget(boxed(tr("Activation par raccourci"), self.trigger))
        where_layout.addStretch(1)
        self.tabs.addTab(scrolling(where_page), tr("Cible et activation"))

        # Footer -------------------------------------------------------------------------------------
        self.problems = QLabel()
        self.problems.setObjectName("error")
        self.problems.setWordWrap(True)
        body.addWidget(self.problems)
        footer = QFrame()
        footer.setObjectName("footer")
        bottom = QHBoxLayout(footer)
        bottom.setContentsMargins(12, 10, 12, 10)
        bottom.setSpacing(8)
        self.save_button = QPushButton(tr("Sauvegarder"))
        self.save_button.setObjectName("primary")
        self.save_button.setDefault(True)
        self.save_button.setMinimumWidth(140)
        self.close_button = QPushButton(tr("Fermer"))
        self.run_button, self.dry_button = QPushButton(tr("Exécuter")), QPushButton(tr("Simuler"))
        self.dry_button.setToolTip(tr("Simulation : aucune entrée réelle n'est envoyée"))
        test = QLabel(tr("Essayer"))
        test.setObjectName("muted")
        for widget in (test, self.run_button, self.dry_button):
            bottom.addWidget(widget)
        bottom.addStretch(1)
        bottom.addWidget(self.close_button)
        bottom.addWidget(self.save_button)
        body.addWidget(footer)

        for action_button, handler in (
            (self.add_action, self._add),
            (self.edit_action, self._edit),
            (self.copy_action, self._copy_action),
            (self.delete_action, self._delete_action),
            (self.up_action, lambda: self._move(-1)),
            (self.down_action, lambda: self._move(1)),
        ):
            action_button.clicked.connect(handler)
        self.action_list.itemDoubleClicked.connect(lambda _i: self._edit())
        self.action_list.model().rowsMoved.connect(self._reordered)
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.sort.currentIndexChanged.connect(lambda _i: self.refresh())
        self.list.itemSelectionChanged.connect(self._selected)
        self.list.itemChanged.connect(self._on_check)
        self.new_button.clicked.connect(lambda: (self.new_macro(), self.show_editor()))
        self.edit_button.clicked.connect(self._open_selected)
        self.list.itemDoubleClicked.connect(lambda _i: self._open_selected())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.copy_button.clicked.connect(self._duplicate)
        self.delete_button.clicked.connect(self._delete)
        self.import_button.clicked.connect(self._import)
        self.export_button.clicked.connect(self._export)
        self.record_button.clicked.connect(self.start_recording)
        self.save_button.clicked.connect(self.save)
        self.close_button.clicked.connect(self.dialog.hide)
        self.name.textChanged.connect(lambda _t: (self._update_title(), self._validate()))
        self.action_list.itemSelectionChanged.connect(self._update_action_buttons)
        self.run_button.clicked.connect(lambda: self._run(False))
        self.dry_button.clicked.connect(lambda: self._run(True))
        self.target.changed.connect(self._validate)
        self.interval.changed.connect(self._validate)
        self.trigger.changed.connect(self._validate)
        self.stop.changed.connect(self._validate)
        self.new_macro()
        self.refresh()

    # -- model <-> form
    def form_to_macro(self) -> Macro:
        trigger = self.trigger.get()
        stop = self.stop.get()
        stop.until_release = stop.until_release and trigger.kind == "hold"
        return Macro(
            id=self.current_id, name=self.name.text().strip(), description=self.description.toPlainText(), kind="macro",
            actions=copy.deepcopy(self.actions), interval=self.interval.get(), cycle_delay_ms=self.cycle_delay.value_ms(),
            countdown_ms=self.countdown.value_ms(), stop=stop, target=self.target.get(), trigger=trigger,
        )  # fmt: skip

    def macro_to_form(self, m: Macro) -> None:
        self.current_id = m.id
        self.trigger.binding_id = f"macro:{m.id}"
        self.name.setText(m.name)
        self.description.setPlainText(m.description)
        self.actions = copy.deepcopy(m.actions)
        self._fill_actions()
        self.interval.set(m.interval)
        self.cycle_delay.set_ms(m.cycle_delay_ms)
        self.countdown.set_ms(m.countdown_ms)
        self.stop.set(m.stop)
        self.target.set(m.target)
        self.trigger.set(m.trigger)
        self._validate()

    def _validate(self) -> list[str]:
        self.stop.allow_release(self.trigger.get().kind == "hold")
        problems = (
            validate_macro(self.form_to_macro(), self.service.limits)
            if self.name.text().strip() or self.actions
            else []
        )
        # An empty macro is explained by the list itself: no red message for it, just the greyed buttons.
        shown = [p for p in problems if not (not self.actions and "at least one action" in p)]
        self.problems.setText("• " + "\n• ".join(shown) if shown else "")
        self.problems.setVisible(bool(shown))
        ready = not problems and bool(self.actions) and bool(self.name.text().strip())
        for button in (self.save_button, self.run_button, self.dry_button):
            button.setEnabled(ready)
        return problems

    def _fill_actions(self, select: int | None = None) -> None:
        self.actions_title.setText(tr("Actions ({n})").format(n=len(self.actions)))
        self.action_list.clear()
        for index, action in enumerate(self.actions, 1):
            item = QListWidgetItem(f"{index}. {describe_action(action)}")
            item.setData(Qt.ItemDataRole.UserRole, action)
            self.action_list.addItem(item)
        if select is not None and 0 <= select < len(self.actions):
            self.action_list.setCurrentRow(select)
        self.action_hint.setVisible(not self.actions)
        self._update_action_buttons()

    def _update_title(self) -> None:
        self.dialog.setWindowTitle(tr("Macro · {n}").format(n=self.name.text().strip() or tr("sans nom")))

    def _update_action_buttons(self) -> None:
        """Grey out what has no action to work on (no error message to answer a useless click)."""
        row, count = self.action_list.currentRow(), len(self.actions)
        selected = bool(self.action_list.selectedItems()) and row >= 0
        for button in (self.edit_action, self.copy_action, self.delete_action):
            button.setEnabled(selected)
        self.up_action.setEnabled(selected and row > 0)
        self.down_action.setEnabled(selected and row < count - 1)

    def _reordered(self, *_args) -> None:
        self.actions = [
            self.action_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.action_list.count())
        ]
        self._fill_actions()
        self._validate()

    # -- actions
    def _add(self) -> None:
        dialog = ActionDialog(self.service, None, self, self.target)
        if dialog.exec():
            self.actions.append(dialog.get())
            self._fill_actions(len(self.actions) - 1)
            self._validate()

    def _edit(self) -> None:
        row = self.action_list.currentRow()
        if row < 0:
            return
        dialog = ActionDialog(self.service, self.actions[row], self, self.target)
        if dialog.exec():
            self.actions[row] = dialog.get()
            self._fill_actions(row)
            self._validate()

    def _copy_action(self) -> None:
        row = self.action_list.currentRow()
        if row >= 0:
            self.actions.insert(row + 1, copy.deepcopy(self.actions[row]))
            self._fill_actions(row + 1)
            self._validate()

    def _delete_action(self) -> None:
        row = self.action_list.currentRow()
        if row >= 0:
            del self.actions[row]
            self._fill_actions(min(row, len(self.actions) - 1))
            self._validate()

    def _move(self, step: int) -> None:
        row = self.action_list.currentRow()
        target = row + step
        if row >= 0 and 0 <= target < len(self.actions):
            self.actions[row], self.actions[target] = self.actions[target], self.actions[row]
            self._fill_actions(target)
            self._validate()

    # -- macro list
    def refresh(self) -> None:
        needle = self.search.text().strip().lower()
        macros = [m for m in self.service.macros if needle in m.name.lower() or needle in m.description.lower()]
        order = self.sort.currentIndex()
        macros.sort(
            key=(lambda m: m.name.lower())
            if order == 0
            else (lambda m: m.updated)
            if order == 1
            else (lambda m: len(m.actions)),
            reverse=order == 1,
        )
        self.list.blockSignals(True)
        self.list.clear()
        if not macros:
            hint = QListWidgetItem(tr("Aucune macro. Utilisez « Enregistrer une macro… » pour commencer."))
            hint.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(hint)
        for m in macros:
            active = is_active(m)
            item = QListWidgetItem(f"{m.name}  ({len(m.actions)})" + (f"   ·   {m.trigger.hotkey}" if active else ""))
            item.setData(Qt.ItemDataRole.UserRole, m.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if active else Qt.CheckState.Unchecked)
            item.setToolTip(tr("Active : se lance avec {k}").format(k=m.trigger.hotkey) if active else tr("Inactive"))
            self.list.addItem(item)
            if m.id == self.current_id:
                item.setSelected(True)
        self.list.blockSignals(False)
        self._update_buttons()

    def _on_check(self, item: QListWidgetItem) -> None:
        # Deferred: the change may rebuild the list, which must not happen inside the item's own signal.
        QTimer.singleShot(0, partial(self.set_active, item.data(Qt.ItemDataRole.UserRole),
                                     item.checkState() == Qt.CheckState.Checked))  # fmt: skip

    def set_active(self, macro_id: str | None, active: bool) -> bool:
        """Activate (asking for the hotkey) or deactivate a macro; returns False when the user declined."""
        macro = copy.deepcopy(self.service.get_macro(macro_id)) if macro_id else None  # edited, then saved
        if macro is None or is_active(macro) == active:
            self.refresh()
            return macro is not None
        if active:
            dialog = ActivationDialog(self.service, macro, self)
            if not dialog.exec():
                self.refresh()  # back to unchecked
                return False
            macro.trigger = dialog.trigger()
        else:
            macro.trigger.kind = "manual"  # the key stays in the macro: activating it again proposes it
            macro.stop.until_release = False
        try:
            self.service.save_macro(macro)
        except ValidationError as error:
            show_error(self, tr("Macro invalide :") + "\n• " + "\n• ".join(error.problems))
            self.refresh()
            return False
        if macro.id == self.current_id:
            self.macro_to_form(macro)
        self.refresh()
        return True

    def _selected_ids(self) -> list[str]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.list.selectedItems()]

    def _update_buttons(self) -> None:
        """Grey out what has nothing to act on, rather than answering a click with an error message."""
        count = len(self._selected_ids())
        self.edit_button.setEnabled(count == 1)
        self.copy_button.setEnabled(count == 1)
        self.delete_button.setEnabled(count >= 1)
        self.export_button.setEnabled(count >= 1)

    def macro_menu(self) -> QMenu:
        """The actions of the buttons under the list, for the selected macro(s): same labels, same availability."""
        menu = QMenu(self)
        for button, slot in (
            (self.edit_button, self._open_selected), (self.copy_button, self._duplicate),
            (self.delete_button, self._delete), (self.export_button, self._export),
        ):  # fmt: skip
            action = menu.addAction(button.text())
            action.setEnabled(button.isEnabled())
            action.triggered.connect(slot)
        return menu

    def _context_menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return  # nothing under the pointer: there is nothing to act on
        if not item.isSelected():  # right-clicking outside the selection acts on that macro alone
            self.list.clearSelection()
            item.setSelected(True)
        menu = self.macro_menu()
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self.list.viewport().mapToGlobal(pos))

    def _selected(self) -> None:
        self._update_buttons()
        items = self.list.selectedItems()
        if len(items) == 1:
            macro = self.service.get_macro(items[0].data(Qt.ItemDataRole.UserRole))
            if macro is not None:
                self.macro_to_form(macro)

    def new_macro(self, macro: Macro | None = None) -> None:
        self.list.clearSelection()
        fresh = macro or Macro(name=tr("Nouvelle macro"), stop=StopConditions(max_cycles=1))
        if macro is not None:
            fresh.id = new_id()
        self.macro_to_form(fresh)
        if macro is None:
            self.current_id = new_id()
            self.trigger.binding_id = f"macro:{self.current_id}"

    def show_editor(self) -> None:
        """Open the editor pop-up, tall enough for its longest tab when the screen allows (it scrolls otherwise)."""
        tall = max(self.tabs.widget(i).widget().sizeHint().height() for i in (1, 2))
        width, height = 640, tall + 275  # 275 = name, description, tab bar, messages and footer
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None:
            width, height = min(width, int(screen.width() * 0.9)), min(height, int(screen.height() * 0.92))
        self.dialog.resize(width, max(height, 560))
        self._update_title()
        self.dialog.show()
        self.dialog.raise_()

    def _open_selected(self) -> None:
        if len(self.list.selectedItems()) == 1:
            self.show_editor()

    def load_recorded(self, macro: Macro) -> None:
        macro.name = tr("Enregistrement du {d}").format(d=datetime.now().strftime("%d/%m %H:%M"))
        self.new_macro(macro)
        self.show_editor()

    def save(self) -> None:
        macro = self.form_to_macro()
        try:
            self.service.save_macro(macro)
        except ValidationError as error:
            show_error(self, tr("Macro invalide :") + "\n• " + "\n• ".join(error.problems))
            return
        self.refresh()
        self.dialog.hide()

    def _duplicate(self) -> None:
        ids = self._selected_ids()
        if len(ids) == 1 and self.service.get_macro(ids[0]) is not None:
            self.macro_to_form(self.service.duplicate_macro(ids[0]))
            self.refresh()

    def _delete(self) -> None:
        ids = self._selected_ids()
        if ids and confirm(self, tr("Supprimer {n} macro(s) ?").format(n=len(ids))):
            for macro_id in ids:
                self.service.delete_macro(macro_id)
            self.new_macro()
            self.refresh()

    ACTIVE_TARGET_COUNTDOWN_MS = 3000.0  # time to click in the window to control

    def _run(self, dry: bool) -> None:
        macro = self.form_to_macro()
        hidden = False
        if not dry and macro.target.mode == "active":
            # Pressing "Exécuter" made OctoTap the active window: leave room to click in the one to control.
            macro.countdown_ms = max(macro.countdown_ms, self.ACTIVE_TARGET_COUNTDOWN_MS)
            self.dialog.hide()
            hidden = True
        elif not dry and macro.target.mode == "window":
            bring_target_forward(self.service, macro.target)
        if start_with_messages(self, self.service, macro, dry_run=dry):
            if hidden:
                self.service.notice("click_target", macro.name)
        elif hidden:
            self.dialog.show()

    # -- files
    def _export(self) -> None:
        ids = [i for i in self._selected_ids() if self.service.get_macro(i) is not None]
        if not ids:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Exporter"), "macros-octotap.json", "JSON (*.json)")
        if path:
            Path(path).write_text(self.service.export_macros(ids), encoding="utf-8")

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Importer"), "", "JSON (*.json)")
        if not path:
            return
        try:
            if (
                Path(path).stat().st_size > MAX_IMPORT_BYTES
            ):  # checked before reading: a huge file must not fill the memory
                raise ValidationError("the file is too large to be a macro export")
            text = Path(path).read_text(encoding="utf-8")
            report = self.service.import_macros(text)
        except (OSError, UnicodeDecodeError, ValidationError) as error:
            show_error(self, tr("Fichier refusé : {e}").format(e=error))
            return
        message = tr(
            "{n} macro(s) importée(s). Relisez-les avant de les lancer : elles envoient des touches et des clics."
        ).format(n=len(report.imported))
        if report.rejected:
            message += "\n\n" + tr("Refusées :") + "\n• " + "\n• ".join(report.rejected)
        QMessageBox.information(self, "OctoTap", message)
        self.refresh()

    # -- recording
    def start_recording(self) -> None:
        dialog = RecordDialog(self.service, self)
        if not dialog.exec():
            return
        if dialog.remember.isChecked():
            self.service.settings.recording_warning_ack = True
            self.service.save_settings(self.service.settings)
        try:
            self.service.start_recording(dialog.options(self.service), dialog.target())
        except EngineBusy:
            QMessageBox.information(self, "OctoTap", tr("Arrêtez l'automatisation en cours avant d'enregistrer."))
