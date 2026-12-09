"""
OmniAgent_İDE - Hızlı Komut Paleti (ui/command_palette.py — Ctrl+P)
Sürüm: 1.0
Tanım:
- Antigravity / VS Code tarzı tek satırlık hızlı komut arama ve yürütme paleti.
- Model değiştirme, yürütme modu (Turbo / Full Ask / Read-Only), tema değişimi,
  + Add Key, MCP yönetimi, donanım önerici, workspace açma ve OOBE yeniden başlatma
  komutlarını klavyeden ayrılmadan anında yürütür.
"""

from typing import Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.i18n import t
from ui.theme_manager import get_theme


class CommandPaletteDialog(QDialog):
    """Ctrl+P ile açılan hızlı arama ve tek tuşla komut çalıştırma paleti."""

    def __init__(
        self,
        commands: List[Dict[str, object]],
        theme_id: str = "dark_obsidian",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._commands = list(commands or [])
        self._filtered: List[Dict[str, object]] = []
        self.theme = get_theme(theme_id)

        self.setWindowTitle(t("palette_title"))
        self.setModal(True)
        self.resize(580, 420)
        self._apply_styles()
        self._init_ui()
        self._filter_commands("")

    def _apply_styles(self):
        p = self.theme
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {p['bg_surface']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 8px;
            }}
            QLineEdit {{
                background-color: {p['bg_input']};
                color: {p['text_strong']};
                border: 1px solid {p['accent']};
                border-radius: 6px;
                padding: 10px 12px;
                font-size: 14px;
            }}
            QListWidget {{
                background-color: {p['bg_sidebar']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                outline: none;
            }}
            QListWidget::item {{
                padding: 8px 12px;
                border-radius: 4px;
            }}
            QListWidget::item:selected {{
                background-color: {p['accent']};
                color: #FFFFFF;
                font-weight: bold;
            }}
        """)

    def _init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        self.inp_query = QLineEdit()
        self.inp_query.setPlaceholderText(t("palette_placeholder"))
        self.inp_query.textChanged.connect(self._filter_commands)
        self.inp_query.returnPressed.connect(self._execute_selected)
        lay.addWidget(self.inp_query)

        self.list_cmds = QListWidget()
        self.list_cmds.itemActivated.connect(lambda _item: self._execute_selected())
        lay.addWidget(self.list_cmds, 1)

        self.inp_query.setFocus()

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        if key == Qt.Key_Down:
            if self.list_cmds.count() > 0:
                nxt = (self.list_cmds.currentRow() + 1) % self.list_cmds.count()
                self.list_cmds.setCurrentRow(nxt)
            return
        if key == Qt.Key_Up:
            if self.list_cmds.count() > 0:
                prv = (self.list_cmds.currentRow() - 1) % self.list_cmds.count()
                self.list_cmds.setCurrentRow(prv)
            return
        if key == Qt.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def _filter_commands(self, query: str):
        tokens = [tok for tok in str(query or "").strip().lower().split() if tok]
        self._filtered.clear()
        self.list_cmds.clear()

        for cmd in self._commands:
            label = str(cmd.get("label", ""))
            category = str(cmd.get("category", ""))
            keywords = str(cmd.get("keywords", ""))
            hay = f"{category} {label} {keywords}".lower()
            if all(tok in hay for tok in tokens):
                self._filtered.append(cmd)
                display = f"[{category}]  {label}" if category else label
                item = QListWidgetItem(display)
                self.list_cmds.addItem(item)

        if self.list_cmds.count() > 0:
            self.list_cmds.setCurrentRow(0)

    def _execute_selected(self):
        row = self.list_cmds.currentRow()
        if row < 0 or row >= len(self._filtered):
            return
        cmd = self._filtered[row]
        action: Optional[Callable] = cmd.get("action")  # type: ignore[assignment]
        self.accept()
        if callable(action):
            action()
