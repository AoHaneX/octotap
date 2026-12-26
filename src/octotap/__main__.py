"""Start OctoTap: ``python -m octotap [--background]``; ``--self-test REPORT`` checks a build."""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
import traceback
from pathlib import Path


def instance_name(data_directory: Path) -> str:
    digest = hashlib.sha256(str(data_directory).lower().encode("utf-8")).hexdigest()[:16]
    return f"BlueShrimp.OctoTap.{digest}"


def _check(condition: bool, failure: str) -> None:
    if not condition:
        raise RuntimeError(failure)


def self_test(report: Path) -> int:
    """Check, in a throw-away profile and without any real input, that a build has its code, Qt and resources."""
    lines: list[str] = []
    try:
        from PySide6.QtWidgets import QApplication

        from . import __version__, keys, winapi
        from .backend import FakeBackend
        from .service import AppService
        from .ui import theme
        from .ui.window import MainWindow

        qapp = QApplication.instance() or QApplication(["octotap"])
        lines.append(f"OctoTap {__version__}")
        _check(not theme.app_icon().isNull(), "icône introuvable")
        font = theme.title_font()
        _check(font != "Consolas", "police Chakra Petch introuvable")
        _check(keys.is_valid_key("F6"), "table des touches")
        with tempfile.TemporaryDirectory() as folder:
            service = AppService(FakeBackend(), Path(folder), probe=lambda _t: True)
            window = MainWindow(service)
            _check(window.stack.count() == 7, "pages manquantes")
            window.tray.hide()
            window.quitting = True
            window.close()
            service.shutdown()
        lines.append(f"Police du titre : {font}")
        lines.append(f"Écrans détectés : {len(winapi.WindowsBackend().monitors())}")
        _ = qapp
        lines.append("OK")
        code = 0
    except Exception:  # noqa: BLE001 - the report must say what failed
        lines.append(traceback.format_exc())
        code = 1
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return code


def notify_running_instance(name: str) -> None:
    from PySide6.QtNetwork import QLocalSocket

    socket = QLocalSocket()
    socket.connectToServer(name)
    if socket.waitForConnected(1500):
        socket.write(b"show")
        socket.waitForBytesWritten(1000)
        socket.disconnectFromServer()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="octotap", description="Autoclicker, macros et planification locale")
    parser.add_argument("--background", action="store_true", help="démarrer dans la zone de notification")
    parser.add_argument("--self-test", metavar="REPORT", type=Path, help="vérifier l'installation puis quitter")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.self_test:
        return self_test(args.self_test)

    import logging
    from logging.handlers import RotatingFileHandler

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QApplication

    from . import store, winapi
    from .service import AppService
    from .ui import theme
    from .ui.errors import show_error
    from .ui.window import MainWindow

    directory = store.data_directory()
    directory.mkdir(parents=True, exist_ok=True)  # the log lives there: it must exist before the first save
    handler = RotatingFileHandler(directory / "octotap.log", maxBytes=200_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.getLogger("octotap").addHandler(handler)
    logging.getLogger("octotap").setLevel(logging.INFO)  # states and sources only: never keys or texts

    winapi.set_app_id("BlueShrimp.OctoTap")
    winapi.ensure_dpi_awareness()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qapp = QApplication(sys.argv[:1])
    qapp.setApplicationName("OctoTap")
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setWindowIcon(theme.app_icon())
    name = instance_name(directory)
    if not winapi.claim_single_instance("Local\\" + name):
        notify_running_instance(name)
        return 0

    service = AppService(winapi.WindowsBackend(), directory, probe=winapi.probe_hotkey)
    qapp.setStyleSheet(theme.stylesheet(theme.title_font(), service.settings.ui_scale))
    monitor = winapi.InputMonitor(service.on_key, service.on_mouse)
    try:
        monitor.start()
        service.monitor = monitor
    except Exception as error:  # noqa: BLE001 - the app stays usable by mouse without global hotkeys
        service.warnings.append(f"Raccourcis globaux indisponibles : {error}")
    window = MainWindow(service)

    def unexpected(kind, value, trace) -> None:
        """An unhandled error in the interface: the same dialog as every other error, and the log keeps the trace."""
        text = "".join(traceback.format_exception(kind, value, trace))
        sys.__excepthook__(kind, value, trace)
        show_error(window, f"{kind.__name__} : {value}", title=theme.tr("Erreur inattendue"), details=text, modal=False)

    sys.excepthook = unexpected

    server = QLocalServer()
    QLocalServer.removeServer(name)
    server.listen(name)

    def show_requested() -> None:
        server.nextPendingConnection()
        window.bring_up()

    server.newConnection.connect(show_requested)
    qapp.aboutToQuit.connect(service.shutdown)
    if not (args.background or service.settings.start_in_tray) or not window.tray.isVisible():
        window.show()
    return qapp.exec()


def report_crash() -> None:
    """Started with pythonw there is no console: a crash at start-up must still tell the user and leave a trace."""
    import ctypes

    text = traceback.format_exc()
    try:
        from . import store

        directory = store.data_directory()
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "octotap-crash.log").write_text(text, encoding="utf-8")
    except OSError:
        pass
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(
            None, "OctoTap n'a pas pu démarrer.\n\n" + text.strip().splitlines()[-1], "OctoTap", 0x10
        )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:  # noqa: BLE001 - last resort at the very top
        report_crash()
        raise SystemExit(1) from None
