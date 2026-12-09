from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt, Signal

EXECUTION_MODE_STYLES = {
    "Turbo": (
        "QPushButton { background-color: #262626; color: #AAAAAA; border: 1px solid #3D3D3D; "
        "border-radius: 4px; padding: 3px 9px; font-size: 11px; font-weight: bold; }"
        "QPushButton:checked { background-color: #B71C1C; color: #FFFFFF; border-color: #E53935; }"
        "QPushButton:hover:!checked { background-color: #333333; color: #E0E0E0; }"
    ),
    "Full Ask": (
        "QPushButton { background-color: #262626; color: #AAAAAA; border: 1px solid #3D3D3D; "
        "border-radius: 4px; padding: 3px 9px; font-size: 11px; font-weight: bold; }"
        "QPushButton:checked { background-color: #0E639C; color: #FFFFFF; border-color: #3794FF; }"
        "QPushButton:hover:!checked { background-color: #333333; color: #E0E0E0; }"
    ),
    "Read-Only": (
        "QPushButton { background-color: #262626; color: #AAAAAA; border: 1px solid #3D3D3D; "
        "border-radius: 4px; padding: 3px 9px; font-size: 11px; font-weight: bold; }"
        "QPushButton:checked { background-color: #1B7A43; color: #FFFFFF; border-color: #4EC9B0; }"
        "QPushButton:hover:!checked { background-color: #333333; color: #E0E0E0; }"
    ),
}

EXECUTION_MODE_TOOLTIPS = {
    "Turbo": "Turbo — Fully autonomous execution: all tools run without confirmation.",
    "Full Ask": "Full Ask — Supervised execution: requests GUI approval before write, patch, terminal, and memory read.",
    "Read-Only": "Read-Only — Strict read-only mode: only inspection tools are available; writes and terminal are blocked.",
}


