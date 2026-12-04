"""Desktop app: one window with a Start button and the API URL.

Run from source with `python -m studio_bridge.desktop`. The packaged app (PyInstaller,
see `packaging/`) starts here too.

On first launch the app downloads the Camoufox browser. Start runs the same HTTP API
as the CLI (`python -m studio_bridge`) in a background thread and opens the browser
window; Stop closes both.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import logging
import re
import socket
import sys
import threading
from pathlib import Path
from typing import Optional

import uvicorn
from PySide6.QtCore import QObject, QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFontDatabase, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .config import APP_NAME, Settings, data_dir
from .server import MODEL_ID, create_app

log = logging.getLogger("studio_bridge.desktop")

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PERCENT = re.compile(r"(\d{1,3})%")
SIZE = re.compile(r"([\d.]+)/([\d.]+)\s*[KMG]i?B")


# ---- Camoufox browser install --------------------------------------------------


def browser_installed() -> bool:
    try:
        from camoufox.pkgman import camoufox_path

        camoufox_path(download_if_missing=False)
        return True
    except Exception:  # noqa: BLE001 - not installed, outdated, or unreadable: install again
        return False


class _StreamToSignal(io.TextIOBase):
    """File-like object that forwards written text to a Qt signal."""

    def __init__(self, signal: Signal) -> None:
        self._signal = signal

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def write(self, text: str) -> int:
        if text:
            self._signal.emit(text)
        return len(text)


class InstallThread(QThread):
    """Runs `camoufox fetch` in this process and streams its output."""

    output = Signal(str)
    finished_ok = Signal(bool, str)

    def run(self) -> None:
        stream = _StreamToSignal(self.output)
        ok, message = False, ""
        try:
            from camoufox.__main__ import cli

            # stdout/stderr are swapped for the whole process while this runs. Nothing
            # else prints at that time: the bridge cannot start until the install ends.
            with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                try:
                    cli.main(["fetch"], prog_name="camoufox", standalone_mode=False)
                except SystemExit as exc:
                    if exc.code not in (0, None):
                        raise RuntimeError(f"camoufox fetch exited with code {exc.code}") from exc
            ok = browser_installed()
            message = "" if ok else "The browser download finished but Camoufox is still not found."
        except Exception as exc:  # noqa: BLE001 - shown to the user
            message = str(exc) or type(exc).__name__
        self.finished_ok.emit(ok, message)


# ---- HTTP API in a background thread ------------------------------------------


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


class BridgeServer:
    """Uvicorn + the browser worker, started and stopped from the UI thread."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.app = create_app(settings)
        config = uvicorn.Config(
            self.app,
            host=settings.host,
            port=settings.port,
            log_config=None,  # logs go to the app's log panel
            log_level="warning",
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._run, name="bridge-http", daemon=True)
        self.crashed: Optional[str] = None

    def _run(self) -> None:
        try:
            self._server.run()
        except SystemExit:  # uvicorn exits when it cannot bind
            self.crashed = "The HTTP server stopped. See the log."
        except Exception as exc:  # noqa: BLE001
            log.exception("HTTP server failed")
            self.crashed = str(exc)

    def start(self) -> None:
        self._thread.start()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def worker_status(self) -> tuple[str, Optional[str]]:
        worker = getattr(self.app.state, "worker", None)
        if worker is None:
            return "starting", None
        return worker.status, worker.last_error

    def stop(self) -> None:
        """Blocking: closes the browser and the server. Call off the UI thread."""
        self._server.should_exit = True
        self._thread.join(60)


# ---- logging into the window ---------------------------------------------------


class _LogBridge(QObject):
    line = Signal(str)


class QtLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.bridge = _LogBridge()
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bridge.line.emit(self.format(record))
        except Exception:  # noqa: BLE001
            pass


# ---- main window ---------------------------------------------------------------

STATE_TEXT = {
    "checking": ("Checking browser…", "#6b7280"),
    "missing": ("Browser not installed", "#b45309"),
    "installing": ("Installing browser… (first launch only)", "#2563eb"),
    "install_failed": ("Browser install failed", "#dc2626"),
    "stopped": ("Stopped", "#6b7280"),
    "starting": ("Opening browser… sign in to Google in that window the first time", "#2563eb"),
    "ready": ("Running — the API is ready", "#16a34a"),
    "error": ("Browser error — see the log. It retries on the next request.", "#dc2626"),
    "stopping": ("Stopping…", "#6b7280"),
}


def _form(parent: QWidget) -> QFormLayout:
    form = QFormLayout(parent)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    return form


