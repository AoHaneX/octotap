"""Planning, History, Test lab and Settings pages."""

from __future__ import annotations

import os
import statistics
import sys
import time
from collections import deque
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QDate, QDateTime, QPoint, Qt, QTime, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)  # fmt: skip

from .. import __version__
from ..engine import RunResult
from ..keys import RESERVED, ComboError, parse_combo
from ..models import Action, Interval, Macro, Position, StopConditions, Target, ValidationError, new_id
from ..scheduler import Schedule, next_occurrences, validate_schedule
from ..service import AppService
from ..store import Hotkeys
from .errors import show_error
from .pages_run import RESULT_LABELS, page_layout, scrolling, start_with_messages
from .theme import GREEN, RED, tr
from .widgets import (
    BackdropDialog,
    DurationEdit,
    HotkeyEdit,
    NumberSpin,
    button_row,
    confirm,
    labeled,
    make_table,
    stop_reason_text,
)

WEEKDAYS = (tr("Lun"), tr("Mar"), tr("Mer"), tr("Jeu"), tr("Ven"), tr("Sam"), tr("Dim"))
KIND_LABELS = {
    "once": tr("Une fois"), "daily": tr("Tous les jours"), "weekdays": tr("Certains jours de la semaine"),
    "weekly": tr("Chaque semaine"), "monthly": tr("Chaque mois"), "interval": tr("Intervalle personnalisé"),
}  # fmt: skip
KINDS = tuple(KIND_LABELS)


def describe_schedule(s: Schedule) -> str:
    if s.kind == "once":
        return tr("Le {d} à {t}").format(d=s.date, t=s.time)
    if s.kind == "daily":
        return tr("Chaque jour à {t}").format(t=s.time)
    if s.kind in ("weekdays", "weekly"):
        return tr("{days} à {t}").format(days=", ".join(WEEKDAYS[d] for d in sorted(set(s.weekdays))), t=s.time)
    if s.kind == "monthly":
        return tr("Le {n} de chaque mois à {t}").format(n=s.day_of_month, t=s.time)
    return tr("Toutes les {n} min depuis {a}").format(n=s.interval_minutes, a=s.anchor.replace("T", " "))


