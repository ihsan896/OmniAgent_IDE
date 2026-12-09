"""
OmniAgent_IDE - Kişiselleştirme ve Ayarlar Penceresi (ui/settings_dialog.py)
Sürüm: 1.0
Tanım:
- Arayüzden '🎨 Ayarlar' (Ctrl+,) ile istenildiği an açılır.
- İsim, Dil (TR/EN), Tema Profili (4 profil) ve UI/Kod yazı tipi ayarlarını
  cache/settings.json dosyasına kaydedip yeniden başlatma gerektirmeden anında uygular.
"""

from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.factory_reset import factory_reset, reset_onboarding
from core.i18n import t
from core.settings import DEFAULT_SETTINGS, SettingsManager
from ui.theme_manager import build_app_qss, get_theme, list_theme_choices


class SettingsDialog(QDialog):
    """Canlı dil, tema, isim, yazı tipi ve Factory Reset / OOBE yönetim penceresi."""

    settings_updated = Signal(dict)
    reopen_oobe_requested = Signal()
    factory_reset_completed = Signal(dict)

    def __init__(self, settings_manager: SettingsManager, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.setModal(True)
        self.resize(580, 520)
        self._init_ui()
        self._load_values(self.settings_manager.get_all())
        self._refresh_texts_and_preview()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        self.lbl_header = QLabel()
        self.lbl_header.setStyleSheet("font-size: 16px; font-weight: bold;")
        layout.addWidget(self.lbl_header)

        self.lbl_subtitle = QLabel()
        self.lbl_subtitle.setWordWrap(True)
        layout.addWidget(self.lbl_subtitle)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(10)

        self.lbl_name = QLabel()
        self.inp_name = QLineEdit()
        self.inp_name.textChanged.connect(self._refresh_preview)
        form.addRow(self.lbl_name, self.inp_name)

        self.lbl_lang = QLabel()
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("English (EN)", "EN")
        self.cmb_lang.addItem("Türkçe (TR)", "TR")
        self.cmb_lang.currentIndexChanged.connect(self._refresh_texts_and_preview)
        form.addRow(self.lbl_lang, self.cmb_lang)

        self.lbl_theme = QLabel()
        self.cmb_theme = QComboBox()
        for theme_id, theme_name in list_theme_choices():
            self.cmb_theme.addItem(theme_name, theme_id)
        self.cmb_theme.currentIndexChanged.connect(self._refresh_preview)
        form.addRow(self.lbl_theme, self.cmb_theme)

        self.lbl_ui_font = QLabel()
        ui_row = QHBoxLayout()
        self.cmb_ui_font = QFontComboBox()
        self.cmb_ui_font.currentFontChanged.connect(self._refresh_preview)
        self.spn_ui_size = QSpinBox()
        self.spn_ui_size.setRange(9, 24)
        self.spn_ui_size.valueChanged.connect(self._refresh_preview)
        ui_row.addWidget(self.cmb_ui_font, 3)
        ui_row.addWidget(self.spn_ui_size, 1)
        form.addRow(self.lbl_ui_font, ui_row)

        self.lbl_code_font = QLabel()
        code_row = QHBoxLayout()
        self.cmb_code_font = QFontComboBox()
        self.cmb_code_font.setFontFilters(QFontComboBox.MonospacedFonts)
        self.cmb_code_font.currentFontChanged.connect(self._refresh_preview)
        self.spn_code_size = QSpinBox()
        self.spn_code_size.setRange(9, 24)
        self.spn_code_size.valueChanged.connect(self._refresh_preview)
        code_row.addWidget(self.cmb_code_font, 3)
        code_row.addWidget(self.spn_code_size, 1)
        form.addRow(self.lbl_code_font, code_row)

        layout.addLayout(form)

        self.lbl_preview = QLabel()
        self.lbl_preview.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.lbl_preview)

        self.preview_box = QPlainTextEdit()
        self.preview_box.setReadOnly(True)
        self.preview_box.setFixedHeight(95)
        layout.addWidget(self.preview_box)

        # Temiz Başlangıç (OOBE) & Fabrika Sıfırlaması Satırı
        reset_row = QHBoxLayout()
        self.btn_rerun_oobe = QPushButton()
        self.btn_rerun_oobe.clicked.connect(self._on_rerun_oobe_clicked)
        self.btn_factory_reset = QPushButton()
        self.btn_factory_reset.clicked.connect(self._on_factory_reset_clicked)
        reset_row.addWidget(self.btn_rerun_oobe)
        reset_row.addWidget(self.btn_factory_reset)
        reset_row.addStretch()
        layout.addLayout(reset_row)

        btn_row = QHBoxLayout()
        self.btn_reset = QPushButton()
        self.btn_reset.clicked.connect(self._on_reset_clicked)
        btn_row.addWidget(self.btn_reset)
        btn_row.addStretch()

        self.btn_cancel = QPushButton()
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton()
        self.btn_save.clicked.connect(self._on_save_clicked)
        btn_row.addWidget(self.btn_save)
        layout.addLayout(btn_row)

    def _load_values(self, data: Dict[str, Any]):
        self.inp_name.setText(data.get("user_name", ""))
        lang_idx = self.cmb_lang.findData(data.get("language", "EN"))
        self.cmb_lang.setCurrentIndex(lang_idx if lang_idx >= 0 else 0)
        theme_idx = self.cmb_theme.findData(data.get("theme", "dark_obsidian"))
        self.cmb_theme.setCurrentIndex(theme_idx if theme_idx >= 0 else 0)
        self.cmb_ui_font.setCurrentFont(QFont(data.get("ui_font_family", "Segoe UI")))
        self.spn_ui_size.setValue(int(data.get("ui_font_size", 13)))
        self.cmb_code_font.setCurrentFont(QFont(data.get("code_font_family", "Consolas")))
        self.spn_code_size.setValue(int(data.get("code_font_size", 12)))

    def _collect_payload(self) -> Dict[str, Any]:
        return {
            "user_name": self.inp_name.text().strip(),
            "language": self.cmb_lang.currentData() or "EN",
            "theme": self.cmb_theme.currentData() or "dark_obsidian",
            "ui_font_family": self.cmb_ui_font.currentFont().family(),
            "ui_font_size": self.spn_ui_size.value(),
            "code_font_family": self.cmb_code_font.currentFont().family(),
            "code_font_size": self.spn_code_size.value(),
            "onboarding_completed": True,
        }

    def _refresh_texts_and_preview(self):
        lang = self.cmb_lang.currentData() or "EN"
        self.setWindowTitle(t("settings_title", lang=lang))
        self.lbl_header.setText(t("settings_header", lang=lang))
        self.lbl_subtitle.setText(t("settings_subtitle", lang=lang))
        self.lbl_name.setText(t("lbl_user_name", lang=lang))
        self.inp_name.setPlaceholderText(t("ph_user_name", lang=lang))
        self.lbl_lang.setText(t("lbl_language", lang=lang))
        self.lbl_theme.setText(t("lbl_theme", lang=lang))
        self.lbl_ui_font.setText(t("lbl_ui_font", lang=lang))
        self.lbl_code_font.setText(t("lbl_code_font", lang=lang))
        self.lbl_preview.setText(t("lbl_preview", lang=lang))
        self.btn_rerun_oobe.setText(t("btn_rerun_oobe", lang=lang))
        self.btn_factory_reset.setText(t("btn_factory_reset", lang=lang))
        self.btn_reset.setText(t("btn_reset_defaults", lang=lang))
        self.btn_cancel.setText(t("btn_cancel", lang=lang))
        self.btn_save.setText(t("btn_save_apply", lang=lang))
        self._refresh_preview()

    def _refresh_preview(self):
        payload = self._collect_payload()
        theme = get_theme(payload["theme"])
        self.setStyleSheet(
            build_app_qss(payload["theme"], payload["ui_font_family"], payload["ui_font_size"])
        )
        self.lbl_header.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {theme['assistant_color']};")
        self.lbl_subtitle.setStyleSheet(f"color: {theme['text_muted']};")
        self.btn_save.setStyleSheet(
            f"QPushButton {{ background-color: {theme['accent']}; color: #FFFFFF; "
            f"border: none; border-radius: 5px; font-weight: bold; padding: 7px 16px; }}"
            f"QPushButton:hover {{ background-color: {theme['accent_hover']}; }}"
        )
        neutral_btn = (
            f"QPushButton {{ background-color: {theme['bg_button']}; color: {theme['text_strong']}; "
            f"border: 1px solid {theme['border']}; border-radius: 5px; padding: 6px 12px; }}"
            f"QPushButton:hover {{ background-color: {theme['bg_button_hover']}; }}"
        )
        self.btn_reset.setStyleSheet(neutral_btn)
        self.btn_cancel.setStyleSheet(neutral_btn)
        self.btn_rerun_oobe.setStyleSheet(neutral_btn)
        self.btn_factory_reset.setStyleSheet(
            "QPushButton { background-color: #8B2626; color: #FFFFFF; border: none; "
            "border-radius: 5px; padding: 6px 12px; font-weight: bold; }"
            "QPushButton:hover { background-color: #A83232; }"
        )

        safe_code_font = payload["code_font_family"].replace('"', "")
        self.preview_box.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {theme['bg_code']}; color: {theme['text_primary']}; "
            f"border: 1px solid {theme['border']}; border-radius: 5px; padding: 8px; "
            f"font-family: \"{safe_code_font}\", monospace; font-size: {payload['code_font_size']}px; }}"
        )
        user_disp = payload["user_name"] or t("user_default_name", lang=payload["language"])
        self.preview_box.setPlainText(
            f"# OmniAgent_İDE ({theme['name']}) — {user_disp}\n"
            f"def analyze_binary(pid: int, addr: str):\n"
            f"    return f'Inspecting {{pid}} @ {{addr}}'"
        )

    def _on_reset_clicked(self):
        defaults = dict(DEFAULT_SETTINGS)
        defaults["user_name"] = self.inp_name.text().strip()
        self._load_values(defaults)
        self._refresh_texts_and_preview()

    def _on_rerun_oobe_clicked(self):
        reset_onboarding(cache_dir=self.settings_manager.settings_path.parent)
        self.settings_manager.load()
        self.reopen_oobe_requested.emit()
        self.accept()

    def _on_factory_reset_clicked(self):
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
        self.factory_reset_completed.emit(res)
        self.reopen_oobe_requested.emit()
        self.accept()

    def _on_save_clicked(self):
        saved = self.settings_manager.update(self._collect_payload())
        self.settings_updated.emit(saved)
        self.accept()
