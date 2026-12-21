"""Embedded Terminal / Output panel using interruptible execute_terminal."""

import threading
from typing import Any, Dict, Optional

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import t
from tools import execute_terminal
from ui.worker_utils import shutdown_worker


class _TerminalRunner(QThread):
    completed = Signal(object)

    def __init__(self, command: str, timeout: int = 60):
        super().__init__()
        self.command = command
        self.timeout = timeout
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        res = execute_terminal(
            self.command,
            timeout=self.timeout,
            shell=True,
            privileged=False,
            cancel_event=self._cancel_event,
        )
        self.completed.emit(res)


class TerminalPanel(QWidget):
    """Embedded collapsible Terminal / Output tab with quick commands & live Stop."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._worker: Optional[_TerminalRunner] = None
        self._blocked: bool = False
        self._init_ui()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.lbl_hint = QLabel()
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet(
            "color: #9AA4B2; background-color: rgba(128, 128, 128, 0.10); "
            "border: 1px solid rgba(128, 128, 128, 0.22); border-radius: 4px; "
            "padding: 5px 8px; font-size: 11px;"
        )
        layout.addWidget(self.lbl_hint)

        self.output_view = QPlainTextEdit()
        self.output_view.setReadOnly(True)
        self.output_view.setFont(QFont("Consolas", 11))
        self.output_view.setStyleSheet(
            "QPlainTextEdit {"
            "  background-color: #111317; color: #DCE3EA;"
            "  border: 1px solid #30363D; border-radius: 5px; padding: 6px;"
            "}"
        )
        layout.addWidget(self.output_view, stretch=1)

        row = QHBoxLayout()
        self.cmd_input = QLineEdit()
        self.cmd_input.returnPressed.connect(self.run_command)
        row.addWidget(self.cmd_input, stretch=1)

        self.btn_run = QPushButton()
        self.btn_run.clicked.connect(self.run_command)
        row.addWidget(self.btn_run)

        self.btn_stop = QPushButton()
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_command)
        row.addWidget(self.btn_stop)

        self.btn_clear = QPushButton()
        self.btn_clear.clicked.connect(self.output_view.clear)
        row.addWidget(self.btn_clear)
        layout.addLayout(row)

        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.lbl_hint.setText(t("terminal_hint"))
        self.cmd_input.setPlaceholderText(t("term_placeholder"))
        self.btn_run.setText(t("term_run"))
        self.btn_stop.setText(t("term_stop"))
        self.btn_clear.setText(t("term_clear"))

    def apply_personalization(self, settings: Dict[str, Any], theme: Dict[str, str]) -> None:
        self.lbl_hint.setStyleSheet(
            f"color: {theme.get('text_muted', '#888888')}; background-color: {theme.get('bg_surface', '#252526')}; "
            f"border: 1px solid {theme.get('border_subtle', '#333333')}; border-radius: 4px; "
            "padding: 5px 8px; font-size: 11px;"
        )
        self.retranslate_ui()

    def set_read_only_blocked(self, blocked: bool) -> None:
        self._blocked = bool(blocked)
        self.cmd_input.setEnabled(not self._blocked)
        self.btn_run.setEnabled(not self._blocked and self._worker is None)

    def append_command_result(self, result: Dict[str, Any]) -> None:
        cmd = str(result.get("command") or "")
        cwd = str(result.get("cwd") or "")
        rc = result.get("returncode")
        header = f"$ {cmd}" + (f"  [{cwd}]" if cwd else "") + (f"  (rc={rc})" if rc is not None else "")
        self.output_view.appendPlainText(header)
        stdout = str(result.get("stdout") or "").rstrip()
        stderr = str(result.get("stderr") or "").rstrip()
        err = str(result.get("error") or "").rstrip()
        if stdout:
            self.output_view.appendPlainText(stdout)
        if stderr:
            self.output_view.appendPlainText(f"[stderr]\n{stderr}")
        if err and err not in stderr:
            self.output_view.appendPlainText(f"[error] {err}")
        self.output_view.appendPlainText("")

    def run_command(self) -> None:
        if self._blocked:
            self.output_view.appendPlainText(f"[blocked] {t('term_blocked_ro')}")
            return
        cmd = self.cmd_input.text().strip()
        if not cmd or (self._worker is not None and self._worker.isRunning()):
            return
        self.cmd_input.clear()
        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)
        worker = _TerminalRunner(cmd)
        self._worker = worker
        worker.completed.connect(self._on_completed)
        worker.start()

    def _on_completed(self, result: object) -> None:
        if isinstance(result, dict):
            self.append_command_result(result)
        self._worker = None
        self.btn_stop.setEnabled(False)
        self.btn_run.setEnabled(not self._blocked)

    def stop_command(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()

    def shutdown(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            shutdown_worker(self._worker, wait_ms=400, signals=(self._worker.completed,))
            self._worker = None
