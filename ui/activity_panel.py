"""Noise-free Activity Timeline panel (filters out raw streaming token deltas)."""

import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import t

STREAMING_DELTA_KINDS = frozenset({
    "token_delta",
    "stream_delta",
    "stream_chunk",
    "reasoning_delta",
    "text_delta",
    "thinking_delta",
})

MAX_ACTIVITY_EVENTS = 500


def should_record_activity(kind: str, message: str = "") -> bool:
    """Returns False for raw token streaming deltas and empty noise."""
    norm_kind = str(kind or "").strip().lower()
    if not norm_kind or norm_kind in STREAMING_DELTA_KINDS:
        return False
    if "stream_delta" in norm_kind or "token_delta" in norm_kind:
        return False
    return bool(str(message or "").strip())


def _categorize(kind: str) -> str:
    low = str(kind or "").strip().lower()
    if low in ("tool_call", "tool_result", "patch", "mcp"):
        return "tools"
    if low in ("checkpoint", "rollback", "diff"):
        return "checkpoints"
    if low in ("approval", "ask_user"):
        return "approvals"
    return "system"


class ActivityPanel(QWidget):
    """Structured timeline separating diagnostics, tools, checkpoints & approvals from chat."""

    rollback_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._events: List[Dict[str, Any]] = []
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

        bar = QHBoxLayout()
        self.filter_combo = QComboBox()
        bar.addWidget(self.filter_combo)
        bar.addStretch()

        self.btn_rollback = QPushButton()
        self.btn_rollback.clicked.connect(self.rollback_requested.emit)
        bar.addWidget(self.btn_rollback)

        self.btn_clear = QPushButton()
        self.btn_clear.clicked.connect(self.clear)
        bar.addWidget(self.btn_clear)
        layout.addLayout(bar)

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, stretch=1)

        self.lbl_empty = QLabel()
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setStyleSheet("color: #888888; font-style: italic;")
        layout.addWidget(self.lbl_empty)

        self.filter_combo.currentIndexChanged.connect(self._render_list)
        self.retranslate_ui()
        self._render_list()

    def retranslate_ui(self) -> None:
        current_data = self.filter_combo.currentData() or "all"
        self.filter_combo.blockSignals(True)
        self.filter_combo.clear()
        self.filter_combo.addItem(t("activity_filter_all"), "all")
        self.filter_combo.addItem(t("activity_filter_tools"), "tools")
        self.filter_combo.addItem(t("activity_filter_checkpoints"), "checkpoints")
        self.filter_combo.addItem(t("activity_filter_approvals"), "approvals")
        self.filter_combo.addItem(t("activity_filter_system"), "system")
        idx = self.filter_combo.findData(current_data)
        self.filter_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.filter_combo.blockSignals(False)

        self.lbl_hint.setText(t("activity_hint"))
        self.btn_rollback.setText(t("activity_rollback"))
        self.btn_clear.setText(t("activity_clear"))
        self.lbl_empty.setText(t("activity_empty"))

    def apply_personalization(self, settings: Dict[str, Any], theme: Dict[str, str]) -> None:
        self.lbl_hint.setStyleSheet(
            f"color: {theme.get('text_muted', '#888888')}; background-color: {theme.get('bg_surface', '#252526')}; "
            f"border: 1px solid {theme.get('border_subtle', '#333333')}; border-radius: 4px; "
            "padding: 5px 8px; font-size: 11px;"
        )
        self.lbl_empty.setStyleSheet(f"color: {theme.get('text_muted', '#888888')}; font-style: italic;")
        self.retranslate_ui()

    def record_event(self, kind: str, message: str, metadata: Optional[Dict[str, Any]] = None) -> bool:
        """Records an event if it passes noise filtering (rejects streaming deltas)."""
        if not should_record_activity(kind, message):
            return False
        evt = {
            "ts": time.strftime("%H:%M:%S"),
            "kind": str(kind).strip().lower(),
            "category": _categorize(kind),
            "message": str(message).strip(),
            "metadata": dict(metadata or {}),
        }
        self._events.append(evt)
        if len(self._events) > MAX_ACTIVITY_EVENTS:
            del self._events[:-MAX_ACTIVITY_EVENTS]
        self._render_list()
        return True

    def get_events(self) -> List[Dict[str, Any]]:
        return [dict(e) for e in self._events]

    def clear(self) -> None:
        self._events.clear()
        self._render_list()

    def _render_list(self) -> None:
        selected_cat = self.filter_combo.currentData() or "all"
        self.list_widget.clear()
        icons = {
            "tools": "🔧",
            "checkpoints": "💾",
            "approvals": "🛡️",
            "system": "⚙️",
        }
        for evt in self._events:
            if selected_cat != "all" and evt["category"] != selected_cat:
                continue
            icon = icons.get(evt["category"], "•")
            item = QListWidgetItem(f"[{evt['ts']}] {icon} [{evt['kind']}] {evt['message']}")
            item.setData(Qt.UserRole, evt)
            self.list_widget.addItem(item)
        if self.list_widget.count() > 0:
            self.list_widget.scrollToBottom()
            self.lbl_empty.hide()
        else:
            self.lbl_empty.show()
