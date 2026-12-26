"""Main window: navigation, status strip, tray icon and the recording bar."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizeGrip,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)  # fmt: skip

from .. import winapi
from ..engine import RunResult, Snapshot, StopReason
from ..machine import PAUSED_STATES, State
from ..models import Macro
from ..service import AppService
from .errors import show_error
from .pages_macros import MacrosPage
from .pages_other import HistoryPage, LabPage, PlanningPage, SettingsPage
from .pages_run import AutoTapPage, scrolling
from .punch import PunchLabel
from .quick import QuickPanel
from .theme import ASSETS, app_icon, glyph, state_kind, state_label, tr
from .widgets import HotkeyEdit, format_duration, paint_backdrop, stop_reason_text

STOPPED_FLASH_S = 4.0  # how long the status stays red after a run ends
NOTICES = {
    "busy": tr("Une automatisation est déjà active : « {d} » n'a pas été lancée."),
    "no_selection": tr("Aucune automatisation sélectionnée : réglez l'onglet Autoclicker ou choisissez une macro."),
    "invalid_macro": tr("Automatisation invalide : {d}"),
    "history_error": tr("Historique indisponible : {d}"),
    "recording_ack_needed": tr("Ouvrez la page Macros et lancez un premier enregistrement pour lire l'avertissement."),
    "schedule_disarmed": tr("La programmation « {d} » a été désactivée."),
    "click_target": tr("Cliquez dans la fenêtre à contrôler : « {d} » démarre dans quelques secondes."),
}


class _Backdrop(QWidget):
    """The window's frame: the night colour (stylesheet), then the pixel-art sea floor."""

    def __init__(self) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.image = QPixmap(str(ASSETS / "backgrounds" / "main.png"))  # null when missing: plain colour then

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        paint_backdrop(self, self.image)


class Bridge(QObject):
    """Moves service events (raised on engine or hook threads) onto the GUI thread."""

    event = Signal(str, object)


class RecordingBar(QFrame):
    """Always visible while a recording session is open: the user must never record without knowing it."""

    def __init__(self, service: AppService):
        super().__init__(
            None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint
        )
        self.setObjectName("recording")
        self.service = service
        row = QHBoxLayout(self)
        self.label = QLabel()
        self.pause_button = QPushButton(tr("Pause"))
        self.finish_button = QPushButton(tr("Terminer"))
        self.cancel_button = QPushButton(tr("Annuler"))
        for widget in (self.label, self.pause_button, self.finish_button, self.cancel_button):
            row.addWidget(widget)
        self.pause_button.clicked.connect(self._pause)
        self.finish_button.clicked.connect(service.finish_recording)
        self.cancel_button.clicked.connect(service.cancel_recording)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)

    def _pause(self) -> None:
        if self.service.recorder.state == "paused":
            self.service.resume_recording()
        else:
            self.service.pause_recording()

    def refresh(self) -> None:
        self.service.refresh_sensitive()
        r = self.service.recorder
        paused = r.state == "paused"
        extra = tr(" — zone sensible : enregistrement suspendu") if self.service._sensitive else ""
        self.label.setText(
            (tr("Enregistrement en pause") if paused else "REC · " + tr("ENREGISTREMENT"))
            + f" · {r.event_count} "
            + tr("événements")
            + extra
        )
        self.pause_button.setText(tr("Reprendre") if paused else tr("Pause"))

    def begin(self) -> None:
        self.refresh()
        self.adjustSize()
        for combo in self.findChildren(QComboBox):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - self.width() // 2, screen.top() + 8)
        self.show()
        self.timer.start()

    def end(self) -> None:
        self.timer.stop()
        self.hide()