class ScheduleDialog(BackdropDialog):
    def __init__(self, service: AppService, schedule: Schedule | None, parent: QWidget):
        super().__init__(parent, "schedule.webp", dim=90)  # the form covers most of it: keep the picture quiet
        self.setWindowTitle(tr("Programmation"))
        self.service = service
        self.id = schedule.id if schedule else new_id()
        grid = QGridLayout(self)
        self.name = QLineEdit()
        self.macro = QComboBox()
        for m in service.profiles + service.macros:
            self.macro.addItem(m.name + (tr("  (AutoTap)") if m.kind == "autotap" else ""), m.id)
        self.kind = QComboBox()
        self.kind.addItems(list(KIND_LABELS.values()))
        self.time = QTimeEdit(QTime(9, 0))
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.days = [QCheckBox(name) for name in WEEKDAYS]
        days_row = QHBoxLayout()
        for box in self.days:
            days_row.addWidget(box)
        self.days_box = QWidget()
        self.days_box.setLayout(days_row)
        self.day_of_month = QSpinBox()
        self.day_of_month.setRange(1, 31)
        self.interval = DurationEdit(3_600_000)
        self.anchor = QDateTimeEdit(QDateTime.currentDateTime())
        self.anchor.setCalendarPopup(True)
        self.armed = QCheckBox(tr("Activée : peut déclencher des entrées réelles"))
        self.preview = QLabel()
        self.preview.setObjectName("muted")
        self.problems = QLabel()
        self.problems.setObjectName("error")
        self.problems.setWordWrap(True)
        self.fields = {
            "date": (labeled(tr("Date"), self.date), {"once"}), "days": (labeled(tr("Jours"), self.days_box), {"weekdays", "weekly"}),
            "dom": (labeled(tr("Jour du mois (le dernier jour si le mois est plus court)"), self.day_of_month), {"monthly"}),
            "interval": (labeled(tr("Intervalle"), self.interval), {"interval"}),
            "anchor": (labeled(tr("Première occurrence"), self.anchor), {"interval"}),
            "time": (labeled(tr("Heure"), self.time), {"once", "daily", "weekdays", "weekly", "monthly"}),
        }  # fmt: skip
        grid.addWidget(labeled(tr("Nom"), self.name), 0, 0)
        grid.addWidget(labeled(tr("Automatisation"), self.macro), 1, 0)
        grid.addWidget(labeled(tr("Récurrence"), self.kind), 2, 0)
        for row, (widget, _kinds) in enumerate(self.fields.values(), 3):
            grid.addWidget(widget, row, 0)
        grid.addWidget(self.armed, 9, 0)
        grid.addWidget(self.preview, 10, 0)
        self.target_note = QLabel(
            tr(
                "Cette automatisation agit dans la fenêtre qui sera au premier plan à l'heure prévue, quelle qu'elle soit."
            )
        )
        self.target_note.setObjectName("muted")
        self.target_note.setWordWrap(True)
        grid.addWidget(self.target_note, 11, 0)
        note = QLabel(
            tr(
                "Une occurrence manquée (cible inactive, ordinateur en veille, automatisation déjà active) est ignorée et notée dans l'historique : elle n'est jamais rattrapée."
            )
        )
        note.setObjectName("muted")
        note.setWordWrap(True)
        grid.addWidget(note, 12, 0)
        grid.addWidget(self.problems, 13, 0)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        grid.addWidget(buttons, 14, 0)
        self.kind.currentIndexChanged.connect(self._sync)
        self.macro.currentIndexChanged.connect(self._sync)
        for signal in (
            self.time.timeChanged,
            self.date.dateChanged,
            self.day_of_month.valueChanged,
            self.anchor.dateTimeChanged,
            self.interval.changed,
        ):
            signal.connect(lambda *_a: self._sync())
        for box in self.days:
            box.toggled.connect(lambda _c: self._sync())
        if schedule:
            self.set(schedule)
        self._sync()

    def _sync(self) -> None:
        kind = KINDS[self.kind.currentIndex()]
        for widget, kinds in self.fields.values():
            widget.setVisible(kind in kinds)
        macro = self.service.get_macro(self.macro.currentData() or "")
        self.target_note.setVisible(macro is not None and macro.target.mode == "active")
        s = self.get()
        if validate_schedule(replace(s, name="x", macro_id="x")):
            self.preview.setText("")
            return
        upcoming = next_occurrences(s, datetime.now(), 5)
        self.preview.setText(
            tr("Prochaines occurrences :") + "  " + "  ·  ".join(d.strftime("%d/%m %H:%M") for d in upcoming)
            if upcoming
            else tr("Aucune occurrence à venir.")
        )

    def get(self) -> Schedule:
        return Schedule(
            self.id, self.name.text().strip(), self.macro.currentData() or "", KINDS[self.kind.currentIndex()],
            self.time.time().toString("HH:mm"), self.date.date().toString("yyyy-MM-dd"),
            [i for i, box in enumerate(self.days) if box.isChecked()], self.day_of_month.value(),
            max(1, round(self.interval.value_ms() / 60_000)), self.anchor.dateTime().toString("yyyy-MM-ddTHH:mm"), self.armed.isChecked(),
        )  # fmt: skip

    def set(self, s: Schedule) -> None:
        self.name.setText(s.name)
        self.macro.setCurrentIndex(max(0, self.macro.findData(s.macro_id)))
        self.kind.setCurrentIndex(KINDS.index(s.kind))
        self.time.setTime(QTime.fromString(s.time, "HH:mm"))
        if s.date:
            self.date.setDate(QDate.fromString(s.date, "yyyy-MM-dd"))
        for index, box in enumerate(self.days):
            box.setChecked(index in s.weekdays)
        self.day_of_month.setValue(s.day_of_month)
        self.interval.set_ms(s.interval_minutes * 60_000)
        if s.anchor:
            self.anchor.setDateTime(QDateTime.fromString(s.anchor, "yyyy-MM-ddTHH:mm"))
        self.armed.setChecked(s.armed)

    def _accept(self) -> None:
        problems = validate_schedule(self.get())
        if problems:
            self.problems.setText("• " + "\n• ".join(problems))
            return
        self.accept()


