"""Colored unified diff viewer & preview dialog (for Full Ask & Checkpoint rollback)."""

import difflib
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import t
from ui.theme_manager import configure_dialog_window


def build_unified_diff(old_text: str, new_text: str, file_label: str = "file") -> str:
    old_lines = str(old_text or "").splitlines(keepends=True)
    new_lines = str(new_text or "").splitlines(keepends=True)
    diff = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{file_label}",
            tofile=f"b/{file_label}",
        )
    )
    return "".join(diff)


class DiffHighlighter(QSyntaxHighlighter):
    """Colors unified diff headers, hunks, additions and deletions."""

    def __init__(self, document):
        super().__init__(document)
        self._fmt_add = QTextCharFormat()
        self._fmt_add.setForeground(QColor("#7CE38B"))
        self._fmt_add.setBackground(QColor("#16301D"))

        self._fmt_del = QTextCharFormat()
        self._fmt_del.setForeground(QColor("#FF938A"))
        self._fmt_del.setBackground(QColor("#36191A"))

        self._fmt_hunk = QTextCharFormat()
        self._fmt_hunk.setForeground(QColor("#C792EA"))
        self._fmt_hunk.setFontWeight(QFont.Bold)

        self._fmt_header = QTextCharFormat()
        self._fmt_header.setForeground(QColor("#56B6C2"))
        self._fmt_header.setFontWeight(QFont.Bold)

    def highlightBlock(self, text: str) -> None:
        if text.startswith("+++") or text.startswith("---"):
            self.setFormat(0, len(text), self._fmt_header)
        elif text.startswith("@@"):
            self.setFormat(0, len(text), self._fmt_hunk)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self._fmt_add)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self._fmt_del)


class DiffViewerWidget(QPlainTextEdit):
    """Read-only monospace widget rendering colored unified diffs."""

    def __init__(self, diff_text: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setFont(QFont("Consolas", 11))
        self.setStyleSheet(
            "QPlainTextEdit {"
            "  background-color: #141414; color: #D4D4D4;"
            "  border: 1px solid #3C3C3C; border-radius: 5px; padding: 6px;"
            "}"
        )
        self._highlighter = DiffHighlighter(self.document())
        self.set_diff_text(diff_text)

    def set_diff_text(self, diff_text: str) -> None:
        self.setPlainText(diff_text if diff_text.strip() else t("editor_no_diff"))


class DiffPreviewDialog(QDialog):
    """Modal unified diff preview dialog with optional conflict warning banner."""

    def __init__(
        self,
        title: str,
        diff_text: str,
        *,
        summary: str = "",
        confirm_label: Optional[str] = None,
        cancel_label: Optional[str] = None,
        warning_text: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(780, 520)
        self.setModal(True)
        configure_dialog_window(self, min_width=480, min_height=340)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        if summary:
            lbl_sum = QLabel(summary)
            lbl_sum.setWordWrap(True)
            lbl_sum.setStyleSheet("font-weight: bold; font-size: 13px;")
            layout.addWidget(lbl_sum)

        if warning_text:
            lbl_warn = QLabel(warning_text)
            lbl_warn.setWordWrap(True)
            lbl_warn.setStyleSheet(
                "background-color: #4A2E00; color: #FFD580; border: 1px solid #B57B00;"
                "border-radius: 4px; padding: 6px; font-weight: bold;"
            )
            layout.addWidget(lbl_warn)

        self.viewer = DiffViewerWidget(diff_text, parent=self)
        layout.addWidget(self.viewer, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()

        self.btn_cancel = QPushButton(cancel_label or t("diff_btn_cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_confirm = QPushButton(confirm_label or t("diff_btn_confirm"))
        self.btn_confirm.setStyleSheet(
            "QPushButton { background-color: #1B7A43; color: #FFFFFF; padding: 6px 14px; border-radius: 4px; font-weight: bold; }"
            "QPushButton:hover { background-color: #239653; }"
        )
        self.btn_confirm.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_confirm)

        layout.addLayout(btn_row)
        self.btn_cancel.setFocus(Qt.OtherFocusReason)