class TitleBar(QWidget):
    """Drag the frameless window by its title bar (the system handles the move, snapping included)."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("titlebar")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and handle is not None:
            handle.startSystemMove()


class ElidedLabel(QLabel):
    """One line that never widens or heightens the window: long text is cut with "…" and shown whole as a tooltip."""

    def __init__(self) -> None:
        super().__init__()
        self._full = ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.fontMetrics().height() + 2)  # the strip keeps its height whether or not there is text

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text
        self.setToolTip(text)
        self._elide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        super().setText(
            self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(self.width() - 4, 0))
        )


class MainWindow(QMainWindow):
    """Four tabs, the gear for the settings and the tools behind them, around one status strip."""

    TAB_COUNT = 4
    SETTINGS = 6

    def __init__(self, service: AppService):
        super().__init__()
        self.service = service
        self.setWindowTitle("OctoTap")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.quitting = False
        self.on_top = False  # kept here: a QWindow flag change does not update QWidget.windowFlags()

        self.quick = QuickPanel(service)
        self.macros = MacrosPage(service)
        self.planning = PlanningPage(service)
        self.autotap = AutoTapPage(service)
        self.history = HistoryPage(service)
        self.lab = LabPage(service)
        self.settings = SettingsPage(service)
        self.pages = [self.quick, self.macros, self.planning, self.history, self.autotap, self.lab, self.settings]
        self.stack = QStackedWidget()
        for page in self.pages:
            self.stack.addWidget(scrolling(page) if page is self.quick else page)
        self.stack.widget(0).setObjectName("quickScroll")  # the Autoclicker sits straight on the sea floor, no dark box

        for combo in self.stack.findChildren(QComboBox):  # long entries must not widen the window
            if self.quick.isAncestorOf(combo):
                continue  # the Autoclicker tab lays its combos out itself and needs the whole label
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(4 if combo.count() <= 4 else 8)  # unit lists are short

        self.tabs = QTabBar()
        self.tabs.setObjectName("mainTabs")
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        for name in (tr("Autoclicker"), tr("Macros"), tr("Planification"), tr("Historique")):
            self.tabs.addTab(name)

        self.pin = QToolButton()
        self.pin.setIcon(glyph("pin"))
        self.pin.setIconSize(QSize(20, 20))
        self.pin.setCheckable(True)
        self.pin.setToolTip(tr("Garder au premier plan"))
        self.pin.setAccessibleName(tr("Garder au premier plan"))
        self.menu_button = QToolButton()  # the gear opens the settings, and closes them again
        self.menu_button.setIcon(glyph("settings"))
        self.menu_button.setIconSize(QSize(20, 20))
        self.menu_button.setToolTip(tr("Paramètres"))
        self.menu_button.setAccessibleName(tr("Paramètres"))
        self.menu_button.clicked.connect(self.toggle_settings)

        self.estop = QToolButton()  # emergency stop: a small power symbol, bottom right next to the resize grip
        self.estop.setObjectName("estop")
        self.estop.setIcon(glyph("ui/power"))
        self.estop.setIconSize(QSize(24, 24))
        self.estop.setFixedSize(38, 38)  # big enough to hit without aiming
        self.estop.setToolTip(tr("Arrêt d'urgence") + f" ({service.settings.hotkeys.emergency_stop})")
        self.estop.setAccessibleName(tr("Arrêt d'urgence"))
        self.estop.clicked.connect(service.emergency_stop)

        self.minimize_button = QToolButton()
        self.minimize_button.setIcon(glyph("ui/minimize"))
        self.minimize_button.setIconSize(QSize(18, 18))
        self.minimize_button.setToolTip(tr("Réduire"))
        self.minimize_button.setAccessibleName(tr("Réduire"))
        self.minimize_button.clicked.connect(self.showMinimized)
        self.close_button = QToolButton()
        self.close_button.setIcon(glyph("close"))
        self.close_button.setIconSize(QSize(18, 18))
        self.close_button.setToolTip(tr("Fermer"))
        self.close_button.setAccessibleName(tr("Fermer"))
        self.close_button.clicked.connect(self.close)
        logo = PunchLabel()  # click the mascot: a fist hits the window
        logo.setPixmap(app_icon().pixmap(24, 24))
        logo.setCursor(Qt.CursorShape.PointingHandCursor)
        name = QLabel("OctoTap")
        name.setObjectName("title")
        self.titlebar = TitleBar()
        header = QHBoxLayout(self.titlebar)
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(logo)
        header.addWidget(name)
        header.addStretch(1)
        header.addWidget(self.pin)
        header.addWidget(self.menu_button)
        header.addWidget(self.minimize_button)
        header.addWidget(self.close_button)

        self.back_bar = QWidget()  # replaces the tabs on the secondary pages
        back = QHBoxLayout(self.back_bar)
        back.setContentsMargins(0, 0, 0, 0)
        self.back_button = QPushButton(tr("← Retour"))
        self.back_button.setObjectName("back")
        back.addWidget(self.back_button)
        back.addStretch(1)
        self.back_button.clicked.connect(self.go_back)
        self.settings.done.connect(self.go_back)
        self.settings.openPage.connect(self.show_page)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.go_back)
        self._return_to = 0

        self.banner = QFrame()
        self.banner.setObjectName("banner")
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        QVBoxLayout(self.banner).addWidget(self.banner_text)

        # State as plain coloured text, centred, with the counters under it (a pill looked like a button).
        self.strip = QLabel()
        self.strip.setObjectName("status")
        self.strip.setProperty("kind", "idle")
        self.detail = ElidedLabel()
        self.detail.setObjectName("muted")
        self.message = ElidedLabel()
        self.message.setObjectName("muted")
        centre = QVBoxLayout()
        centre.setSpacing(0)
        for label in (self.strip, self.detail, self.message):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            centre.addWidget(label)
        grip = QSizeGrip(self)
        bottom = QHBoxLayout()
        bottom.addSpacing(grip.sizeHint().width() + self.estop.sizeHint().width())  # keeps the text centred
        bottom.addLayout(centre, 1)
        bottom.addWidget(self.estop, 0, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        bottom.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        self._stopped_until = 0.0  # the red "Arrêté" lasts a few seconds
        self._was_busy = False
        self._pause_shown = False

        central = _Backdrop()
        central.setObjectName("window")
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        layout.addWidget(self.titlebar)
        layout.addWidget(self.tabs)
        layout.addWidget(self.back_bar)
        layout.addWidget(self.banner)
        layout.addWidget(self.stack, 1)
        layout.addLayout(bottom)
        self.setCentralWidget(central)
        self.show_warnings()

        self.tabs.currentChanged.connect(lambda i: self.show_page(i) if i >= 0 else None)
        self.pin.toggled.connect(self.set_pinned)
        HotkeyEdit.capture_hook = lambda on: setattr(service, "capturing", on)
        if service.settings.pinned:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            self.on_top = True
            self.pin.setChecked(True)

        screen = QApplication.primaryScreen().availableGeometry()
        hint = self.quick.sizeHint()
        self.setMinimumSize(360, 440)  # a floor; the width then follows what the pages need (fit_min_width)
        # room to spare: real fonts are wider than the layout hint, and a scroll bar on this tab is a defect
        self.resize(max(520, hint.width() + 90), min(hint.height() + 235, int(screen.height() * 0.92)))
        self._auto_height = True  # the Autoclicker tab fits its window until the user resizes it by hand
        self._fitting = False
        self._fit_armed = False  # resizes before the first fit are the window's own
        self.quick.layoutChanged.connect(lambda: QTimer.singleShot(0, self.fit_quick))
        self.quick.layoutChanged.connect(lambda: QTimer.singleShot(0, self.fit_min_width))
        QTimer.singleShot(0, self.fit_quick)
        QTimer.singleShot(0, self.fit_min_width)

        self.recording_bar = RecordingBar(service)
        self._build_tray()

        self.bridge = Bridge()
        self.bridge.event.connect(self._on_event)
        service.subscribe(lambda kind, payload: self.bridge.event.emit(kind, payload))

        self.poll = QTimer(self)
        self.poll.setInterval(100)
        self.poll.timeout.connect(self.refresh_status)
        self.poll.start()
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(service.tick_schedules)
        self.clock.start()

        self.show_page(min(max(service.settings.last_page, 0), len(self.pages) - 1))
        self.refresh_status()

    # -- pin and navigation
    def show_warnings(self) -> None:
        warnings = self.service.warnings
        self.banner.setVisible(bool(warnings))
        self.banner_text.setText(tr("Attention :") + " " + " ".join(warnings))

    def set_pinned(self, pinned: bool) -> None:
        self.pin.blockSignals(True)
        self.pin.setChecked(pinned)
        self.pin.blockSignals(False)
        self.service.settings.pinned = pinned
        if self.on_top == pinned:
            return
        self.on_top = pinned
        if self.isVisible() and winapi.set_topmost(int(self.winId()), pinned):
            return  # in place: no hide and show (blink), and the window keeps its size and position
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, pinned)

    def fit_min_width(self) -> None:
        """The window cannot be narrowed past what its widest page and its tabs need: nothing is cut off or scrolled."""
        chrome = self.width() - self.stack.width() + self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        pages = max(page.minimumSizeHint().width() for page in self.pages)  # + a vertical scroll bar's width
        self.setMinimumWidth(max(360, pages, self.tabs.sizeHint().width()) + chrome)

    def fit_quick(self) -> None:
        """No empty band under the Autoclicker: the window is as tall as the rows that are shown."""
        if not self._auto_height or self.stack.currentIndex() != 0 or not self.isVisible():
            return
        chrome = self.height() - self.stack.height()
        wanted = self.quick.sizeHint().height() + chrome + 4
        wanted = max(
            self.minimumHeight(), min(wanted, int(QApplication.primaryScreen().availableGeometry().height() * 0.92))
        )
        if abs(wanted - self.height()) > 2:
            self._fitting = True
            self.resize(self.width(), wanted)
            self._fitting = False
        QTimer.singleShot(50, lambda: setattr(self, "_fit_armed", True))

    def resizeEvent(self, event) -> None:  # noqa: N802
        if self._fit_armed and not self._fitting:
            self._auto_height = False  # a manual resize (or the window's own first layout) is respected from now on
        super().resizeEvent(event)

    def toggle_settings(self) -> None:
        if self.stack.currentIndex() >= self.TAB_COUNT:
            self.go_back()
        else:
            self.show_page(self.SETTINGS)

    def go_back(self) -> None:
        if self.stack.currentIndex() >= self.TAB_COUNT:
            self.show_page(self._return_to)

    def show_page(self, index: int) -> None:
        current = self.stack.currentIndex()
        if index >= self.TAB_COUNT and current < self.TAB_COUNT:
            self._return_to = current  # where "Retour" leads
        self.stack.setCurrentIndex(index)
        secondary = index >= self.TAB_COUNT
        self.tabs.setVisible(not secondary)
        self.back_bar.setVisible(secondary)
        self.tabs.blockSignals(True)
        if not secondary:
            self.tabs.setCurrentIndex(index)
        self.tabs.blockSignals(False)
        page = self.pages[index]
        if hasattr(page, "refresh") and page is not self.lab:
            page.refresh()
        if index == 0:
            self.quick.commit()  # the start key runs what the Autoclicker tab shows
        self.service.settings.last_page = index

    # -- tray
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(app_icon(), self)
        menu = QMenu()
        self.tray_state = QAction(tr("Inactif"), menu)
        self.tray_state.setEnabled(False)
        self.tray_pause = QAction(tr("Pause / reprendre"), menu)
        self.tray_stop = QAction(tr("Arrêt d'urgence"), menu)
        show = QAction(tr("Afficher OctoTap"), menu)
        quit_action = QAction(tr("Quitter"), menu)
        self.tray_pause.triggered.connect(self._toggle_pause)
        self.tray_stop.triggered.connect(self.service.emergency_stop)
        show.triggered.connect(self.bring_up)
        quit_action.triggered.connect(self.quit)
        for action in (self.tray_state, self.tray_pause, self.tray_stop, show, quit_action):
            menu.addAction(action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self.bring_up() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        self._tray_menu = menu
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _toggle_pause(self) -> None:
        if self.service.engine.state == State.PAUSED_MANUAL:
            self.service.resume()
        else:
            self.service.pause()

    def bring_up(self) -> None:
        for timer in (self.poll, self.clock):  # a window that was closed must not stay frozen when it comes back
            if not timer.isActive():
                timer.start()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit(self) -> None:
        self.quitting = True
        self.close()
        QApplication.quit()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.on_top and not self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint:
            winapi.set_topmost(int(self.winId()), True)  # the native window was rebuilt: Qt's own flag is out of date

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        background = self.service.background_work()
        if not self.quitting and self.service.settings.close_to_tray and self.tray.isVisible():
            event.ignore()
            self.hide()
            text = (
                tr("OctoTap reste actif : {n} macro(s) ou planification(s) en attente. Pour quitter : icône → Quitter.")
                if background
                else tr("OctoTap reste actif dans la zone de notification.")
            ).format(n=len(background))
            self.tray.showMessage("OctoTap", text, self.windowIcon(), 3000)
            return
        # Closing for good ends active macros and armed schedules: say so instead of doing it silently.
        if background and not self.quitting:
            answer = QMessageBox.question(
                self,
                "OctoTap",
                tr(
                    "Quitter OctoTap arrête {n} macro(s) ou planification(s) active(s) : elles ne se déclencheront plus."
                ).format(n=len(background))
                + "\n\n"
                + tr("Quitter quand même ?"),
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.service.settings_store.save(self.service.settings)
        self.recording_bar.end()
        self.poll.stop()
        self.clock.stop()
        self.tray.hide()
        super().closeEvent(event)
        QTimer.singleShot(
            0, QApplication.quit
        )  # closing for good ends the app: no invisible instance with live hotkeys

    # -- live state
    def refresh_status(self) -> None:
        snap: Snapshot = self.service.engine.snapshot()
        self.quick.update_from(snap)
        busy = snap.state not in (State.IDLE, State.COMPLETED, State.ERROR)
        now = time.monotonic()
        if self._was_busy and not busy:
            self._stopped_until = now + STOPPED_FLASH_S
        if busy and not self._was_busy:
            self.message.setText("")
        self._was_busy = busy
        kind, text = state_kind(snap.state), state_label(snap.state)
        if not busy and snap.state in (State.COMPLETED, State.ERROR) and now < self._stopped_until:
            kind, text = "error", tr("Erreur") if snap.state == State.ERROR else tr("Arrêté")
        elif snap.state in (State.COMPLETED, State.ERROR):
            kind, text = "idle", tr("Inactif")
        self.strip.setText(text)
        if self.strip.property("kind") != kind:
            self.strip.setProperty("kind", kind)
            self.strip.style().unpolish(self.strip)
            self.strip.style().polish(self.strip)
        c = snap.counters
        shown = snap.state != State.IDLE and snap.state != State.ARMED
        self.detail.setText(
            f"{c.clicks} " + tr("clics") + f" · {c.actions} " + tr("actions") + f" · {format_duration(snap.elapsed_s)}"
            if shown
            else ""
        )
        self.estop.setEnabled(busy or self.service.recorder.state != "idle")
        self.tray_state.setText(text)
        self.tray.setToolTip("OctoTap — " + text)
        self.tray_pause.setEnabled(snap.state in (State.RUNNING, State.PAUSED_FOCUS, State.PAUSED_MANUAL))
        if snap.state in PAUSED_STATES and snap.pause_reason:
            from .widgets import pause_reason_text

            self.message.setText(pause_reason_text(snap.pause_reason))
            self._pause_shown = True
        elif self._pause_shown:  # the pause is over: its explanation must go with it
            self.message.setText("")
            self._pause_shown = False

    def _on_event(self, kind: str, payload) -> None:
        if kind == "notice":
            code, detail = payload
            text = NOTICES.get(code, code).format(d=detail)
            self.message.setText(text)
            if not self.isVisible() and self.tray.isVisible():
                self.tray.showMessage("OctoTap", text, self.windowIcon(), 4000)
        elif kind == "finished":
            result: RunResult = payload
            self.message.setText(stop_reason_text(result.reason))
            if result.state == State.ERROR:
                # Engine messages are English log text: only the raw text of a genuine failure is worth showing.
                raw = result.message if result.reason in (StopReason.INTERNAL_ERROR, StopReason.INPUT_ERROR) else ""
                show_error(
                    self, stop_reason_text(result.reason), title=tr("L'automatisation s'est arrêtée"),
                    details=raw[:1].upper() + raw[1:], modal=False,
                )  # fmt: skip
            self.lab.on_finished(result)
            self.history.refresh()
        elif kind in ("schedules", "history"):
            self.planning.refresh()
            self.history.refresh()
        elif kind == "settings":
            self.quick.refresh()
        elif kind == "recording":
            if payload in ("started", "recording", "paused"):
                self.recording_bar.begin() if payload == "started" else self.recording_bar.refresh()
            else:
                self.recording_bar.end()
        elif kind == "recording_done":
            macro: Macro = payload
            self.bring_up()
            self.show_page(1)
            self.macros.load_recorded(macro)