class PlanningPage(QWidget):
    def __init__(self, service: AppService):
        super().__init__()
        self.service = service
        root = page_layout(
            self,
            tr("Planification"),
            tr(
                "Les programmations ne déclenchent rien tant qu'elles ne sont pas activées. Elles fonctionnent tant qu'OctoTap est ouvert (fenêtre ou zone de notification)."
            ),
        )
        self.table = make_table([tr("État"), tr("Programmation"), tr("Prochaine occurrence")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 104)
        self.empty = QLabel(
            tr("Aucune programmation. Cliquez sur « Nouvelle » pour lancer une macro ou un profil à heure fixe.")
        )
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        root.addWidget(self.empty)
        root.addWidget(self.table, 1)
        root.addStretch(0)  # takes the room while the table is hidden
        self.new_button, self.edit_button = QPushButton(tr("Nouvelle")), QPushButton(tr("Modifier"))
        self.toggle_button, self.delete_button = QPushButton(tr("Activer / désactiver")), QPushButton(tr("Supprimer"))
        root.addLayout(button_row(self.new_button, self.edit_button))
        root.addLayout(button_row(self.toggle_button, self.delete_button))
        self.new_button.clicked.connect(lambda: self._edit(None))
        self.edit_button.clicked.connect(lambda: self._edit(self._current()))
        self.table.doubleClicked.connect(lambda _i: self._edit(self._current()))
        self.table.setShowGrid(False)  # one line per schedule, not a grid of cells
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.toggle_button.clicked.connect(self._toggle)
        self.delete_button.clicked.connect(self._delete)
        self.refresh()

    def _current(self) -> Schedule | None:
        row = self.table.currentRow()
        schedules = self.service.schedules
        return schedules[row] if 0 <= row < len(schedules) else None

    def refresh(self) -> None:
        schedules = self.service.schedules
        self.table.setRowCount(len(schedules))
        now = datetime.now()
        for row, s in enumerate(schedules):
            macro = self.service.get_macro(s.macro_id)
            upcoming = next_occurrences(s, now, 3) if s.armed else []
            detail = f"{macro.name if macro else tr('(macro supprimée)')} · {describe_schedule(s)}"
            cells = [
                tr("✔ Activée") if s.armed else tr("Désactivée"), s.name,
                upcoming[0].strftime("%d/%m %H:%M") if upcoming else "—",
            ]  # fmt: skip
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(detail)
                if column == 0:
                    item.setForeground(QColor(GREEN if s.armed else RED))  # on or off at a glance
                self.table.setItem(row, column, item)
        self.empty.setVisible(not schedules)
        self.table.setVisible(bool(schedules))

    def schedule_menu(self, schedule: Schedule | None) -> QMenu:
        """The buttons' actions on a schedule; only « Nouvelle » on the empty area."""
        menu = QMenu(self)
        if schedule is not None:
            menu.addAction(tr("Modifier")).triggered.connect(lambda: self._edit(self._current()))
            menu.addAction(tr("Désactiver") if schedule.armed else tr("Activer")).triggered.connect(self._toggle)
            menu.addAction(tr("Supprimer")).triggered.connect(self._delete)
            menu.addSeparator()
        menu.addAction(tr("Nouvelle")).triggered.connect(lambda: self._edit(None))
        return menu

    def _context_menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        if row >= 0:
            self.table.selectRow(row)  # the menu acts on the row under the pointer
        menu = self.schedule_menu(self._current() if row >= 0 else None)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self.table.viewport().mapToGlobal(pos))

    def _edit(self, schedule: Schedule | None) -> None:
        if not (self.service.profiles or self.service.macros):
            QMessageBox.information(self, "OctoTap", tr("Créez d'abord un profil AutoTap ou une macro à programmer."))
            return
        dialog = ScheduleDialog(self.service, schedule, self)
        if dialog.exec():
            try:
                self.service.save_schedule(dialog.get())
            except ValidationError as error:
                show_error(self, "• " + "\n• ".join(error.problems))
            self.refresh()

    def _toggle(self) -> None:
        s = self._current()
        if s is not None:
            try:
                self.service.set_schedule_armed(s.id, not s.armed)
            except ValidationError as error:
                s.armed = False
                show_error(self, "• " + "\n• ".join(error.problems))
            self.refresh()

    def _delete(self) -> None:
        s = self._current()
        if s and confirm(self, tr("Supprimer cette programmation ?")):
            self.service.delete_schedule(s.id)
            self.refresh()


