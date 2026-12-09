"""
OmniAgent_İDE - Full Ask Modu Araç Yürütme Onay Penceresi (ToolApprovalDialog)
Sürüm: 1.0
Tanım:
- Full Ask yürütme modunda mutasyon veya yüksek yetkili araçlar (write_file, patch_file,
  execute_terminal, read_memory) çalıştırılmadan önce ana GUI thread'inde açılır.
- Kullanıcıya araç adı, hedef/komut özeti ve tam parametre önizlemesi sunar.
- Pencere kapatılır veya Escape'e basılırsa güvenli varsayılan olarak Reddet (False) döner.
"""

import json
from typing import Any, Dict, Optional

from PySide6.QtCore import Qt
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


class ToolApprovalDialog(QDialog):
    """Full Ask modunda araç yürütme öncesi kullanıcı onay penceresi."""

    def __init__(
        self,
        tool_name: str,
        parameters: Dict[str, Any],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.tool_name = str(tool_name)
        self.parameters = dict(parameters or {})

        self.setWindowTitle(t("approval_title"))
        self.resize(620, 400)
        self.setModal(True)
        self.setStyleSheet("""
            QDialog { background-color: #1E1E1E; color: #D4D4D4; }
            QLabel { color: #D4D4D4; }
            QPlainTextEdit {
                background-color: #141414; color: #E6E6E6;
                border: 1px solid #3C3C3C; border-radius: 5px;
                font-family: 'Consolas', 'Fira Code', monospace; font-size: 12px;
                padding: 8px;
            }
            QPushButton {
                border-radius: 5px; padding: 8px 18px;
                font-weight: bold; font-size: 13px;
            }
        """)

        self._init_ui()

    def _build_preview(self) -> str:
        if self.tool_name == "execute_terminal":
            cmd = self.parameters.get("command", "")
            timeout = self.parameters.get("timeout", 30)
            return f"$ {cmd}\n\n[timeout={timeout}s]"
        if self.tool_name == "write_file":
            fp = self.parameters.get("file_path", "")
            content = str(self.parameters.get("content", ""))
            snippet = content[:3000] + ("\n... [kırpıldı]" if len(content) > 3000 else "")
            return f"Hedef Dosya: {fp}\nBoyut: {len(content)} karakter\n\n{snippet}"
        if self.tool_name == "patch_file":
            fp = self.parameters.get("file_path", "")
            old_t = str(self.parameters.get("old_text", ""))[:1200]
            new_t = str(self.parameters.get("new_text", ""))[:1200]
            return f"Hedef Dosya: {fp}\n\n--- ESKİ METİN ---\n{old_t}\n\n+++ YENİ METİN +++\n{new_t}"
        if self.tool_name == "read_memory":
            pid = self.parameters.get("pid", "")
            addr = self.parameters.get("address_hex", "")
            size = self.parameters.get("size", 64)
            return f"PID: {pid}\nAdres: {addr}\nBoyut: {size} bayt"
        return json.dumps(self.parameters, ensure_ascii=False, indent=2)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QLabel(t("approval_header", tool=self.tool_name))
        header.setStyleSheet("color: #4EC9B0; font-size: 14px; font-weight: bold;")
        layout.addWidget(header)

        subtitle = QLabel(t("approval_subtitle"))
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: #BBBBBB; font-size: 12px;")
        layout.addWidget(subtitle)

        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        preview.setPlainText(self._build_preview())
        layout.addWidget(preview, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()

        self.btn_reject = QPushButton(t("btn_reject"))
        self.btn_reject.setStyleSheet(
            "QPushButton { background-color: #8B2626; color: #FFFFFF; }"
            "QPushButton:hover { background-color: #A83232; }"
        )
        self.btn_reject.clicked.connect(self.reject)

        self.btn_allow = QPushButton(t("btn_allow"))
        self.btn_allow.setStyleSheet(
            "QPushButton { background-color: #1B7A43; color: #FFFFFF; }"
            "QPushButton:hover { background-color: #239653; }"
        )
        self.btn_allow.clicked.connect(self.accept)

        btn_row.addWidget(self.btn_reject)
        btn_row.addWidget(self.btn_allow)
        layout.addLayout(btn_row)

        # Güvenli varsayılan odak: Reddet
        self.btn_reject.setFocus(Qt.OtherFocusReason)
