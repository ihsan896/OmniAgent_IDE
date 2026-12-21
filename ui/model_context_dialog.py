"""Quick live editor dialog for active model's Context Window (max_ctx), Temperature, Model Memory & System Prompt."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.i18n import t
from core.model_registry import ModelRegistry
from ui.theme_manager import configure_dialog_window, get_active_theme

CONTEXT_PRESETS = (
    ("8K", 8192),
    ("16K", 16384),
    ("32K", 32768),
    ("64K", 65536),
    ("128K", 131072),
    ("256K", 262144),
    ("1M", 1048576),
)


class ModelContextDialog(QDialog):
    """Live per-model configuration dialog for max_ctx, temperature, model_memory & custom_system_prompt."""

    model_config_updated = Signal(dict)

    def __init__(
        self,
        registry: ModelRegistry,
        entry: Dict[str, Any],
        *,
        prompt_preview_fn: Optional[Callable[[Dict[str, Any]], str]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.registry = registry
        self.entry = dict(entry)
        self._prompt_preview_fn = prompt_preview_fn
        self.theme = get_active_theme()
        self.preset_buttons: Dict[str, QPushButton] = {}

        self.setWindowTitle(t("mcd_title"))
        self.resize(680, 560)
        configure_dialog_window(self, min_width=540, min_height=460)
        self._apply_theme()
        self._build_ui()

    def _apply_theme(self) -> None:
        p = self.theme
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {p['bg_main']};
                color: {p['text_primary']};
            }}
            QLabel {{
                color: {p['text_primary']};
            }}
            QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
                background-color: {p['bg_surface']};
                color: {p['text_strong']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                padding: 5px 8px;
            }}
            QPushButton {{
                background-color: {p['bg_button']};
                color: {p['text_strong']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                padding: 5px 10px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {p['bg_button_hover']};
                border-color: {p['assistant_color']};
            }}
            """
        )

    def _build_ui(self) -> None:
        p = self.theme
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        lbl_head = QLabel(
            t(
                "mcd_header",
                name=self.entry.get("display_name", ""),
                provider=str(self.entry.get("provider", "")).upper(),
                model_id=self.entry.get("model_id", ""),
            )
        )
        lbl_head.setWordWrap(True)
        lbl_head.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {p['assistant_color']};")
        layout.addWidget(lbl_head)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        self.spn_max_ctx = QSpinBox()
        self.spn_max_ctx.setRange(1024, 2_000_000)
        self.spn_max_ctx.setSingleStep(4096)
        self.spn_max_ctx.setValue(int(self.entry.get("max_ctx") or 16384))
        form.addRow(t("mm_lbl_max_ctx"), self.spn_max_ctx)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        for label, val in CONTEXT_PRESETS:
            btn = QPushButton(label)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {p['bg_button']}; color: {p['text_strong']}; "
                f"border: 1px solid {p['border']}; border-radius: 4px; padding: 3px 8px; font-size: 11px; }}"
                f"QPushButton:hover {{ background-color: {p['bg_button_hover']}; border-color: {p['assistant_color']}; }}"
            )
            btn.clicked.connect(lambda _checked=False, v=val: self.spn_max_ctx.setValue(v))
            self.preset_buttons[label] = btn
            preset_row.addWidget(btn)
        preset_row.addStretch()
        form.addRow(t("mcd_presets"), preset_row)

        self.spn_temperature = QDoubleSpinBox()
        self.spn_temperature.setRange(0.0, 2.0)
        self.spn_temperature.setSingleStep(0.05)
        self.spn_temperature.setDecimals(2)
        self.spn_temperature.setValue(float(self.entry.get("temperature", 0.3)))
        form.addRow(t("mm_lbl_temp"), self.spn_temperature)

        self.txt_model_memory = QPlainTextEdit()
        self.txt_model_memory.setPlaceholderText(t("add_key_ph_memory"))
        self.txt_model_memory.setPlainText(str(self.entry.get("model_memory") or ""))
        self.txt_model_memory.setMinimumHeight(90)
        form.addRow(t("lbl_model_memory"), self.txt_model_memory)

        self.txt_system_prompt = QPlainTextEdit()
        self.txt_system_prompt.setPlaceholderText(t("mm_ph_sys_prompt"))
        self.txt_system_prompt.setPlainText(str(self.entry.get("custom_system_prompt") or ""))
        self.txt_system_prompt.setMinimumHeight(75)
        form.addRow(t("mm_lbl_sys_prompt"), self.txt_system_prompt)

        layout.addLayout(form)

        # Collapsible read-only effective system prompt preview
        self.cb_show_prompt = QCheckBox(t("mcd_show_prompt"))
        self.cb_show_prompt.setChecked(False)
        self.cb_show_prompt.toggled.connect(self._toggle_prompt_preview)
        layout.addWidget(self.cb_show_prompt)

        self.txt_prompt_preview = QPlainTextEdit()
        self.txt_prompt_preview.setReadOnly(True)
        self.txt_prompt_preview.setVisible(False)
        self.txt_prompt_preview.setMinimumHeight(110)
        layout.addWidget(self.txt_prompt_preview)

        self.txt_model_memory.textChanged.connect(self._refresh_prompt_preview_if_visible)
        self.txt_system_prompt.textChanged.connect(self._refresh_prompt_preview_if_visible)
        self.spn_max_ctx.valueChanged.connect(self._refresh_prompt_preview_if_visible)

        footer = QHBoxLayout()
        footer.addStretch()
        self.btn_cancel = QPushButton(t("btn_cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_apply = QPushButton(t("mcd_btn_apply"))
        self.btn_apply.setStyleSheet(
            "QPushButton { background-color: #1B7A43; color: #FFFFFF; border: 1px solid #2E7D32; "
            "border-radius: 4px; padding: 6px 14px; font-weight: bold; }"
            "QPushButton:hover { background-color: #239B56; }"
        )
        self.btn_apply.clicked.connect(self._save_and_apply)
        footer.addWidget(self.btn_cancel)
        footer.addWidget(self.btn_apply)
        layout.addLayout(footer)

    def _draft_payload(self) -> Dict[str, Any]:
        return {
            "max_ctx": int(self.spn_max_ctx.value()),
            "temperature": round(float(self.spn_temperature.value()), 3),
            "model_memory": self.txt_model_memory.toPlainText().strip(),
            "custom_system_prompt": self.txt_system_prompt.toPlainText().strip(),
        }

    def _toggle_prompt_preview(self, visible: bool) -> None:
        self.txt_prompt_preview.setVisible(bool(visible))
        if visible:
            self._refresh_prompt_preview()

    def _refresh_prompt_preview_if_visible(self) -> None:
        if self.txt_prompt_preview.isVisible():
            self._refresh_prompt_preview()

    def _refresh_prompt_preview(self) -> None:
        if callable(self._prompt_preview_fn):
            try:
                draft = {**self.entry, **self._draft_payload()}
                self.txt_prompt_preview.setPlainText(str(self._prompt_preview_fn(draft) or ""))
                return
            except Exception as exc:
                self.txt_prompt_preview.setPlainText(f"(Preview unavailable: {exc})")
                return
        draft = self._draft_payload()
        parts = []
        if draft["custom_system_prompt"]:
            parts.append(f"[MODEL-SPECIFIC SYSTEM DIRECTIVE]\n{draft['custom_system_prompt']}")
        if draft["model_memory"]:
            parts.append(f"[PERSISTENT MODEL MEMORY]\n{draft['model_memory']}")
        self.txt_prompt_preview.setPlainText("\n\n".join(parts) or "(Default system prompt)")

    def _save_and_apply(self) -> None:
        updates = self._draft_payload()
        try:
            saved = self.registry.update_model(self.entry["id"], updates)
        except Exception as exc:
            QMessageBox.warning(self, t("mm_err_validation"), str(exc))
            return
        self.entry = dict(saved)
        self.model_config_updated.emit(saved)
        self.accept()