class EffortSlider(QWidget):
    effort_changed = Signal(str)
    execution_mode_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.levels = ["Low", "Medium", "High", "Max"]
        self.execution_modes = ["Turbo", "Full Ask", "Read-Only"]
        self._mode_buttons: dict[str, QPushButton] = {}
        self.init_ui()

    def init_ui(self):
        self.setStyleSheet("""
            QWidget {
                color: #CCCCCC;
            }
            QLabel {
                font-family: 'Segoe UI', Inter, sans-serif;
                font-size: 11px;
            }
            QSlider::groove:horizontal {
                border: 1px solid #444;
                height: 4px;
                background: #1E1E1E;
                margin: 2px 0;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #4EC9B0;
                border: 1px solid #333;
                width: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }
        """)
        
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 6, 10, 6)
        main_layout.setSpacing(6)

        # Satır 1 (Model & Eylem Çubuğu — dar ekranlarda taşmayı önlemek için ayrı satır)
        self.model_bar_layout = QHBoxLayout()
        self.model_bar_layout.setSpacing(6)

        # Satır 2 (Effort Slider + 3 Konumlu Yürütme Modu)
        self.top_layout = QHBoxLayout()
        self.top_layout.setSpacing(8)
        self.lbl_effort_text = QLabel("Effort: Medium")
        self.lbl_effort_text.setStyleSheet("font-weight: bold; color: #E0E0E0;")

        self.lbl_fast = QLabel("Faster")
        self.lbl_fast.setStyleSheet("color: #888;")
        self.lbl_smart = QLabel("Smarter")
        self.lbl_smart.setStyleSheet("color: #888;")

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setMinimum(0)
        self.slider.setMaximum(3)
        self.slider.setValue(1)  # Medium
        self.slider.setMinimumWidth(110)
        self.slider.setMaximumWidth(220)
        self.slider.setTickPosition(QSlider.TicksBelow)
        self.slider.setTickInterval(1)
        self.slider.valueChanged.connect(self.on_value_changed)

        # Antigravity tarzı 3 konumlu yürütme modu seçicisi (Turbo | Full Ask | Read-Only)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        mode_bar = QHBoxLayout()
        mode_bar.setSpacing(4)
        for mode_name in self.execution_modes:
            btn = QPushButton(mode_name)
            btn.setCheckable(True)
            btn.setStyleSheet(EXECUTION_MODE_STYLES[mode_name])
            btn.setToolTip(EXECUTION_MODE_TOOLTIPS[mode_name])
            if mode_name == "Turbo":
                btn.setChecked(True)
            self.mode_group.addButton(btn)
            self._mode_buttons[mode_name] = btn
            mode_bar.addWidget(btn)
        self.mode_group.buttonClicked.connect(self._on_mode_button_clicked)

        self.top_layout.addWidget(self.lbl_effort_text)
        self.top_layout.addSpacing(6)
        self.top_layout.addWidget(self.lbl_fast)
        self.top_layout.addWidget(self.slider, 1)
        self.top_layout.addWidget(self.lbl_smart)
        self.top_layout.addStretch()
        self.top_layout.addLayout(mode_bar)

        # Geriye dönük referans uyumluluğu için bottom_layout takma adı
        self.bottom_layout = self.model_bar_layout

        # Satır 3: Canlı Context Doluluk İlerleme Çubuğu + RAM / Hız Monitörü
        monitor_row = QHBoxLayout()
        monitor_row.setSpacing(8)

        self.ctx_progress = QProgressBar()
        self.ctx_progress.setRange(0, 100)
        self.ctx_progress.setValue(0)
        self.ctx_progress.setTextVisible(False)
        self.ctx_progress.setFixedHeight(6)
        self.ctx_progress.setMinimumWidth(90)
        self.ctx_progress.setMaximumWidth(180)
        self.ctx_progress.setStyleSheet(
            "QProgressBar { background-color: #252526; border: 1px solid #3C3C3C; border-radius: 3px; }"
            "QProgressBar::chunk { background-color: #4EC9B0; border-radius: 2px; }"
        )

        self._last_speed_text = ""
        self._monitor_theme = {"border": "#3C3C3C", "bg_surface": "#252526", "assistant_color": "#4EC9B0"}
        self.lbl_monitor = QLabel("RAM: N/A | Context: 0")
        self.lbl_monitor.setStyleSheet("font-size: 10px; color: #888;")

        monitor_row.addStretch()
        monitor_row.addWidget(self.ctx_progress)
        monitor_row.addWidget(self.lbl_monitor)
        monitor_row.addStretch()

        main_layout.addLayout(self.model_bar_layout)
        main_layout.addLayout(self.top_layout)
        main_layout.addLayout(monitor_row)

    def set_model_selector(
        self,
        lbl_model,
        combo_model,
        btn_manage=None,
        btn_add_key=None,
        btn_hw=None,
        btn_mcp=None,
        btn_settings=None,
    ):
        """Model seçici ve yönetim butonlarını dar ekranda taşmayan üst araç satırına yerleştirir."""
        lbl_model.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        combo_model.setMinimumWidth(145)
        combo_model.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if isinstance(combo_model, QComboBox):
            combo_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo_model.setMinimumContentsLength(14)

        self.model_bar_layout.addWidget(lbl_model)
        self.model_bar_layout.addWidget(combo_model, 1)
        for btn in (btn_add_key, btn_manage, btn_hw, btn_mcp, btn_settings):
            if btn is not None:
                btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
                self.model_bar_layout.addWidget(btn)

    def apply_personalization(self, settings: dict, theme: dict):
        """Dil, tema ve fontu canlı uygular; Turbo / Full Ask / Read-Only isimleri daima İngilizce kalır."""
        from core.i18n import t

        p = theme
        self._monitor_theme = dict(p)
        self.lbl_fast.setText(t("faster"))
        self.lbl_fast.setStyleSheet(f"color: {p['text_muted']};")
        self.lbl_smart.setText(t("smarter"))
        self.lbl_smart.setStyleSheet(f"color: {p['text_muted']};")
        self.lbl_effort_text.setStyleSheet(f"font-weight: bold; color: {p['text_strong']};")
        self.lbl_monitor.setStyleSheet(f"font-size: 10px; color: {p['text_muted']}; margin-top: 5px;")

        # Mod adları (Turbo, Full Ask, Read-Only) değiştirilmez; yalnızca tooltip çevrilir
        if "Turbo" in self._mode_buttons:
            self._mode_buttons["Turbo"].setToolTip(t("tooltip_turbo"))
        if "Full Ask" in self._mode_buttons:
            self._mode_buttons["Full Ask"].setToolTip(t("tooltip_full_ask"))
        if "Read-Only" in self._mode_buttons:
            self._mode_buttons["Read-Only"].setToolTip(t("tooltip_read_only"))

        self.setStyleSheet(f"""
            QWidget {{ color: {p['text_primary']}; }}
            QLabel {{ font-size: 11px; }}
            QSlider::groove:horizontal {{
                border: 1px solid {p['border']};
                height: 4px;
                background: {p['bg_surface']};
                margin: 2px 0;
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {p['assistant_color']};
                border: 1px solid {p['border']};
                width: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }}
        """)

    def _on_mode_button_clicked(self, button: QPushButton):
        mode_name = button.text()
        if mode_name in self._mode_buttons:
            self.execution_mode_changed.emit(mode_name)

    def current_execution_mode(self) -> str:
        for name, btn in self._mode_buttons.items():
            if btn.isChecked():
                return name
        return "Turbo"

    def sync_state(self, effort_level: str, execution_mode: str = "Turbo"):
        """Ajan durumunu (load_chat sonrası) sinyal tetiklemeden slider ve yürütme modu seçicisine yansıtır."""
        normalized = str(effort_level or "Medium").strip().capitalize()
        idx = self.levels.index(normalized) if normalized in self.levels else 1
        self.slider.blockSignals(True)
        self.slider.setValue(idx)
        self.slider.blockSignals(False)
        self.lbl_effort_text.setText(f"Effort: {self.levels[idx]}")

        # Geriye dönük bool gelirse Turbo/Full Ask'e çevir
        if isinstance(execution_mode, bool):
            target_mode = "Turbo" if execution_mode else "Full Ask"
        else:
            target_mode = execution_mode if execution_mode in self._mode_buttons else "Turbo"

        self.mode_group.blockSignals(True)
        for name, btn in self._mode_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(name == target_mode)
            btn.blockSignals(False)
        self.mode_group.blockSignals(False)

    def on_value_changed(self, value):
        level = self.levels[value]
        self.lbl_effort_text.setText(f"Effort: {level}")
        self.effort_changed.emit(level)

    def update_performance(self, elapsed_sec: float, tok_per_sec: float):
        """Son yanıt süresini ve tahmini üretim hızını (tok/s) canlı şeritte saklar."""
        if elapsed_sec > 0:
            self._last_speed_text = f"{elapsed_sec:.1f}s ({tok_per_sec:.0f} tok/s)"

    def update_monitor(self, ram: str, context: str, fill_pct: int | None = None):
        if fill_pct is not None:
            clamped = max(0, min(100, int(fill_pct)))
            self.ctx_progress.setValue(clamped)
            p = getattr(self, "_monitor_theme", {})
            bg = p.get("bg_surface", "#252526")
            bdr = p.get("border", "#3C3C3C")
            if clamped >= 90:
                chunk_col = "#FF6B6B"
            elif clamped >= 70:
                chunk_col = "#E5C07B"
            else:
                chunk_col = p.get("assistant_color", "#4EC9B0")
            self.ctx_progress.setStyleSheet(
                f"QProgressBar {{ background-color: {bg}; border: 1px solid {bdr}; border-radius: 3px; }}"
                f"QProgressBar::chunk {{ background-color: {chunk_col}; border-radius: 2px; }}"
            )
        suffix = f" | ⚡ {self._last_speed_text}" if self._last_speed_text else ""
        self.lbl_monitor.setText(f"RAM: {ram} | {context}{suffix}")