class HistoryPage(QWidget):
    def __init__(self, service: AppService):
        super().__init__()
        self.service = service
        root = page_layout(
            self,
            tr("Historique"),
            tr("Résultats et compteurs des exécutions. Les touches saisies et les textes ne sont jamais conservés."),
        )
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Rechercher…"))
        self.clear_button = QPushButton(tr("Effacer l'historique"))
        bar.addWidget(self.search, 1)
        bar.addWidget(self.clear_button)
        root.addLayout(bar)
        self.table = make_table([tr("Début"), tr("Automatisation"), tr("Résultat"), tr("Clics")])
        self._size_columns(fill=False)
        self.empty = QLabel(tr("Aucune exécution enregistrée pour le moment."))
        self.empty.setObjectName("muted")
        root.addWidget(self.empty)
        root.addWidget(self.table, 1)
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.clear_button.clicked.connect(self._clear)
        self.refresh()

    def _size_columns(self, *, fill: bool) -> None:
        """Content-sized columns re-measure on every setItem (seconds for 500 rows): fixed while filling."""
        header = self.table.horizontalHeader()
        fixed = QHeaderView.ResizeMode.Fixed
        for column in range(4):
            mode = QHeaderView.ResizeMode.Stretch if column == 1 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, fixed if fill else mode)

    def refresh(self) -> None:
        entries = self.service.history.list(500, self.search.text().strip())
        self._size_columns(fill=True)
        self.table.setRowCount(len(entries))
        origins = {
            "manual": tr("Manuel"),
            "hotkey": tr("Raccourci"),
            "schedule": tr("Planification"),
            "trigger": tr("Déclencheur"),
        }
        for row, e in enumerate(entries):
            try:
                from ..engine import StopReason

                reason = stop_reason_text(StopReason(e.reason))
            except ValueError:
                reason = {
                    "too_late": tr("Trop tard (veille ou arrêt)"),
                    "busy": tr("Automatisation déjà active"),
                    "target_inactive": tr("Cible inactive"),
                    "no_target": tr("Aucune fenêtre cible choisie"),
                    "macro_missing": tr("Macro supprimée"),
                    "start_failed": tr("Démarrage impossible"),
                }.get(e.reason, e.reason)
            detail = f"{origins.get(e.origin, e.origin)} · {reason} · {e.actions} actions · {e.duration_s:.1f} s" + (
                f" · {e.target}" if e.target else ""
            )
            cells = [
                e.started_at[5:16].replace("T", " "), e.name + (tr(" (simulation)") if e.dry_run else ""),
                tr(RESULT_LABELS.get(e.result, e.result)), str(e.clicks),
            ]  # fmt: skip
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(detail)
                if e.result == "error":
                    item.setForeground(QColor("#FF8FA0"))
                self.table.setItem(row, column, item)
        self._size_columns(fill=False)
        self.empty.setVisible(not entries and not self.search.text().strip())

    def _clear(self) -> None:
        if confirm(self, tr("Effacer tout l'historique ?")):
            self.service.history.clear()
            self.refresh()


# ---------------------------------------------------------------------------------------------- test lab


class ClickZone(QPushButton):
    """A big "TAP" button that counts every press, including the second press of a double-click."""

    pressedWith = Signal(object, bool)  # mouse button, part of a double-click

    _double = False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.pressedWith.emit(event.button(), self._double)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        # Qt's default handler forwards to mousePressEvent: counting here as well would count twice.
        self._double = True
        try:
            super().mouseDoubleClickEvent(event)
        finally:
            self._double = False


class KeyArea(QLabel):
    keyed = Signal(str)

    def __init__(self) -> None:
        super().__init__(tr("Cliquez ici puis tapez au clavier"))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(60)
        self.setObjectName("card")

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not event.isAutoRepeat():
            self.keyed.emit(QKeySequence(event.keyCombination()).toString() or f"0x{event.nativeVirtualKey():02X}")


class WheelScroll(QScrollArea):
    wheeled = Signal(int, int)

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta()
        self.wheeled.emit(delta.x() // 120, delta.y() // 120)
        super().wheelEvent(event)


class PositionCanvas(QWidget):
    clicked = Signal(QPoint)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(300, 160)
        self.points: deque[QPoint] = deque(maxlen=200)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.points.append(event.position().toPoint())
        self.clicked.emit(event.position().toPoint())
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(4, 24, 42))
        p.setPen(QPen(QColor(31, 84, 112), 1))
        for x in range(0, self.width(), 50):
            p.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), 50):
            p.drawLine(0, y, self.width(), y)
        p.setPen(QPen(QColor("#FFC266"), 2))
        for point in self.points:
            p.drawEllipse(point, 4, 4)


