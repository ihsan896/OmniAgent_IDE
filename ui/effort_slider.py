from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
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
from ui.theme_manager import get_active_theme

_EXECUTION_CHECKED_COLORS = {
    "Turbo": ("#B71C1C", "#E53935"),
    "Full Ask": ("#0E639C", "#3794FF"),
    "Read-Only": ("#1B7A43", "#4EC9B0"),
}


def _build_mode_button_qss(checked_bg: str, checked_border: str, theme: dict, pad_x: int = 9) -> str:
    return (
        f"QPushButton {{ background-color: {theme['bg_button']}; color: {theme['text_primary']}; "
        f"border: 1px solid {theme['border']}; border-radius: 4px; padding: 3px {pad_x}px; "
        f"font-size: 11px; font-weight: bold; }}"
        f"QPushButton:checked {{ background-color: {checked_bg}; color: #FFFFFF; border-color: {checked_border}; }}"
        f"QPushButton:hover:!checked {{ background-color: {theme['bg_button_hover']}; color: {theme['text_strong']}; }}"
    )


EXECUTION_MODE_STYLES = {
    name: _build_mode_button_qss(bg, bdr, get_active_theme(), pad_x=9)
    for name, (bg, bdr) in _EXECUTION_CHECKED_COLORS.items()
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
        self._dividers: list[QFrame] = []
        self.btn_delete_model: QPushButton | None = None
        self.init_ui()

    def init_ui(self):
        from core.i18n import t

        p_init = get_active_theme()
        self.setStyleSheet(f"""
            QWidget {{
                color: {p_init['text_primary']};
            }}
            QLabel {{
                font-family: 'Segoe UI', Inter, sans-serif;
                font-size: 11px;
            }}
            QSlider::groove:horizontal {{
                border: 1px solid {p_init['border']};
                height: 4px;
                background: {p_init['bg_surface']};
                margin: 2px 0;
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {p_init['assistant_color']};
                border: 1px solid {p_init['border']};
                width: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }}
        """)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 4, 10, 4)
        main_layout.setSpacing(4)

        # Row 1 (Model selector, direct memory/delete & simplified action bar)
        self.model_bar_layout = QHBoxLayout()
        self.model_bar_layout.setSpacing(5)

        # Row 2 (Effort Slider | Execution Modes: Turbo / Full Ask / Read-Only)
        self.top_layout = QHBoxLayout()
        self.top_layout.setSpacing(6)
        self.lbl_effort_text = QLabel(t("effort_label", level="Medium"))
        self.lbl_effort_text.setStyleSheet(f"font-weight: bold; color: {p_init['text_strong']};")

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setMinimum(0)
        self.slider.setMaximum(3)
        self.slider.setValue(1)  # Medium
        self.slider.setMinimumWidth(70)
        self.slider.setMaximumWidth(200)
        self.slider.setTickPosition(QSlider.TicksBelow)
        self.slider.setTickInterval(1)
        self.slider.valueChanged.connect(self.on_value_changed)

        div_mode = QFrame()
        div_mode.setFrameShape(QFrame.VLine)
        div_mode.setFrameShadow(QFrame.Plain)
        div_mode.setFixedWidth(1)
        div_mode.setFixedHeight(18)
        div_mode.setStyleSheet(f"background-color: {p_init['border_subtle']}; border: none;")
        self._dividers = [div_mode]

        # Antigravity-style 3-position execution mode selector (Turbo | Full Ask | Read-Only)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        mode_bar = QHBoxLayout()
        mode_bar.setSpacing(4)
        for mode_name in self.execution_modes:
            btn = QPushButton(mode_name)
            btn.setCheckable(True)
            btn.setStyleSheet(_build_mode_button_qss(*_EXECUTION_CHECKED_COLORS[mode_name], p_init, pad_x=10))
            btn.setToolTip(EXECUTION_MODE_TOOLTIPS[mode_name])
            if mode_name == "Turbo":
                btn.setChecked(True)
            self.mode_group.addButton(btn)
            self._mode_buttons[mode_name] = btn
            mode_bar.addWidget(btn)
        self.mode_group.buttonClicked.connect(self._on_mode_button_clicked)

        self.top_layout.addWidget(self.lbl_effort_text)
        self.top_layout.addSpacing(4)
        self.top_layout.addWidget(self.slider, 1)
        self.top_layout.addStretch()
        self.top_layout.addWidget(div_mode)
        self.top_layout.addSpacing(4)
        self.top_layout.addLayout(mode_bar)

        # Backwards-compatible alias
        self.bottom_layout = self.model_bar_layout

        # Row 3: Live Context fill bar + RAM / Speed monitor
        monitor_row = QHBoxLayout()
        monitor_row.setSpacing(8)

        self.ctx_progress = QProgressBar()
        self.ctx_progress.setRange(0, 100)
        self.ctx_progress.setValue(0)
        self.ctx_progress.setTextVisible(False)
        self.ctx_progress.setFixedHeight(6)
        self.ctx_progress.setMinimumWidth(60)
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
        btn_model_memory=None,
        btn_delete_model=None,
        btn_manage=None,
        btn_add_key=None,
        btn_tools=None,
        btn_hw=None,
        btn_mcp=None,
        btn_lang=None,
        btn_settings=None,
        btn_guide=None,
    ):
        """Places the active model selector, inline memory/delete buttons, and streamlined toolbar controls."""
        lbl_model.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        combo_model.setMinimumWidth(90)
        combo_model.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if isinstance(combo_model, QComboBox):
            combo_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo_model.setMinimumContentsLength(8)

        self.model_bar_layout.addWidget(lbl_model)
        self.model_bar_layout.addWidget(combo_model, 1)
        if btn_model_memory is not None:
            self.btn_model_memory = btn_model_memory
            btn_model_memory.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self.model_bar_layout.addWidget(btn_model_memory)
        if btn_delete_model is not None:
            self.btn_delete_model = btn_delete_model
            btn_delete_model.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self.model_bar_layout.addWidget(btn_delete_model)

        for btn in (btn_add_key, btn_manage, btn_tools, btn_hw, btn_mcp, btn_lang, btn_settings, btn_guide):
            if btn is not None:
                btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
                self.model_bar_layout.addWidget(btn)

    set_model_controls = set_model_selector

    def apply_personalization(self, settings: dict, theme: dict):
        """Applies language, theme, and font live; Turbo / Full Ask / Read-Only names always stay English."""
        from core.i18n import t

        p = theme
        self._monitor_theme = dict(p)
        current_level = self.levels[self.slider.value()] if 0 <= self.slider.value() < len(self.levels) else "Medium"
        self.lbl_effort_text.setText(t("effort_label", level=current_level))
        self.lbl_effort_text.setStyleSheet(f"font-weight: bold; color: {p['text_strong']};")
        self.lbl_monitor.setStyleSheet(f"font-size: 10px; color: {p['text_muted']}; margin-top: 2px;")
        for div in self._dividers:
            div.setStyleSheet(f"background-color: {p['border_subtle']}; border: none;")

        # Execution mode names (Turbo, Full Ask, Read-Only) always stay English
        for m_name, (c_bg, c_bdr) in _EXECUTION_CHECKED_COLORS.items():
            if m_name in self._mode_buttons:
                self._mode_buttons[m_name].setStyleSheet(_build_mode_button_qss(c_bg, c_bdr, p, pad_x=10))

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
        """Reflects agent state onto effort slider and execution mode buttons without firing signals."""
        from core.i18n import t

        normalized = str(effort_level or "Medium").strip().capitalize()
        idx = self.levels.index(normalized) if normalized in self.levels else 1
        self.slider.blockSignals(True)
        self.slider.setValue(idx)
        self.slider.blockSignals(False)
        self.lbl_effort_text.setText(t("effort_label", level=self.levels[idx]))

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
        from core.i18n import t

        level = self.levels[value]
        self.lbl_effort_text.setText(t("effort_label", level=level))
        self.effort_changed.emit(level)

    def update_performance(self, elapsed_sec: float, tok_per_sec: float):
        """Stores latest response elapsed time and estimated generation speed (tok/s)."""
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
