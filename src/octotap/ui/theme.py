"""ReefKit look (Reef design tokens, as in Shrimp'It and CoralPick): night blue, cyan focus, copper accents.

State colors always come with a text label: color is never the only signal.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QFontDatabase, QIcon

from ..machine import State

ASSETS = Path(__file__).resolve().parent.parent / "assets"
CYAN = "#27E0FF"
ABYSS = "#082D4D"
SURFACE = "#123A50"
ACTION = "#078BCE"
LINE = "#1F5470"
TEXT = "#E0F2FC"
MUTED = "#9fbfd4"
NIGHT = "#061d30"
GREEN = "#5CE08A"  # on / running
RED = "#ff6b86"  # off / error


def tr(text: str) -> str:
    """Translate an interface string (French source text). A future translation only adds a .qm file."""
    return QCoreApplication.translate("OctoTap", text)


def app_icon() -> QIcon:
    return QIcon(str(ASSETS / "branding" / "octotap.png"))


def title_font() -> str:
    font_id = QFontDatabase.addApplicationFont(str(ASSETS / "fonts" / "chakra-petch-bold.ttf"))
    families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
    return families[0] if families else "Consolas"


def state_kind(state: State) -> str:
    return {
        State.RUNNING: "active", State.COUNTDOWN: "active", State.PAUSED_MANUAL: "paused",
        State.PAUSED_FOCUS: "paused", State.ERROR: "error", State.ARMED: "armed",
    }.get(state, "idle")  # fmt: skip


def state_label(state: State) -> str:
    return {
        State.IDLE: tr("Inactif"), State.ARMED: tr("Activé : en attente du déclencheur"),
        State.COUNTDOWN: tr("Compte à rebours"), State.RUNNING: tr("En cours"),
        State.PAUSED_MANUAL: tr("En pause"), State.PAUSED_FOCUS: tr("Suspendu : cible inactive"),
        State.STOPPING: tr("Arrêt en cours…"), State.COMPLETED: tr("Terminé"), State.ERROR: tr("Erreur"),
    }[state]  # fmt: skip


def glyph(name: str) -> QIcon:
    """ReefKit's pixel-art icons (assets/icons): pin, settings."""
    path = ASSETS / "icons" / f"{name}.png"
    return QIcon(str(path)) if path.is_file() else QIcon()