class LabPage(QWidget):
    """Test zone for automations: nothing here talks to a third-party application."""

    def __init__(self, service: AppService):
        super().__init__()
        self.service = service
        self.expected: int | None = None
        self._expected_button = "left"
        self.clicks = {"left": 0, "right": 0, "middle": 0}
        self.double_clicks = 0
        self.stamps: deque[float] = deque(maxlen=400)
        self.intervals: deque[float] = deque(maxlen=200)
        self.keys = 0
        self.wheel = [0, 0]
        root = page_layout(
            self,
            tr("Laboratoire de test"),
            tr(
                "Vérifiez vos automatisations sans application tierce : zone de clic, clavier, défilement, positions et cadence réelle."
            ),
        )
        content = QWidget()
        content.setObjectName("page")
        body = QGridLayout(content)

        click_box = QGroupBox(tr("Zone de clic"))
        click_layout = QVBoxLayout(click_box)
        self.tap = ClickZone("TAP")
        self.tap.setObjectName("tap")
        self.counter = QLabel("0")
        self.counter.setObjectName("bigNumber")
        self.counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.counter_detail = QLabel()
        self.counter_detail.setObjectName("muted")
        self.counter_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        click_layout.addWidget(self.tap, 0, Qt.AlignmentFlag.AlignCenter)
        click_layout.addWidget(self.counter)
        click_layout.addWidget(self.counter_detail)
        body.addWidget(click_box, 0, 0)

        cadence_box = QGroupBox(tr("Cadence mesurée"))
        cadence_layout = QVBoxLayout(cadence_box)
        self.cadence = QLabel()
        self.cadence.setWordWrap(True)
        cadence_layout.addWidget(self.cadence)
        body.addWidget(cadence_box, 1, 0)

        test_box = QGroupBox(tr("Test de comptage exact"))
        test_layout = QGridLayout(test_box)
        self.n_spin = QSpinBox()
        self.n_spin.setRange(1, 100_000)
        self.n_spin.setValue(50)
        self.rate_spin = NumberSpin()
        self.rate_spin.setRange(0.5, 500)
        self.rate_spin.setValue(25)
        self.rate_spin.setSuffix(tr(" clics/s"))
        self.test_button = QComboBox()
        for value, label in (("left", tr("Clic gauche")), ("right", tr("Clic droit")), ("middle", tr("Clic milieu"))):
            self.test_button.addItem(label, value)
        self.run_button = QPushButton(tr("Lancer le test"))
        self.run_button.setObjectName("primary")
        self.verdict = QLabel()
        self.verdict.setWordWrap(True)
        test_layout.addWidget(labeled(tr("Clics demandés"), self.n_spin), 0, 0)
        test_layout.addWidget(labeled(tr("Cadence"), self.rate_spin), 0, 1)
        test_layout.addWidget(labeled(tr("Bouton"), self.test_button), 1, 0, 1, 2)
        test_layout.addWidget(self.run_button, 2, 0, 1, 2)
        test_layout.addWidget(self.verdict, 3, 0, 1, 2)
        body.addWidget(test_box, 2, 0)

        key_box = QGroupBox(tr("Clavier"))
        key_layout = QVBoxLayout(key_box)
        self.key_area = KeyArea()
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText(tr("Zone de saisie de texte"))
        self.key_log = QLabel()
        self.key_log.setWordWrap(True)
        self.key_log.setObjectName("muted")
        key_layout.addWidget(self.key_area)
        key_layout.addWidget(self.key_edit)
        key_layout.addWidget(self.key_log)
        body.addWidget(key_box, 3, 0)

        scroll_box = QGroupBox(tr("Défilement"))
        scroll_layout = QVBoxLayout(scroll_box)
        self.scroll = WheelScroll()
        inner = QLabel("\n".join(f"{i:03d} ─────────────── défilement ─────────────── {i:03d}" for i in range(120)))
        inner.setMinimumWidth(700)
        self.scroll.setWidget(inner)
        self.scroll.setMinimumHeight(110)
        self.scroll_label = QLabel()
        self.scroll_label.setObjectName("muted")
        scroll_layout.addWidget(self.scroll)
        scroll_layout.addWidget(self.scroll_label)
        body.addWidget(scroll_box, 4, 0)

        position_box = QGroupBox(tr("Positions"))
        position_layout = QVBoxLayout(position_box)
        self.canvas = PositionCanvas()
        self.position_label = QLabel(
            tr("Cliquez dans la zone : coordonnées dans la zone et sur l'écran (pixels physiques).")
        )
        self.position_label.setObjectName("muted")
        self.position_label.setWordWrap(True)
        position_layout.addWidget(self.canvas)
        position_layout.addWidget(self.position_label)
        body.addWidget(position_box, 5, 0)

        self.reset_button = QPushButton(tr("Réinitialiser le laboratoire"))
        body.addWidget(self.reset_button, 6, 0)
        root.addWidget(scrolling(content), 1)

        self.tap.pressedWith.connect(self._tapped)
        self.key_area.keyed.connect(self._keyed)
        self.key_edit.textEdited.connect(lambda _t: self._show_keys())
        self.scroll.wheeled.connect(self._wheeled)
        self.canvas.clicked.connect(self._positioned)
        self.reset_button.clicked.connect(self.reset)
        self.run_button.clicked.connect(self.run_exact_test)
        self.reset()

    # -- measurements
    def _tapped(self, button, double: bool) -> None:
        name = {
            Qt.MouseButton.LeftButton: "left",
            Qt.MouseButton.RightButton: "right",
            Qt.MouseButton.MiddleButton: "middle",
        }.get(button)
        if name is None:
            return
        self.clicks[name] += 1
        self.double_clicks += int(double and name == "left")
        now = time.perf_counter()
        if self.stamps:
            self.intervals.append(now - self.stamps[-1])
        self.stamps.append(now)
        self._show_counters()

    def _show_counters(self) -> None:
        total = sum(self.clicks.values())
        self.counter.setText(str(total))
        self.counter_detail.setText(
            tr("gauche {l} · droit {r} · milieu {m} · doubles-clics {d}").format(
                l=self.clicks["left"], r=self.clicks["right"], m=self.clicks["middle"], d=self.double_clicks
            )
        )
        self.show_cadence()

    def show_cadence(self) -> None:
        now = time.perf_counter()
        per_second = sum(1 for t in self.stamps if now - t <= 1.0)
        if len(self.intervals) >= 2:
            mean = statistics.fmean(self.intervals)
            text = tr("Clics sur la dernière seconde : {c}\nCadence réelle moyenne : {r:.2f} clics/s\nIntervalle moyen {m:.1f} ms (min {lo:.1f}, max {hi:.1f}, écart-type {sd:.1f})").format(
                c=per_second, r=1 / mean if mean else 0, m=mean * 1000, lo=min(self.intervals) * 1000, hi=max(self.intervals) * 1000,
                sd=statistics.pstdev(self.intervals) * 1000,
            )  # fmt: skip
        else:
            text = tr("Cliquez (ou lancez un test) pour mesurer la cadence réelle.")
        self.cadence.setText(text)

    def _keyed(self, text: str) -> None:
        self.keys += 1
        self._last_keys = (self._last_keys + [text])[-12:]
        self._show_keys()

    def _show_keys(self) -> None:
        self.key_log.setText(
            tr("{n} touches reçues · dernières : {k} · {c} caractères saisis").format(
                n=self.keys, k=" ".join(self._last_keys), c=len(self.key_edit.text())
            )
        )

    def _wheeled(self, dx: int, dy: int) -> None:
        self.wheel[0] += dx
        self.wheel[1] += dy
        self.scroll_label.setText(
            tr("Crans verticaux : {y} · horizontaux : {x}").format(y=self.wheel[1], x=self.wheel[0])
        )

    def _positioned(self, point: QPoint) -> None:
        x, y = self.service.backend.cursor_pos()
        self.position_label.setText(
            tr("Dernier clic : zone ({a}, {b}) · écran physique ({x}, {y}) · {n} clics dans la zone").format(
                a=point.x(), b=point.y(), x=x, y=y, n=len(self.canvas.points)
            )
        )

    def reset(self) -> None:
        self.clicks = {"left": 0, "right": 0, "middle": 0}
        self.double_clicks = self.keys = 0
        self.wheel = [0, 0]
        self.stamps.clear()
        self.intervals.clear()
        self._last_keys: list[str] = []
        self.canvas.points.clear()
        self.canvas.update()
        self.key_edit.clear()
        self.expected = None
        self.verdict.setText("")
        self._show_counters()
        self._show_keys()
        self._wheeled(0, 0)

    # -- exact-count test
    def run_exact_test(self) -> None:
        window = self.window()
        dpr = window.devicePixelRatioF()
        center = self.tap.mapTo(window, self.tap.rect().center())
        point = (round(center.x() * dpr), round(center.y() * dpr))  # physical pixels from the window's client origin
        count = self.n_spin.value()
        macro = Macro(
            name=tr("Test du laboratoire"), kind="autotap",
            actions=[Action("mouse_click", button=self.test_button.currentData(), position=Position("points", [point], relative=True))],
            interval=Interval(mode="rate", per_second=self.rate_spin.value()), stop=StopConditions(max_clicks=count),
            target=Target("window", title=window.windowTitle(), process=os.path.basename(sys.executable)), countdown_ms=1000,
        )  # fmt: skip
        self.reset()
        if start_with_messages(self, self.service, macro):
            self.expected = count
            self._expected_button = self.test_button.currentData()
            self.verdict.setText(tr("Test lancé : ne touchez pas à la souris, OctoTap doit rester la fenêtre active."))

    def on_finished(self, result: RunResult) -> None:
        if self.expected is None or result.dry_run:
            return
        counted, wanted = self.clicks[self._expected_button], self.expected
        self.expected = None
        if result.state.value == "COMPLETED" and counted == wanted == result.counters.clicks:
            self.verdict.setText(
                tr("✔ {n} clics demandés, {c} comptabilisés par le laboratoire : compte exact.").format(
                    n=wanted, c=counted
                )
            )
            self.verdict.setObjectName("ok")
        else:
            self.verdict.setText(
                tr("✘ {n} clics demandés, {c} comptabilisés (le moteur en annonce {e}). Raison : {r}").format(
                    n=wanted, c=counted, e=result.counters.clicks, r=stop_reason_text(result.reason)
                )
            )
            self.verdict.setObjectName("error")
        self.verdict.style().unpolish(self.verdict)
        self.verdict.style().polish(self.verdict)


