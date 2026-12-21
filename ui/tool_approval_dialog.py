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
from pathlib import Path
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
from tools import get_workspace_dir
from ui.diff_preview_dialog import DiffViewerWidget, build_unified_diff
from ui.theme_manager import configure_dialog_window, get_active_theme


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
        configure_dialog_window(self, min_width=460, min_height=320)
        p = get_active_theme()
        self._theme = p
        self.setStyleSheet(f"""
            QDialog {{ background-color: {p['bg_main']}; color: {p['text_primary']}; }}
            QLabel {{ color: {p['text_primary']}; }}
            QPlainTextEdit {{
                background-color: {p['bg_surface']}; color: {p['text_strong']};
                border: 1px solid {p['border']}; border-radius: 5px;
                font-family: 'Consolas', 'Fira Code', monospace; font-size: 12px;
                padding: 8px;
            }}
            QPushButton {{
                border-radius: 5px; padding: 8px 18px;
                font-weight: bold; font-size: 13px;
            }}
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
            snippet = content[:3000] + (f"\n{t('approval_truncated')}" if len(content) > 3000 else "")
            return f"{t('approval_target_file')}: {fp}\n{t('approval_size')}: {len(content)} {t('approval_chars')}\n\n{snippet}"
        if self.tool_name == "patch_file":
            fp = self.parameters.get("file_path", "")
            old_t = str(self.parameters.get("old_text", ""))[:1200]
            new_t = str(self.parameters.get("new_text", ""))[:1200]
            return f"{t('approval_target_file')}: {fp}\n\n--- {t('approval_old_text')} ---\n{old_t}\n\n+++ {t('approval_new_text')} +++\n{new_t}"
        if self.tool_name == "read_memory":
            pid = self.parameters.get("pid", "")
            addr = self.parameters.get("address_hex", "")
            size = self.parameters.get("size", 64)
            return f"PID: {pid}\n{t('approval_addr')}: {addr}\n{t('approval_size')}: {size} {t('approval_bytes')}"
        return json.dumps(self.parameters, ensure_ascii=False, indent=2)

    def _build_diff_preview(self) -> Optional[str]:
        if self.tool_name not in ("write_file", "patch_file", "search_replace_file"):
            return None
        fp = str(self.parameters.get("file_path", "")).strip()
        if not fp:
            return None
        ws_root = get_workspace_dir()
        target = Path(fp).expanduser()
        if not target.is_absolute():
            target = ws_root / target

        existing = ""
        try:
            resolved = target.resolve(strict=False)
            resolved.relative_to(ws_root.resolve(strict=False))
            if resolved.exists() and resolved.is_file() and resolved.stat().st_size <= 500 * 1024:
                existing = resolved.read_text(encoding="utf-8", errors="replace")
        except Exception:
            existing = ""

        if self.tool_name == "write_file":
            new_content = str(self.parameters.get("content", ""))
            return build_unified_diff(existing, new_content, file_label=fp)

        if self.tool_name == "search_replace_file":
            from tools import parse_search_replace_blocks

            blocks = parse_search_replace_blocks(self.parameters.get("blocks", ""))
            if existing and blocks:
                working = existing
                for blk in blocks:
                    s_txt, r_txt = blk["search"], blk["replace"]
                    if s_txt and working.count(s_txt) == 1:
                        working = working.replace(s_txt, r_txt, 1)
                return build_unified_diff(existing, working, file_label=fp)
            return str(self.parameters.get("blocks", ""))

        old_t = str(self.parameters.get("old_text", ""))
        new_t = str(self.parameters.get("new_text", ""))
        if existing and old_t and existing.count(old_t) == 1:
            return build_unified_diff(existing, existing.replace(old_t, new_t, 1), file_label=fp)
        return build_unified_diff(old_t, new_t, file_label=fp)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        p = getattr(self, "_theme", get_active_theme())
        header = QLabel(t("approval_header", tool=self.tool_name))
        header.setStyleSheet(f"color: {p['assistant_color']}; font-size: 14px; font-weight: bold;")
        layout.addWidget(header)

        subtitle = QLabel(t("approval_subtitle"))
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet(f"color: {p['text_muted']}; font-size: 12px;")
        layout.addWidget(subtitle)

        diff_text = self._build_diff_preview()
        if diff_text is not None:
            preview = DiffViewerWidget(diff_text, parent=self)
        else:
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