def stylesheet(font: str, scale: float = 1.0) -> str:
    size = round(13 * scale)
    ui = (ASSETS / "icons" / "ui").as_posix()
    return f"""
    QWidget {{ color: {TEXT}; font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: {size}px; }}
    QDialog {{ background: {NIGHT}; }}
    QWidget#page {{ background: transparent; }}
    QWidget#window {{ background: {NIGHT}; border: 1px solid {LINE}; border-radius: 12px; }}
    QWidget#titlebar {{ background: transparent; }}
    QLabel {{ background: transparent; }}
    QLabel#title {{ font-family: '{font}'; font-size: {round(18 * scale)}px; font-weight: bold; }}
    QLabel#heading {{ font-family: '{font}'; font-size: {round(14 * scale)}px; font-weight: bold; color: {CYAN}; }}
    QLabel#muted {{ color: {MUTED}; }}
    QLabel#error {{ color: #ffb3bd; }}
    QLabel#ok {{ color: #5CE08A; }}
    QLabel#bigNumber {{ font-family: '{font}'; font-size: {round(30 * scale)}px; font-weight: bold; }}
    QFrame#card, QGroupBox {{ background: rgba(8, 45, 77, 150); border: 1px solid {LINE}; border-radius: 10px; }}
    QGroupBox {{ margin-top: 14px; padding: 10px 8px 8px 8px; font-weight: 600; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {CYAN}; }}
    QFrame#banner {{ background: #4a2a12; border: 1px solid #FFC266; border-radius: 8px; }}
    QFrame#recording {{ background: #5a1020; border: 2px solid #FF4D6A; border-radius: 10px; }}
    QListWidget#nav {{ background: {ABYSS}; border: none; border-right: 1px solid {LINE}; outline: 0; padding: 6px; }}
    QListWidget#nav::item {{ padding: 10px 14px; border-radius: 8px; margin: 2px 0; }}
    QListWidget#nav::item:selected {{ background: #0e4a6e; color: #ffffff; font-weight: 600; }}
    QListWidget#nav::item:hover {{ background: {SURFACE}; }}
    QPushButton {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 8px; padding: 0 12px; min-height: 28px; }}
    QPushButton:hover {{ background: #184a66; border-color: #2f7396; }}
    QPushButton:pressed {{ background: #0d3045; }}
    QPushButton:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
    QKeySequenceEdit:focus, QCheckBox:focus, QDateTimeEdit:focus, QPlainTextEdit:focus, QListWidget:focus,
    QTableWidget:focus {{ border: 1px solid {CYAN}; }}
    QPushButton#seg {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 8px; min-height: 40px; font-weight: 600; }}
    QPushButton#seg:checked {{ background: #0676b0; border: 2px solid {CYAN}; color: #ffffff; }}
    QPushButton#link {{ background: transparent; border: none; color: {CYAN}; text-align: left; min-height: 24px; }}
    QPushButton#back {{ background: rgba(4, 24, 42, 215); border: 1px solid {CYAN}; border-radius: 8px; color: #ffffff; font-weight: 600; padding: 0 14px; min-height: 28px; }}
    QPushButton#back:hover {{ background: #0e4a6e; }}
    QPushButton#giant {{ min-height: 56px; font-size: {round(20 * scale)}px; border-radius: 10px; }}
    QPushButton#primary {{ background: #0676b0; color: #ffffff; border: 1px solid {ACTION}; font-weight: 600; min-height: 36px; }}
    QPushButton#primary:hover {{ background: #0780c0; border-color: #2aa6de; }}
    QLabel#status {{ font-size: 16px; font-weight: 700; color: {MUTED}; background: transparent; }}
    QLabel#keycap {{ min-width: 52px; min-height: 34px; padding: 0 6px; font-size: 17px; font-weight: bold;
        color: {TEXT}; background: {SURFACE}; border: 1px solid {LINE}; border-bottom: 4px solid {LINE}; border-radius: 8px; }}
    QLabel#keycap[waiting="true"] {{ color: {CYAN}; border-color: {CYAN}; font-size: 13px; }}
    QLabel#status[kind="active"] {{ color: #5CE08A; }}
    QLabel#status[kind="paused"] {{ color: #ffd28a; }}
    QLabel#status[kind="error"] {{ color: #ff6b86; }}
    QLabel#status[kind="armed"] {{ color: {CYAN}; }}
    QToolButton#estop {{ border: 1px solid #ff6b86; border-radius: 19px; padding: 2px; background: #3a1220; }}
    QToolButton#estop:hover {{ background: #8a1830; }}
    QToolButton#estop:disabled {{ border-color: {LINE}; background: transparent; }}
    QPushButton#stop {{ background: #8a1830; color: #ffffff; border: 1px solid #ff6b86; font-weight: 700; min-height: 36px; }}
    QPushButton#stop:hover {{ background: #a31d3a; }}
    QPushButton:disabled {{ background: #14354d; color: #7b92ad; border-color: #204762; }}
    QPushButton#tool, QPushButton#toolAccent {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 0 10px; min-height: 24px; }}
    QPushButton#tool:hover {{ background: {SURFACE}; border-color: {LINE}; }}
    QPushButton#toolAccent {{ border-color: {ACTION}; color: {CYAN}; font-weight: 600; }}
    QPushButton#toolAccent:hover {{ background: #0b3e5e; border-color: #2aa6de; }}
    QPushButton#tool:disabled, QPushButton#toolAccent:disabled {{ background: transparent; color: #4f6a82; border-color: transparent; }}
    QFrame#footer {{ background: {ABYSS}; border: 1px solid {LINE}; border-radius: 10px; }}
    QFrame#footer QLabel {{ background: transparent; border: none; }}
    QPushButton#primary:disabled {{ background: #14354d; color: #7b92ad; border-color: #204762; }}
    QPushButton#tap {{ background: #b3202f; border: 4px solid #5c0e18; border-radius: 75px; padding: 0;
                       min-width: 142px; max-width: 142px; min-height: 142px; max-height: 142px;
                       font-family: '{font}'; font-size: {round(28 * scale)}px; font-weight: bold; color: #ffffff; }}
    QPushButton#tap:hover {{ background: #cc2a3b; }}
    QPushButton#tap:pressed {{ background: #8f1824; }}
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit, QDateTimeEdit, QPlainTextEdit {{
        background: {ABYSS}; border: 1px solid {LINE}; border-radius: 8px; padding: 0 7px; min-height: 26px;
        selection-background-color: #087cac; }}
    QPlainTextEdit {{ padding: 6px; }}
    QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 28px; border-left: 1px solid {LINE}; }}
    QComboBox::down-arrow {{ image: url("{ui}/arrow-down.png"); width: 12px; height: 12px; }}
    QSpinBox::up-button, QDoubleSpinBox::up-button, QDateTimeEdit::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 22px; border-left: 1px solid {LINE}; border-top-right-radius: 7px; }}
    QSpinBox::down-button, QDoubleSpinBox::down-button, QDateTimeEdit::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; border-left: 1px solid {LINE}; border-bottom-right-radius: 7px; }}
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {SURFACE}; }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow, QDateTimeEdit::up-arrow {{ image: url("{ui}/arrow-up.png"); width: 10px; height: 10px; }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QDateTimeEdit::down-arrow {{ image: url("{ui}/arrow-down.png"); width: 10px; height: 10px; }}
    QCheckBox::indicator {{ width: 18px; height: 18px; }}
    QCheckBox::indicator:unchecked {{ image: url("{ui}/box-off.png"); }}
    QCheckBox::indicator:checked {{ image: url("{ui}/box-on.png"); }}
    QListWidget::indicator {{ width: 18px; height: 18px; }}
    QListWidget::indicator:unchecked {{ image: url("{ui}/box-off.png"); }}
    QListWidget::indicator:checked {{ image: url("{ui}/box-on.png"); }}
    QRadioButton::indicator {{ width: 18px; height: 18px; }}
    QRadioButton::indicator:unchecked {{ image: url("{ui}/radio-off.png"); }}
    QRadioButton::indicator:checked {{ image: url("{ui}/radio-on.png"); }}
    QTabBar#mainTabs::tab {{ padding: 6px 14px; margin-right: 4px; color: #9fbfd4; font-weight: 600; background: {ABYSS}; border: 1px solid {LINE}; border-bottom: none; border-top-left-radius: 9px; border-top-right-radius: 9px; }}
    QTabWidget#editorTabs::pane {{ border: none; border-top: 1px solid {LINE}; }}
    QTabWidget#editorTabs QTabBar::tab {{ padding: 7px 16px; margin-right: 4px; color: #9fbfd4; font-weight: 600; background: {ABYSS}; border: 1px solid {LINE}; border-bottom: none; border-top-left-radius: 9px; border-top-right-radius: 9px; }}
    QTabWidget#editorTabs QTabBar::tab:hover {{ color: {TEXT}; background: {SURFACE}; }}
    QTabWidget#editorTabs QTabBar::tab:selected {{ color: #ffffff; background: #0e4a6e; border-color: {CYAN}; }}
    QLineEdit#macroName {{ font-size: 18px; font-weight: 700; min-height: 34px; }}
    QFrame#divider {{ color: {LINE}; background: {LINE}; max-height: 1px; border: none; }}
    QTabBar#mainTabs::tab:hover {{ color: {TEXT}; background: {SURFACE}; }}
    QTabBar#mainTabs::tab:selected {{ color: #ffffff; background: #0e4a6e; border-color: {CYAN}; }}
    QTabBar#mainTabs[idle="true"]::tab:selected {{ color: #9fbfd4; background: {ABYSS}; border-color: {LINE}; }}
    QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px 8px; }}
    QToolButton:hover {{ background: {SURFACE}; border-color: {LINE}; }}
    QToolButton:checked {{ background: #0b3e5e; border-color: #2aa6de; }}
    QToolButton::menu-indicator {{ image: url("{ui}/arrow-down.png"); width: 10px; height: 10px; subcontrol-position: right center; subcontrol-origin: padding; left: -6px; }}
    QComboBox QAbstractItemView {{ background: {ABYSS}; border: 1px solid {LINE}; selection-background-color: #0e4a6e; }}
    QCheckBox, QRadioButton {{ spacing: 8px; padding: 2px; border: 1px solid transparent; border-radius: 5px; }}
    QListWidget, QTableWidget {{ background: rgba(4, 24, 42, 200); border: 1px solid {LINE}; border-radius: 8px; gridline-color: {LINE};
                                 alternate-background-color: rgba(18, 58, 80, 120); }}
    QListWidget::item {{ padding: 5px 8px; }}
    QListWidget::item:selected, QTableWidget::item:selected {{ background: #0e4a6e; color: #ffffff; }}
    QHeaderView::section {{ background: {SURFACE}; color: {TEXT}; border: none; border-right: 1px solid {LINE}; padding: 6px 8px; font-weight: 600; }}
    QProgressBar {{ background: {ABYSS}; border: 1px solid {LINE}; border-radius: 7px; text-align: center; min-height: 16px; }}
    QProgressBar::chunk {{ background: {ACTION}; border-radius: 6px; }}
    QScrollArea {{ border: 1px solid {LINE}; border-radius: 8px; background: rgba(4, 24, 42, 200); }}
    QScrollArea#quickScroll {{ border: none; background: transparent; }}
    QScrollBar:vertical {{ background: {ABYSS}; width: 12px; }}
    QScrollBar::handle:vertical {{ background: #2f7396; border-radius: 5px; min-height: 24px; }}
    QScrollBar:horizontal {{ background: {ABYSS}; height: 12px; }}
    QScrollBar::handle:horizontal {{ background: #2f7396; border-radius: 5px; min-width: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QMenu {{ background: {ABYSS}; border: 1px solid {LINE}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: #0e4a6e; }}
    QMenu::item:disabled {{ color: #6f8aa3; }}
    QToolTip {{ background: #08253d; color: #d8eeff; border: 1px solid #2d718b; }}
    """
