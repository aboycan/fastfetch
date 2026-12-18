"""GUI application bootstrap."""

from __future__ import annotations

import os
import sys
import threading

from fastfetch import APP_NAME, RESPONSIBLE_USE_SUMMARY
from fastfetch.browser.ipc import IPCServer, validate_add_message
from fastfetch.config.settings import Settings, app_data_dir
from fastfetch.core.runtime import ManagerRuntime, build_manager
from fastfetch.utils.logger import get_logger, setup_logging

log = get_logger("app")
EXIT_GRACE_SECONDS = 3.0


def _force_exit(code: int) -> None:
    """End the process although a worker thread is stuck, e.g. in a slow website request."""
    log.warning("background work did not finish; ending the process")
    try:
        import psutil
        for child in psutil.Process().children(recursive=True):
            if child.name().lower().startswith(("ffmpeg", "ffprobe")):
                child.kill()
    except Exception:
        log.exception("could not stop FFmpeg")
    finally:
        os._exit(code)


def run_gui(initial_urls: list[str] | None = None) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from fastfetch.gui.bridge import EngineBridge
    from fastfetch.gui.main_window import ICON, MainWindow
    from fastfetch.gui.theme import stylesheet

    # Qt prints harmless font-database notices on macOS; keep the terminal clean.
    os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.fonts=false;qt.text.font.db=false")
    setup_logging(app_data_dir() / "logs")
    settings = Settings.load()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setWindowIcon(QIcon(str(ICON)))
    app.setStyleSheet(stylesheet(settings.theme))

    if not settings.responsible_use_accepted:
        box = QMessageBox()
        box.setWindowTitle(f"Welcome to {APP_NAME}")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("Use FastFetch responsibly")
        box.setInformativeText(RESPONSIBLE_USE_SUMMARY)
        agree = box.addButton("I agree", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Quit", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(agree)
        box.exec()
        if box.clickedButton() is not agree:
            return 0
        settings.responsible_use_accepted = True
        try:
            settings.save()
        except OSError:
            log.exception("could not save settings")

    try:
        runtime = ManagerRuntime(build_manager(settings)).start()
    except Exception as exc:
        log.exception("engine failed to start")
        QMessageBox.critical(None, APP_NAME, f"The download engine could not start:\n{exc}")
        return 1
    bridge = EngineBridge(runtime)
    window = MainWindow(bridge, settings)

    async def handle_ipc(msg: dict) -> dict:
        action = msg.get("action")
        if action == "ping":
            return {"ok": True}
        if action == "show":
            bridge.externalRequest.emit({"action": "show"})
            return {"ok": True}
        if action == "add":
            if msg.get("source") == "browser" and not window.settings.browser_integration:
                return {"ok": False, "error": "Browser integration is turned off in FastFetch settings."}
            clean = validate_add_message(msg)
            bridge.externalRequest.emit({"action": "add", **clean, "source": msg.get("source", "another app")})
            return {"ok": True, "pending_confirmation": True}
        return {"ok": False, "error": f"unknown action {action!r}"}

    ipc = IPCServer(handle_ipc)
    try:
        runtime.call_sync(ipc.start)
    except Exception:
        log.exception("IPC server failed; browser integration and single-instance hand-off disabled")
        ipc = None

    window.show()
    for url in initial_urls or []:
        QTimer.singleShot(400, lambda u=url: bridge.externalRequest.emit({"action": "add", "url": u,
                                                                          "source": "command line"}))
    code = app.exec()
    if ipc is not None:
        try:
            runtime.call_sync(ipc.stop)
        except Exception:
            log.exception("IPC shutdown failed")
    runtime.stop()
    # Python waits for worker threads before it exits; don't let one keep a closed app running.
    watchdog = threading.Timer(EXIT_GRACE_SECONDS, _force_exit, args=(code,))
    watchdog.daemon = True
    watchdog.start()
    return code