class MainWindow(QMainWindow):
    log_line = Signal(str)
    server_stopped = Signal()

    def __init__(self, log_handler: QtLogHandler) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.prefs = QSettings(APP_NAME, APP_NAME)
        self.base = Settings.from_env()
        self.server: Optional[BridgeServer] = None
        self.installer: Optional[InstallThread] = None
        self.state = "checking"

        # status
        self.status_dot = QLabel("●")
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_dot)
        status_row.addWidget(self.status_label, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        self.progress.hide()

        self.main_button = QPushButton("Start")
        self.main_button.setMinimumHeight(44)
        font = self.main_button.font()
        font.setPointSize(font.pointSize() + 3)
        font.setBold(True)
        self.main_button.setFont(font)
        self.main_button.clicked.connect(self.on_main_button)

        # API details
        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.url_field = QLineEdit()
        self.url_field.setReadOnly(True)
        self.url_field.setFont(mono)
        copy_url = QPushButton("Copy")
        copy_url.clicked.connect(lambda: self.copy(self.url_field.text(), "API URL"))
        url_row = QHBoxLayout()
        url_row.addWidget(self.url_field, 1)
        url_row.addWidget(copy_url)

        model_field = QLineEdit(MODEL_ID)
        model_field.setReadOnly(True)
        model_field.setFont(mono)
        key_label = QLabel("Any value (not checked)")

        api_box = QGroupBox("OpenAI-compatible API")
        api_form = _form(api_box)
        api_form.addRow("Base URL", url_row)
        api_form.addRow("Model", model_field)
        api_form.addRow("API key", key_label)

        # settings
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(int(self.prefs.value("port", self.base.port)))
        self.port_spin.valueChanged.connect(self.on_settings_changed)
        self.instruction_field = QLineEdit(str(self.prefs.value("system_instruction", self.base.system_instruction)))
        self.instruction_field.setPlaceholderText("Optional: title of a saved AI Studio system instruction")
        self.instruction_field.textChanged.connect(self.on_settings_changed)
        settings_box = QGroupBox("Settings")
        settings_form = _form(settings_box)
        settings_form.addRow("Port", self.port_spin)
        settings_form.addRow("System instruction", self.instruction_field)

        # log
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(mono)
        self.log_view.setMaximumBlockCount(2000)
        self.log_view.setMinimumHeight(140)
        log_box = QGroupBox("Log")
        QVBoxLayout(log_box).addWidget(self.log_view)

        hint = QLabel(f"Data folder: {data_dir()}")
        hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hint.setStyleSheet("color: #6b7280;")
        hint.setWordWrap(True)

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        title = QLabel(APP_NAME)
        title_font = title.font()
        title_font.setPointSize(title_font.pointSize() + 8)
        title_font.setBold(True)
        title.setFont(title_font)
        layout.addWidget(title)
        layout.addLayout(status_row)
        layout.addWidget(self.progress)
        layout.addWidget(self.main_button)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(line)
        layout.addWidget(api_box)
        layout.addWidget(settings_box)
        layout.addWidget(log_box, 1)
        layout.addWidget(hint)
        self.setCentralWidget(root)
        self.resize(560, 680)

        log_handler.bridge.line.connect(self.append_log)
        self.log_line.connect(self.append_log)
        self.server_stopped.connect(self.on_server_stopped)
        self._after_stop = None

        self.poll = QTimer(self)
        self.poll.setInterval(700)
        self.poll.timeout.connect(self.poll_server)

        self.update_url()
        self.set_state("checking")
        QTimer.singleShot(0, self.check_browser)

    # ---- helpers -----------------------------------------------------------

    def append_log(self, text: str) -> None:
        text = ANSI.sub("", text).rstrip()
        if text:
            self.log_view.appendPlainText(text)

    def copy(self, text: str, what: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self.statusBar().showMessage(f"{what} copied", 2000)

    def settings(self) -> Settings:
        return dataclasses.replace(
            self.base,
            port=self.port_spin.value(),
            system_instruction=self.instruction_field.text().strip(),
            hide_dock_icon=False,
        )

    def update_url(self) -> None:
        self.url_field.setText(f"http://{self.base.host}:{self.port_spin.value()}/v1")

    def on_settings_changed(self) -> None:
        self.prefs.setValue("port", self.port_spin.value())
        self.prefs.setValue("system_instruction", self.instruction_field.text().strip())
        self.update_url()

    def set_state(self, state: str, detail: str = "") -> None:
        self.state = state
        text, color = STATE_TEXT[state]
        if detail:
            text = f"{text}: {detail}"
        self.status_label.setText(text)
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 18px;")

        running = state in ("starting", "ready", "error")
        busy = state in ("checking", "installing", "stopping")
        self.main_button.setEnabled(not busy)
        if state in ("missing", "install_failed"):
            self.main_button.setText("Install browser")
        elif running:
            self.main_button.setText("Stop")
        else:
            self.main_button.setText("Start")
        self.port_spin.setEnabled(not running and not busy)
        self.instruction_field.setEnabled(not running and not busy)
        self.progress.setVisible(state == "installing")

    # ---- install -----------------------------------------------------------

    def check_browser(self) -> None:
        if browser_installed():
            self.set_state("stopped")
        else:
            self.start_install()

    def start_install(self) -> None:
        self.set_state("installing")
        self.progress.setRange(0, 0)  # busy until a percentage shows up
        self.append_log("Downloading the Camoufox browser. This happens once.")
        self.installer = InstallThread()
        self.installer.output.connect(self.on_install_output)
        self.installer.finished_ok.connect(self.on_install_done)
        self.installer.start()

    def on_install_output(self, text: str) -> None:
        clean = ANSI.sub("", text)
        percent = None
        sizes = SIZE.findall(clean)
        if sizes:
            done, total = (float(x) for x in sizes[-1])
            percent = int(done * 100 / total) if total else None
        elif PERCENT.findall(clean):
            percent = int(PERCENT.findall(clean)[-1])
        if percent is not None:
            self.progress.setRange(0, 100)
            self.progress.setValue(min(100, percent))
        # Progress bars redraw one line many times; log only plain lines.
        for piece in re.split(r"[\r\n]+", clean):
            if piece.strip() and not (PERCENT.search(piece) or SIZE.search(piece) or "━" in piece):
                self.append_log(piece.strip())

    def on_install_done(self, ok: bool, message: str) -> None:
        self.installer = None
        if ok:
            self.append_log("Browser installed.")
            self.set_state("stopped")
        else:
            self.append_log(f"Install failed: {message}")
            self.set_state("install_failed", message[:200])

    # ---- start / stop ------------------------------------------------------

    def on_main_button(self) -> None:
        if self.state in ("missing", "install_failed"):
            self.start_install()
        elif self.state in ("starting", "ready", "error"):
            self.stop_server()
        else:
            self.start_server()

    def start_server(self) -> None:
        settings = self.settings()
        if not port_free(settings.host, settings.port):
            QMessageBox.warning(
                self,
                APP_NAME,
                f"Port {settings.port} is already in use.\n\n"
                "Another copy of the bridge may be running. Close it or pick another port.",
            )
            return
        self.append_log(f"Starting. API: http://{settings.host}:{settings.port}/v1")
        self.server = BridgeServer(settings)
        self.server.start()
        self.set_state("starting")
        self.poll.start()

    def poll_server(self) -> None:
        server = self.server
        if server is None or self.state == "stopping":
            return
        if not server.alive:
            self.poll.stop()
            self.server = None
            self.set_state("stopped")
            if server.crashed:
                self.append_log(server.crashed)
            return
        status, error = server.worker_status()
        if status in ("starting", "ready", "error") and status != self.state:
            self.set_state(status, (error or "")[:160] if status == "error" else "")

    def stop_server(self, then=None) -> None:
        server = self.server
        if server is None:
            if then:
                then()
            return
        self._after_stop = then
        if self.state == "stopping":
            return
        self.poll.stop()
        self.set_state("stopping")
        self.append_log("Stopping: closing the browser and the API…")

        def work() -> None:
            server.stop()
            self.server_stopped.emit()  # queued to the UI thread

        threading.Thread(target=work, name="bridge-stop", daemon=True).start()

    def on_server_stopped(self) -> None:
        self.server = None
        self.set_state("stopped")
        self.append_log("Stopped.")
        then, self._after_stop = self._after_stop, None
        if then:
            then()

    # ---- quit --------------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt name
        if self.installer is not None:
            answer = QMessageBox.question(
                self, APP_NAME, "The browser is still downloading. Quit anyway?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            event.accept()
            return
        if self.server is not None:
            event.ignore()
            self.stop_server(then=QApplication.quit)
            return
        event.accept()


def main() -> None:
    QApplication.setApplicationName(APP_NAME)
    QApplication.setOrganizationName(APP_NAME)
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.png"))))
    # Linux: lets the desktop match the window to ai-studio-bridge.desktop (dock icon).
    QGuiApplication.setDesktopFileName("ai-studio-bridge")
    app.setQuitOnLastWindowClosed(True)

    handler = QtLogHandler()
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # Keep library noise out of the panel.
    for noisy in ("uvicorn.access", "httpx", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    window = MainWindow(handler)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