# ---------------------------------------------------------------------------------------------- settings


def wrapped(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    return label


class SettingsPage(QWidget):
    done = Signal()  # "Sauvegarder et fermer" succeeded: the window goes back
    openPage = Signal(int)  # an advanced tool was requested

    HOTKEY_FIELDS = (
        ("emergency_stop", tr("Arrêt d'urgence (fonctionne même quand OctoTap n'est pas actif)")), ("stop", tr("Arrêter")),
        ("start", tr("Démarrer l'automatisation choisie")), ("pause", tr("Mettre en pause")), ("resume", tr("Reprendre")),
        ("record", tr("Démarrer / arrêter un enregistrement")),
    )  # fmt: skip

    def __init__(self, service: AppService):
        super().__init__()
        self.service = service
        root = page_layout(self, tr("Paramètres"))
        content = QWidget()
        content.setObjectName("page")
        body = QVBoxLayout(content)

        keys_box = QGroupBox(tr("Raccourcis globaux"))
        keys_layout = QGridLayout(keys_box)
        self.hotkeys: dict[str, HotkeyEdit] = {}
        for row, (name, label) in enumerate(self.HOTKEY_FIELDS):
            self.hotkeys[name] = HotkeyEdit()
            keys_layout.addWidget(wrapped(label), row, 0)
            keys_layout.addWidget(self.hotkeys[name], row, 1)
        self.hotkey_problems = QLabel()
        self.hotkey_problems.setObjectName("error")
        self.hotkey_problems.setWordWrap(True)
        keys_layout.addWidget(self.hotkey_problems, len(self.HOTKEY_FIELDS), 0, 1, 2)
        keys_layout.setColumnStretch(0, 1)
        keys_layout.setColumnStretch(1, 1)
        body.addWidget(keys_box)

        run_box = QGroupBox(tr("Exécution et limites"))
        run_layout = QGridLayout(run_box)
        self.countdown = DurationEdit(3000, 3_600_000)
        self.min_interval = NumberSpin()
        self.min_interval.setRange(0.5, 60_000)
        self.min_interval.setSuffix(" ms")
        self.max_rate = NumberSpin()
        self.max_rate.setRange(1, 10_000)
        self.max_rate.setSuffix(tr(" actions/s"))
        self.max_hours = NumberSpin()
        self.max_hours.setRange(0.1, 168)
        self.max_hours.setSuffix(" h")
        self.grace = QSpinBox()
        self.grace.setRange(5, 3600)
        self.grace.setSuffix(" s")
        for row, (label, widget) in enumerate((
            (tr("Compte à rebours par défaut des nouveaux profils"), self.countdown), (tr("Intervalle minimal entre deux actions"), self.min_interval),
            (tr("Fréquence maximale autorisée"), self.max_rate), (tr("Durée maximale d'une exécution"), self.max_hours),
            (tr("Retard toléré pour une occurrence planifiée"), self.grace),
        )):  # fmt: skip
            run_layout.addWidget(wrapped(label), row, 0)
            run_layout.addWidget(widget, row, 1)
        run_layout.setColumnStretch(0, 1)
        run_layout.setColumnStretch(1, 1)
        body.addWidget(run_box)

        misc = QGroupBox(tr("Application et enregistrement"))
        misc_layout = QVBoxLayout(misc)
        self.close_to_tray = QCheckBox(tr("Fermer = réduire dans la zone de notification"))
        self.close_to_tray.setToolTip(tr("OctoTap reste actif : la planification continue."))
        self.start_in_tray = QCheckBox(tr("Démarrer dans la zone de notification"))
        self.record_moves = QCheckBox(tr("Enregistrer les déplacements du curseur"))
        self.record_delays = QCheckBox(tr("Enregistrer les délais"))
        self.history_limit = QSpinBox()
        self.history_limit.setRange(10, 100_000)
        self.scale = NumberSpin()
        self.scale.setRange(0.5, 3)
        self.scale.setSingleStep(0.1)
        for widget in (self.close_to_tray, self.start_in_tray, self.record_moves, self.record_delays):
            misc_layout.addWidget(widget)
        misc_layout.addWidget(labeled(tr("Nombre d'exécutions conservées dans l'historique"), self.history_limit))
        misc_layout.addWidget(labeled(tr("Échelle de l'interface (au prochain démarrage)"), self.scale))
        body.addWidget(misc)

        tools = QGroupBox(tr("Outils avancés"))
        tools_layout = QVBoxLayout(tools)
        self.profiles_button = QPushButton(tr("Profils AutoTap (avancé)…"))
        self.lab_button = QPushButton(tr("Laboratoire de test…"))
        tools_layout.addWidget(self.profiles_button)
        tools_layout.addWidget(self.lab_button)
        body.addWidget(tools)

        about = QGroupBox(tr("À propos"))
        about_layout = QVBoxLayout(about)
        info = QLabel(
            tr(
                "OctoTap {v} — ReefKit, BlueShrimp.\nApplication entièrement locale : aucun compte, aucun serveur, aucune télémétrie.\nDonnées : {d}"
            ).format(v=__version__, d=service.directory)
        )
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        about_layout.addWidget(info)
        body.addWidget(about)

        self.status = QLabel()
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        row = QHBoxLayout()
        self.save_button = QPushButton(tr("Sauvegarder et fermer"))
        self.save_button.setObjectName("primary")
        self.defaults_button = QPushButton(tr("Valeurs par défaut"))
        row.addWidget(self.save_button, 1)
        row.addWidget(self.defaults_button)
        body.addLayout(row)
        body.addStretch(1)
        root.addWidget(scrolling(content), 1)
        self.save_button.clicked.connect(lambda: self.save() and self.done.emit())
        self.profiles_button.clicked.connect(lambda: self.openPage.emit(4))
        self.lab_button.clicked.connect(lambda: self.openPage.emit(5))
        self.defaults_button.clicked.connect(lambda: self.load(type(service.settings)()))
        for edit in self.hotkeys.values():
            edit.changed.connect(self._check_hotkeys)
        self.load(service.settings)

    def refresh(self) -> None:
        self.load(self.service.settings)  # drop edits that were never saved

    def load(self, s) -> None:
        for name, edit in self.hotkeys.items():
            edit.set_text(getattr(s.hotkeys, name))
        self.countdown.set_ms(s.default_countdown_ms)
        self.min_interval.setValue(s.min_interval_ms)
        self.max_rate.setValue(s.max_rate_per_second)
        self.max_hours.setValue(s.max_run_hours)
        self.grace.setValue(round(s.scheduler_grace_s))
        self.close_to_tray.setChecked(s.close_to_tray)
        self.start_in_tray.setChecked(s.start_in_tray)
        self.record_moves.setChecked(s.record_moves)
        self.record_delays.setChecked(s.record_delays)
        self.history_limit.setValue(s.history_limit)
        self.scale.setValue(s.ui_scale)
        self._check_hotkeys()

    def _check_hotkeys(self) -> list[str]:
        problems, seen = [], {}
        macro_keys = {}
        for macro in self.service.macros + self.service.profiles:
            if macro.trigger.kind != "manual" and macro.trigger.hotkey:
                try:
                    macro_keys[parse_combo(macro.trigger.hotkey).text] = macro.name
                except ComboError:
                    pass
        for name, edit in self.hotkeys.items():
            text = edit.text()
            if not text:
                continue
            try:
                combo = parse_combo(text)
            except ComboError as error:
                problems.append(f"{text} : {error}")
                continue
            if combo.text in RESERVED:
                problems.append(tr("{k} est réservé par Windows.").format(k=combo.text))
            if combo.text in seen:
                problems.append(tr("{k} est utilisé deux fois.").format(k=combo.text))
            if combo.text in macro_keys:
                problems.append(
                    tr("{k} est déjà le déclencheur de « {m} ».").format(k=combo.text, m=macro_keys[combo.text])
                )
            seen[combo.text] = name
        if not self.hotkeys["emergency_stop"].text():
            problems.append(tr("Gardez un raccourci d'arrêt d'urgence."))
        self.hotkey_problems.setText("• " + "\n• ".join(problems) if problems else "")
        return problems

    def save(self) -> bool:
        if self._check_hotkeys():
            self.status.setText(tr("Corrigez les raccourcis avant de sauvegarder."))
            return False
        s = self.service.settings
        updated = replace(
            s, hotkeys=Hotkeys(**{name: edit.text() for name, edit in self.hotkeys.items()}),
            default_countdown_ms=self.countdown.value_ms(), min_interval_ms=self.min_interval.value(),
            max_rate_per_second=self.max_rate.value(), max_run_hours=self.max_hours.value(), scheduler_grace_s=float(self.grace.value()),
            close_to_tray=self.close_to_tray.isChecked(), start_in_tray=self.start_in_tray.isChecked(),
            record_moves=self.record_moves.isChecked(), record_delays=self.record_delays.isChecked(),
            history_limit=self.history_limit.value(), ui_scale=round(self.scale.value(), 2),
        )  # fmt: skip
        try:
            self.service.save_settings(updated)
        except ValidationError as error:
            self.status.setText("• " + "\n• ".join(error.problems))
            return False
        errors = self.service.binding_errors
        self.status.setText(
            tr("Paramètres sauvegardés.")
            + ("  " + tr("Raccourcis indisponibles : ") + " ; ".join(errors.values()) if errors else "")
        )
        return True
