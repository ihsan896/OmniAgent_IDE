"""
OmniAgent_IDE — Categorized Live Settings Center (ui/settings_dialog.py)
- Spacious, resizable 3-tab settings center:
  1. Appearance & Language (Name, EN/TR, 4 Themes, UI/Code fonts & live preview)
  2. AI & Execution (Default Effort, Default Execution Mode, Engine Preference, Auto-Verify, Local HW Tuning)
  3. Shortcuts & System (Active Shortcuts, Isolated Storage Paths, OOBE & Factory Reset)
- Supports real-time live preview across the entire IDE without restarting, with clean rollback on Cancel.
"""

from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.factory_reset import factory_reset, reset_onboarding
from core.i18n import get_language, set_language, t
from core.paths import CACHE_DIR, DATA_ROOT, LOGS_DIR
from core.settings import DEFAULT_SETTINGS, SettingsManager
from ui.theme_manager import build_app_qss, configure_dialog_window, get_theme, list_theme_choices


class SettingsDialog(QDialog):
    """Spacious, categorized live settings center for OmniAgent_IDE."""

    settings_updated = Signal(dict)
    live_settings_changed = Signal(dict)
    reopen_oobe_requested = Signal()
    factory_reset_completed = Signal(dict)

    def __init__(self, settings_manager: SettingsManager, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        init_cfg = dict(self.settings_manager.get_all())
        runtime_lang = str(get_language() or "").strip().upper()
        if runtime_lang in ("EN", "TR"):
            init_cfg["language"] = runtime_lang
        else:
            set_language(str(init_cfg.get("language", "EN") or "EN"))
        self._initial_settings: Dict[str, Any] = init_cfg
        self._loading: bool = True
        self._saved: bool = False
        self.setModal(True)
        self.resize(840, 640)
        configure_dialog_window(self, min_width=640, min_height=480)
        self._init_ui()
        self._load_values(self._initial_settings)
        self._loading = False
        self._refresh_texts_and_preview(emit_live=False)

    @staticmethod
    def _configure_input_height(widget: QWidget, min_h: int = 34) -> None:
        widget.setMinimumHeight(min_h)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Header row with quick live EN/TR toggle
        hdr_row = QHBoxLayout()
        hdr_text_col = QVBoxLayout()
        hdr_text_col.setSpacing(2)
        self.lbl_header = QLabel()
        self.lbl_header.setStyleSheet("font-size: 17px; font-weight: bold;")
        self.lbl_subtitle = QLabel()
        self.lbl_subtitle.setWordWrap(True)
        hdr_text_col.addWidget(self.lbl_header)
        hdr_text_col.addWidget(self.lbl_subtitle)
        hdr_row.addLayout(hdr_text_col, 1)

        self.btn_quick_lang = QPushButton("🌐 EN / TR")
        self.btn_quick_lang.setMinimumHeight(34)
        self.btn_quick_lang.clicked.connect(self._toggle_language_quick)
        hdr_row.addWidget(self.btn_quick_lang, 0, Qt.AlignTop)
        root.addLayout(hdr_row)

        # Categorized 3-tab settings view
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_appearance_tab(), "")
        self.tabs.addTab(self._build_ai_execution_tab(), "")
        self.tabs.addTab(self._build_system_tab(), "")
        root.addWidget(self.tabs, 1)

        self.lbl_live_hint = QLabel()
        self.lbl_live_hint.setWordWrap(True)
        root.addWidget(self.lbl_live_hint)

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_reset = QPushButton()
        self.btn_reset.setMinimumHeight(34)
        self.btn_reset.clicked.connect(self._on_reset_clicked)
        btn_row.addWidget(self.btn_reset)
        btn_row.addStretch()

        self.btn_cancel = QPushButton()
        self.btn_cancel.setMinimumHeight(34)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton()
        self.btn_save.setMinimumHeight(34)
        self.btn_save.clicked.connect(self._on_save_clicked)
        btn_row.addWidget(self.btn_save)
        root.addLayout(btn_row)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(inner)
        return scroll

    def _build_appearance_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)

        self.lbl_name = QLabel()
        self.inp_name = QLineEdit()
        self._configure_input_height(self.inp_name)
        self.inp_name.textChanged.connect(self._on_field_changed)
        form.addRow(self.lbl_name, self.inp_name)

        self.lbl_lang = QLabel()
        self.cmb_lang = QComboBox()
        self._configure_input_height(self.cmb_lang)
        self.cmb_lang.addItem("English (EN)", "EN")
        self.cmb_lang.addItem("Türkçe (TR)", "TR")
        self.cmb_lang.currentIndexChanged.connect(self._on_language_combo_changed)
        form.addRow(self.lbl_lang, self.cmb_lang)

        self.lbl_theme = QLabel()
        self.cmb_theme = QComboBox()
        self._configure_input_height(self.cmb_theme)
        for theme_id, theme_name in list_theme_choices():
            self.cmb_theme.addItem(theme_name, theme_id)
        self.cmb_theme.currentIndexChanged.connect(self._on_field_changed)
        form.addRow(self.lbl_theme, self.cmb_theme)

        self.lbl_ui_font = QLabel()
        ui_row = QHBoxLayout()
        ui_row.setSpacing(8)
        self.cmb_ui_font = QFontComboBox()
        self._configure_input_height(self.cmb_ui_font)
        self.cmb_ui_font.currentFontChanged.connect(self._on_field_changed)
        self.spn_ui_size = QSpinBox()
        self._configure_input_height(self.spn_ui_size)
        self.spn_ui_size.setRange(9, 24)
        self.spn_ui_size.setSuffix(" px")
        self.spn_ui_size.valueChanged.connect(self._on_field_changed)
        ui_row.addWidget(self.cmb_ui_font, 3)
        ui_row.addWidget(self.spn_ui_size, 1)
        form.addRow(self.lbl_ui_font, ui_row)

        self.lbl_code_font = QLabel()
        code_row = QHBoxLayout()
        code_row.setSpacing(8)
        self.cmb_code_font = QFontComboBox()
        self._configure_input_height(self.cmb_code_font)
        self.cmb_code_font.setFontFilters(QFontComboBox.MonospacedFonts)
        self.cmb_code_font.currentFontChanged.connect(self._on_field_changed)
        self.spn_code_size = QSpinBox()
        self._configure_input_height(self.spn_code_size)
        self.spn_code_size.setRange(9, 24)
        self.spn_code_size.setSuffix(" px")
        self.spn_code_size.valueChanged.connect(self._on_field_changed)
        code_row.addWidget(self.cmb_code_font, 3)
        code_row.addWidget(self.spn_code_size, 1)
        form.addRow(self.lbl_code_font, code_row)

        layout.addLayout(form)

        self.lbl_preview = QLabel()
        self.lbl_preview.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.lbl_preview)

        self.preview_box = QPlainTextEdit()
        self.preview_box.setReadOnly(True)
        self.preview_box.setMinimumHeight(110)
        layout.addWidget(self.preview_box)
        layout.addStretch()
        return self._wrap_scroll(page)

    def _build_ai_execution_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)

        self.lbl_default_effort = QLabel()
        self.cmb_default_effort = QComboBox()
        self._configure_input_height(self.cmb_default_effort)
        for lvl in ("Low", "Medium", "High", "Max"):
            self.cmb_default_effort.addItem(lvl, lvl)
        self.cmb_default_effort.currentIndexChanged.connect(self._on_field_changed)
        form.addRow(self.lbl_default_effort, self.cmb_default_effort)

        self.lbl_default_mode = QLabel()
        self.cmb_default_mode = QComboBox()
        self._configure_input_height(self.cmb_default_mode)
        for mode_name in ("Turbo", "Full Ask", "Read-Only"):
            self.cmb_default_mode.addItem(mode_name, mode_name)
        self.cmb_default_mode.currentIndexChanged.connect(self._on_field_changed)
        form.addRow(self.lbl_default_mode, self.cmb_default_mode)

        self.lbl_ai_pref = QLabel()
        self.cmb_ai_pref = QComboBox()
        self._configure_input_height(self.cmb_ai_pref)
        self.cmb_ai_pref.addItem("", "hybrid")
        self.cmb_ai_pref.addItem("", "cloud")
        self.cmb_ai_pref.addItem("", "local")
        self.cmb_ai_pref.currentIndexChanged.connect(self._on_field_changed)
        form.addRow(self.lbl_ai_pref, self.cmb_ai_pref)

        layout.addLayout(form)

        self.chk_auto_verify = QCheckBox()
        self.chk_auto_verify.toggled.connect(self._on_field_changed)
        layout.addWidget(self.chk_auto_verify)

        self.grp_hw = QGroupBox()
        hw_form = QFormLayout(self.grp_hw)
        hw_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        hw_form.setHorizontalSpacing(14)
        hw_form.setVerticalSpacing(10)

        self.lbl_hw_ctx = QLabel()
        self.spn_hw_ctx = QSpinBox()
        self._configure_input_height(self.spn_hw_ctx)
        self.spn_hw_ctx.setRange(2048, 131072)
        self.spn_hw_ctx.setSingleStep(2048)
        self.spn_hw_ctx.valueChanged.connect(self._on_field_changed)
        hw_form.addRow(self.lbl_hw_ctx, self.spn_hw_ctx)

        self.lbl_hw_threads = QLabel()
        self.spn_hw_threads = QSpinBox()
        self._configure_input_height(self.spn_hw_threads)
        self.spn_hw_threads.setRange(1, 64)
        self.spn_hw_threads.valueChanged.connect(self._on_field_changed)
        hw_form.addRow(self.lbl_hw_threads, self.spn_hw_threads)

        self.lbl_hw_gpu = QLabel()
        self.spn_hw_gpu = QSpinBox()
        self._configure_input_height(self.spn_hw_gpu)
        self.spn_hw_gpu.setRange(-1, 256)
        self.spn_hw_gpu.valueChanged.connect(self._on_field_changed)
        hw_form.addRow(self.lbl_hw_gpu, self.spn_hw_gpu)

        layout.addWidget(self.grp_hw)
        layout.addStretch()
        return self._wrap_scroll(page)

    def _build_system_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        self.grp_shortcuts = QGroupBox()
        sc_layout = QVBoxLayout(self.grp_shortcuts)
        self.txt_shortcuts = QPlainTextEdit()
        self.txt_shortcuts.setReadOnly(True)
        self.txt_shortcuts.setMinimumHeight(145)
        sc_layout.addWidget(self.txt_shortcuts)
        layout.addWidget(self.grp_shortcuts)

        self.grp_paths = QGroupBox()
        p_layout = QVBoxLayout(self.grp_paths)
        self.lbl_paths_info = QLabel()
        self.lbl_paths_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_paths_info.setWordWrap(True)
        p_layout.addWidget(self.lbl_paths_info)
        layout.addWidget(self.grp_paths)

        self.grp_maint = QGroupBox()
        m_row = QHBoxLayout(self.grp_maint)
        m_row.setSpacing(10)
        self.btn_rerun_oobe = QPushButton()
        self.btn_rerun_oobe.setMinimumHeight(34)
        self.btn_rerun_oobe.clicked.connect(self._on_rerun_oobe_clicked)
        self.btn_factory_reset = QPushButton()
        self.btn_factory_reset.setMinimumHeight(34)
        self.btn_factory_reset.clicked.connect(self._on_factory_reset_clicked)
        m_row.addWidget(self.btn_rerun_oobe)
        m_row.addWidget(self.btn_factory_reset)
        m_row.addStretch()
        layout.addWidget(self.grp_maint)

        layout.addStretch()
        return self._wrap_scroll(page)

    def _load_values(self, data: Dict[str, Any]) -> None:
        self.inp_name.setText(str(data.get("user_name", "") or ""))
        lang_idx = self.cmb_lang.findData(data.get("language", "EN"))
        self.cmb_lang.setCurrentIndex(lang_idx if lang_idx >= 0 else 0)
        theme_idx = self.cmb_theme.findData(data.get("theme", "dark_obsidian"))
        self.cmb_theme.setCurrentIndex(theme_idx if theme_idx >= 0 else 0)
        self.cmb_ui_font.setCurrentFont(QFont(str(data.get("ui_font_family", "Segoe UI") or "Segoe UI")))
        self.spn_ui_size.setValue(int(data.get("ui_font_size", 13)))
        self.cmb_code_font.setCurrentFont(QFont(str(data.get("code_font_family", "Consolas") or "Consolas")))
        self.spn_code_size.setValue(int(data.get("code_font_size", 12)))

        eff_idx = self.cmb_default_effort.findData(data.get("default_effort", "Medium"))
        self.cmb_default_effort.setCurrentIndex(eff_idx if eff_idx >= 0 else 1)
        mode_idx = self.cmb_default_mode.findData(data.get("default_execution_mode", "Turbo"))
        self.cmb_default_mode.setCurrentIndex(mode_idx if mode_idx >= 0 else 0)
        pref_idx = self.cmb_ai_pref.findData(data.get("ai_preference", "hybrid"))
        self.cmb_ai_pref.setCurrentIndex(pref_idx if pref_idx >= 0 else 0)
        self.chk_auto_verify.setChecked(bool(data.get("auto_verify_enabled", False)))

        hw = data.get("auto_tuned_hardware") if isinstance(data.get("auto_tuned_hardware"), dict) else {}
        self.spn_hw_ctx.setValue(int(hw.get("num_ctx", 8192)))
        self.spn_hw_threads.setValue(int(hw.get("num_thread", 4)))
        self.spn_hw_gpu.setValue(int(hw.get("num_gpu", -1)))

    def _collect_payload(self) -> Dict[str, Any]:
        return {
            "user_name": self.inp_name.text().strip(),
            "language": self.cmb_lang.currentData() or "EN",
            "theme": self.cmb_theme.currentData() or "dark_obsidian",
            "ui_font_family": self.cmb_ui_font.currentFont().family(),
            "ui_font_size": self.spn_ui_size.value(),
            "code_font_family": self.cmb_code_font.currentFont().family(),
            "code_font_size": self.spn_code_size.value(),
            "default_effort": self.cmb_default_effort.currentData() or "Medium",
            "default_execution_mode": self.cmb_default_mode.currentData() or "Turbo",
            "ai_preference": self.cmb_ai_pref.currentData() or "hybrid",
            "auto_verify_enabled": bool(self.chk_auto_verify.isChecked()),
            "auto_tuned_hardware": {
                "num_ctx": int(self.spn_hw_ctx.value()),
                "num_thread": int(self.spn_hw_threads.value()),
                "num_gpu": int(self.spn_hw_gpu.value()),
            },
            "onboarding_completed": True,
        }

    def _toggle_language_quick(self) -> None:
        cur = self.cmb_lang.currentData() or "EN"
        nxt = "TR" if cur == "EN" else "EN"
        idx = self.cmb_lang.findData(nxt)
        if idx >= 0:
            self.cmb_lang.setCurrentIndex(idx)

    def _on_language_combo_changed(self) -> None:
        if self._loading:
            return
        lang = self.cmb_lang.currentData() or "EN"
        set_language(lang)
        self._refresh_texts_and_preview(emit_live=True)

    def _on_field_changed(self, *_args) -> None:
        if self._loading:
            return
        self._refresh_preview(emit_live=True)

    def _refresh_texts_and_preview(self, *, emit_live: bool = False) -> None:
        lang = self.cmb_lang.currentData() or "EN"
        self.setWindowTitle(t("settings_title", lang=lang))
        self.lbl_header.setText(t("settings_header", lang=lang))
        self.lbl_subtitle.setText(t("settings_subtitle", lang=lang))
        self.btn_quick_lang.setText(f"🌐 {lang} ⇄ {'TR' if lang == 'EN' else 'EN'}")
        self.btn_quick_lang.setToolTip(t("btn_lang_toggle_tooltip", lang=lang))

        self.tabs.setTabText(0, t("settings_tab_appearance", lang=lang))
        self.tabs.setTabText(1, t("settings_tab_ai", lang=lang))
        self.tabs.setTabText(2, t("settings_tab_system", lang=lang))

        self.lbl_name.setText(t("lbl_user_name", lang=lang))
        self.inp_name.setPlaceholderText(t("ph_user_name", lang=lang))
        self.lbl_lang.setText(t("lbl_language", lang=lang))
        self.lbl_theme.setText(t("lbl_theme", lang=lang))
        self.lbl_ui_font.setText(t("lbl_ui_font", lang=lang))
        self.lbl_code_font.setText(t("lbl_code_font", lang=lang))
        self.lbl_preview.setText(t("lbl_preview", lang=lang))

        self.lbl_default_effort.setText(t("settings_lbl_default_effort", lang=lang))
        self.lbl_default_mode.setText(t("settings_lbl_default_mode", lang=lang))
        self.lbl_ai_pref.setText(t("settings_lbl_ai_pref", lang=lang))
        self.cmb_ai_pref.setItemText(0, t("settings_ai_pref_hybrid", lang=lang))
        self.cmb_ai_pref.setItemText(1, t("settings_ai_pref_cloud", lang=lang))
        self.cmb_ai_pref.setItemText(2, t("settings_ai_pref_local", lang=lang))
        self.chk_auto_verify.setText(t("settings_chk_auto_verify", lang=lang))

        self.grp_hw.setTitle(t("settings_hw_group", lang=lang))
        self.lbl_hw_ctx.setText(t("settings_lbl_hw_ctx", lang=lang))
        self.lbl_hw_threads.setText(t("settings_lbl_hw_threads", lang=lang))
        self.lbl_hw_gpu.setText(t("settings_lbl_hw_gpu", lang=lang))

        self.grp_shortcuts.setTitle(t("settings_shortcuts_title", lang=lang))
        if lang == "TR":
            self.txt_shortcuts.setPlainText(
                "F1            — Kullanım Rehberi\n"
                "Ctrl+P        — Komut Paleti\n"
                "Ctrl+Shift+K  — + Add Key (Otomatik Sağlayıcı Algılama)\n"
                "Ctrl+E        — Aktif Model Bellek, Context & Prompt Düzenleyici\n"
                "Ctrl+M        — Modeller & API Yöneticisi\n"
                "Ctrl+H        — Donanıma Uygun Yerel Model Önerici\n"
                "Ctrl+K        — Evrensel MCP Sunucu Yöneticisi\n"
                "Ctrl+,        — Ayarlar Merkezi\n"
                "Ctrl+W / J / U / B — Web Araştırması / Rev-Eng / OCR / GitHub"
            )
        else:
            self.txt_shortcuts.setPlainText(
                "F1            — User Guide\n"
                "Ctrl+P        — Command Palette\n"
                "Ctrl+Shift+K  — + Add Key (Auto Provider Detection)\n"
                "Ctrl+E        — Active Model Memory, Context & Prompt Editor\n"
                "Ctrl+M        — Models & API Manager\n"
                "Ctrl+H        — Hardware-Aware Local Model Recommender\n"
                "Ctrl+K        — Universal MCP Server Manager\n"
                "Ctrl+,        — Settings Center\n"
                "Ctrl+W / J / U / B — Web Research / Rev-Eng / OCR / GitHub"
            )

        self.grp_paths.setTitle(t("settings_paths_title", lang=lang))
        self.lbl_paths_info.setText(
            f"DATA_ROOT: {DATA_ROOT}\n"
            f"CACHE_DIR: {CACHE_DIR}\n"
            f"LOGS_DIR:  {LOGS_DIR}"
        )
        self.grp_maint.setTitle(t("settings_maintenance_title", lang=lang))
        self.btn_rerun_oobe.setText(t("btn_rerun_oobe", lang=lang))
        self.btn_factory_reset.setText(t("btn_factory_reset", lang=lang))

        self.lbl_live_hint.setText(t("settings_live_hint", lang=lang))
        self.btn_reset.setText(t("btn_reset_defaults", lang=lang))
        self.btn_cancel.setText(t("btn_cancel", lang=lang))
        self.btn_save.setText(t("btn_save_apply", lang=lang))
        self._refresh_preview(emit_live=emit_live)

    def _refresh_preview(self, *, emit_live: bool = False) -> None:
        payload = self._collect_payload()
        theme = get_theme(payload["theme"])
        self.setStyleSheet(
            build_app_qss(payload["theme"], payload["ui_font_family"], payload["ui_font_size"])
        )
        self.lbl_header.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {theme['assistant_color']};")
        self.lbl_subtitle.setStyleSheet(f"color: {theme['text_muted']};")
        self.lbl_live_hint.setStyleSheet(f"color: {theme['text_muted']}; font-size: 11px; font-style: italic;")

        self.btn_save.setStyleSheet(
            f"QPushButton {{ background-color: {theme['accent']}; color: #FFFFFF; "
            f"border: none; border-radius: 5px; font-weight: bold; padding: 7px 18px; }}"
            f"QPushButton:hover {{ background-color: {theme['accent_hover']}; }}"
        )
        neutral_btn = (
            f"QPushButton {{ background-color: {theme['bg_button']}; color: {theme['text_strong']}; "
            f"border: 1px solid {theme['border']}; border-radius: 5px; padding: 6px 14px; font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: {theme['bg_button_hover']}; }}"
        )
        self.btn_quick_lang.setStyleSheet(neutral_btn)
        self.btn_reset.setStyleSheet(neutral_btn)
        self.btn_cancel.setStyleSheet(neutral_btn)
        self.btn_rerun_oobe.setStyleSheet(neutral_btn)
        self.btn_factory_reset.setStyleSheet(
            "QPushButton { background-color: #8B2626; color: #FFFFFF; border: none; "
            "border-radius: 5px; padding: 6px 14px; font-weight: bold; }"
            "QPushButton:hover { background-color: #A83232; }"
        )

        safe_code_font = payload["code_font_family"].replace('"', "")
        code_qss = (
            f"QPlainTextEdit {{ background-color: {theme['bg_code']}; color: {theme['text_primary']}; "
            f"border: 1px solid {theme['border']}; border-radius: 5px; padding: 8px; "
            f"font-family: \"{safe_code_font}\", monospace; font-size: {payload['code_font_size']}px; }}"
        )
        self.preview_box.setStyleSheet(code_qss)
        self.txt_shortcuts.setStyleSheet(code_qss)

        user_disp = payload["user_name"] or t("user_default_name", lang=payload["language"])
        self.preview_box.setPlainText(
            f"# OmniAgent_IDE ({theme['name']}) — {user_disp}\n"
            f"# Mode: {payload['default_execution_mode']} | Effort: {payload['default_effort']}\n"
            f"def analyze_binary(pid: int, addr: str):\n"
            f"    return f'Inspecting {{pid}} @ {{addr}}'"
        )
        if emit_live and not self._loading:
            self.live_settings_changed.emit(payload)

    def _on_reset_clicked(self) -> None:
        defaults = dict(DEFAULT_SETTINGS)
        defaults["user_name"] = self.inp_name.text().strip()
        self._loading = True
        self._load_values(defaults)
        self._loading = False
        self._refresh_texts_and_preview(emit_live=True)

    def _on_rerun_oobe_clicked(self) -> None:
        reset_onboarding(cache_dir=self.settings_manager.settings_path.parent)
        self.settings_manager.load()
        self._saved = True
        self.reopen_oobe_requested.emit()
        self.accept()

    def _on_factory_reset_clicked(self) -> None:
        lang = self.cmb_lang.currentData() or "EN"
        reply = QMessageBox.question(
            self,
            t("btn_factory_reset", lang=lang),
            t("factory_reset_confirm", lang=lang),
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.Yes,
        )
        if reply == QMessageBox.Cancel:
            return
        backup = reply == QMessageBox.Yes
        res = factory_reset(cache_dir=self.settings_manager.settings_path.parent, backup_keys=backup)
        self.settings_manager.load()
        self._saved = True
        self.factory_reset_completed.emit(res)
        self.reopen_oobe_requested.emit()
        self.accept()

    def _on_save_clicked(self) -> None:
        saved = self.settings_manager.update(self._collect_payload())
        set_language(str(saved.get("language", "EN") or "EN"))
        self._saved = True
        self.settings_updated.emit(saved)
        self.accept()

    def reject(self) -> None:
        if not self._saved:
            set_language(str(self._initial_settings.get("language", "EN") or "EN"))
            self.live_settings_changed.emit(dict(self._initial_settings))
        super().reject()
