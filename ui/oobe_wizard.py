"""
OmniAgent_İDE - Windows 11 Tarzı Tam Ekran 3 Adımlı İlk Açılış Sihirbazı (ui/oobe_wizard.py)
Sürüm: 2.0
Akış:
- Adım 1 ("Welcome"): İsim, Dil (English varsayılan / Türkçe), 4 Tema Kartı, UI & Kod Yazı Tipi.
- Adım 2 ("System information read..."): Arka planda RAM, CPU (AVX2/NEON), GPU ve VRAM taraması
  yaparken num_ctx, num_gpu ve num_thread değerlerini donanıma göre otomatik optimize eder.
- Adım 3 ("Choose Your AI Engine"): Cloud Models / Local Models (Ollama) / Both (Hybrid)
  seçim kartlarıyla + Add Key veya Donanım Bazlı Lokal Model Önerici'ye yönlendirir ("Skip for now" destekli).
"""

import os
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFontComboBox,
    QFormLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.catalog import CatalogManager
from core.hardware import HardwareProfile, detect_hardware
from core.i18n import t
from core.model_registry import ModelRegistry
from core.settings import SettingsManager
from ui.add_key_dialog import AddKeyDialog
from ui.hardware_recommender_dialog import HardwareRecommenderDialog
from ui.theme_manager import THEMES, build_app_qss, get_theme

_RETIRED_OOBE_WORKERS: List[QThread] = []


def _retire_oobe_worker(worker: Optional[QThread]) -> None:
    if worker is None:
        return
    try:
        worker.setParent(None)
    except Exception:
        pass
    if worker not in _RETIRED_OOBE_WORKERS:
        _RETIRED_OOBE_WORKERS.append(worker)

    def _cleanup(w=worker):
        if w in _RETIRED_OOBE_WORKERS:
            _RETIRED_OOBE_WORKERS.remove(w)
        try:
            w.deleteLater()
        except Exception:
            pass

    try:
        worker.finished.connect(_cleanup)
    except Exception:
        pass
    if not worker.isRunning():
        _cleanup()


def compute_auto_tuned_hardware(profile: HardwareProfile) -> Dict[str, Any]:
    """Donanım profiline göre en uygun yerel num_ctx, num_gpu ve num_thread parametrelerini hesaplar."""
    vram = float(profile.dedicated_vram_gb or 0.0)
    eff_gpu = float(profile.effective_gpu_mem_gb or 0.0)
    ram = float(profile.ram_total_gb or 8.0)
    phys = max(1, int(profile.cpu_physical_cores or 2))

    # Optimal num_ctx
    if vram >= 16.0 or (profile.is_unified_memory and eff_gpu >= 16.0):
        num_ctx = 32768
    elif vram >= 8.0 or ram >= 24.0:
        num_ctx = 16384
    elif ram >= 12.0:
        num_ctx = 8192
    else:
        num_ctx = 4096

    # Optimal num_gpu (-1 = tüm katmanlar GPU offload, 0 = yalnızca CPU)
    has_gpu = vram >= 3.0 or (profile.is_unified_memory and any(g.vendor == "Apple" for g in profile.gpus))
    num_gpu = -1 if has_gpu else 0

    # Optimal thread sayısı (sistem donmasını önlemek için fiziksel çekirdek sınırı)
    num_thread = min(max(phys, 2), 8)

    return {
        "num_ctx": num_ctx,
        "num_gpu": num_gpu,
        "num_thread": num_thread,
    }


class HardwareScanWorker(QThread):
    """OOBE Adım 2 sırasında donanımı arka planda tarar ve otomatik motor profilini hesaplar."""

    scanned = Signal(object, dict)

    def run(self):
        profile = detect_hardware()
        tuned = compute_auto_tuned_hardware(profile)
        self.scanned.emit(profile, tuned)


class OOBEWizard(QDialog):
    """Windows 11 estetiğinde yumuşak geçişli tam ekran 3 adımlı ilk açılış sihirbazı."""

    settings_saved = Signal(dict)

    def __init__(
        self,
        settings_manager: SettingsManager,
        model_registry: Optional[ModelRegistry] = None,
        catalog_manager: Optional[CatalogManager] = None,
        fullscreen: bool = True,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.model_registry = model_registry or ModelRegistry()
        self.catalog_manager = catalog_manager or CatalogManager()
        self._initial = settings_manager.get_all()
        self._selected_lang = str(self._initial.get("language", "EN") or "EN").upper()
        self._selected_theme = str(self._initial.get("theme", "dark_obsidian") or "dark_obsidian").lower()
        self._selected_ai_pref = str(self._initial.get("ai_preference", "hybrid") or "hybrid").lower()
        self._hw_profile: Optional[HardwareProfile] = None
        self._auto_tuned: Dict[str, Any] = dict(self._initial.get("auto_tuned_hardware") or {"num_ctx": 8192, "num_gpu": -1, "num_thread": 4})
        self._scan_worker: Optional[HardwareScanWorker] = None
        self._fade_anim: Optional[QPropertyAnimation] = None

        self.setWindowFlags(self.windowFlags() | Qt.Window)
        self.setModal(True)
        self.resize(960, 680)

        self._init_ui()
        self._load_initial_values()
        self._refresh_texts_and_theme()

        # Gerçek GUI ortamında tam ekran aç (offscreen testlerde pencere boyutunda kalır)
        is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
        if fullscreen and not is_offscreen:
            self.showFullScreen()

    def _init_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 24, 36, 24)
        outer.setSpacing(14)

        # Üst adım göstergesi + Tam Ekran / Pencere düğmesi
        top_bar = QHBoxLayout()
        self.step_labels: List[QLabel] = []
        for idx in range(3):
            lbl = QLabel()
            lbl.setAlignment(Qt.AlignCenter)
            self.step_labels.append(lbl)
            top_bar.addWidget(lbl)
            if idx < 2:
                sep = QLabel("•")
                sep.setStyleSheet("color: #666; font-size: 14px;")
                top_bar.addWidget(sep)
        top_bar.addStretch()

        self.btn_toggle_fs = QPushButton()
        self.btn_toggle_fs.setFlat(True)
        self.btn_toggle_fs.clicked.connect(self._toggle_fullscreen)
        top_bar.addWidget(self.btn_toggle_fs)
        outer.addLayout(top_bar)

        # Merkezi kart kapsayıcısı (geniş monitörlerde ortalı Windows 11 OOBE görünümü)
        center_row = QHBoxLayout()
        center_row.addStretch(1)

        self.card_frame = QFrame()
        self.card_frame.setObjectName("oobeCard")
        self.card_frame.setMinimumWidth(680)
        self.card_frame.setMaximumWidth(920)
        card_lay = QVBoxLayout(self.card_frame)
        card_lay.setContentsMargins(32, 28, 32, 24)
        card_lay.setSpacing(16)

        self.stack = QStackedWidget()
        self._opacity_effect = QGraphicsOpacityEffect(self.stack)
        self._opacity_effect.setOpacity(1.0)
        self.stack.setGraphicsEffect(self._opacity_effect)

        self.page_welcome = self._build_welcome_page()
        self.page_sysinfo = self._build_sysinfo_page()
        self.page_engine = self._build_engine_page()

        self.stack.addWidget(self.page_welcome)
        self.stack.addWidget(self.page_sysinfo)
        self.stack.addWidget(self.page_engine)
        card_lay.addWidget(self.stack, 1)

        # Alt gezinme satırı
        nav_row = QHBoxLayout()
        self.btn_back = QPushButton()
        self.btn_back.clicked.connect(self._go_back)
        self.btn_back.hide()
        nav_row.addWidget(self.btn_back)

        nav_row.addStretch()

        self.btn_skip = QPushButton()
        self.btn_skip.clicked.connect(self._finish_oobe)
        nav_row.addWidget(self.btn_skip)

        self.btn_next = QPushButton()
        self.btn_next.setMinimumWidth(150)
        self.btn_next.setMinimumHeight(38)
        self.btn_next.clicked.connect(self._go_next)
        nav_row.addWidget(self.btn_next)

        card_lay.addLayout(nav_row)

        center_row.addWidget(self.card_frame, 6)
        center_row.addStretch(1)
        outer.addLayout(center_row, 1)

    # ──────────────────────────────────────────
    # ADIM 1: WELCOME (İsim, Dil EN/TR, 4 Tema Kartı, Fontlar)
    # ──────────────────────────────────────────
    def _build_welcome_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(14)

        self.lbl_welcome_title = QLabel()
        self.lbl_welcome_title.setStyleSheet("font-size: 32px; font-weight: bold;")
        lay.addWidget(self.lbl_welcome_title)

        self.lbl_welcome_sub = QLabel()
        self.lbl_welcome_sub.setWordWrap(True)
        self.lbl_welcome_sub.setStyleSheet("font-size: 13px;")
        lay.addWidget(self.lbl_welcome_sub)

        # Dil Seçici Hapları (English varsayılan / Türkçe)
        lang_row = QHBoxLayout()
        self.lbl_lang = QLabel()
        lang_row.addWidget(self.lbl_lang)
        self.lang_group = QButtonGroup(self)
        self.lang_group.setExclusive(True)
        self.btn_lang_en = QPushButton("🌐 English (Default)")
        self.btn_lang_en.setCheckable(True)
        self.btn_lang_tr = QPushButton("🇹🇷 Türkçe")
        self.btn_lang_tr.setCheckable(True)
        self.lang_group.addButton(self.btn_lang_en)
        self.lang_group.addButton(self.btn_lang_tr)
        self.btn_lang_en.clicked.connect(lambda: self._set_language("EN"))
        self.btn_lang_tr.clicked.connect(lambda: self._set_language("TR"))
        lang_row.addWidget(self.btn_lang_en)
        lang_row.addWidget(self.btn_lang_tr)
        lang_row.addStretch()
        lay.addLayout(lang_row)

        # İsim & Yazı Tipleri
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(10)

        self.lbl_name = QLabel()
        self.inp_name = QLineEdit()
        form.addRow(self.lbl_name, self.inp_name)

        self.lbl_ui_font = QLabel()
        ui_font_row = QHBoxLayout()
        self.cmb_ui_font = QFontComboBox()
        self.cmb_ui_font.currentFontChanged.connect(lambda _: self._refresh_texts_and_theme())
        self.spn_ui_size = QSpinBox()
        self.spn_ui_size.setRange(9, 24)
        self.spn_ui_size.valueChanged.connect(lambda _: self._refresh_texts_and_theme())
        ui_font_row.addWidget(self.cmb_ui_font, 3)
        ui_font_row.addWidget(self.spn_ui_size, 1)
        form.addRow(self.lbl_ui_font, ui_font_row)

        self.lbl_code_font = QLabel()
        code_font_row = QHBoxLayout()
        self.cmb_code_font = QFontComboBox()
        self.cmb_code_font.setFontFilters(QFontComboBox.MonospacedFonts)
        self.spn_code_size = QSpinBox()
        self.spn_code_size.setRange(9, 24)
        code_font_row.addWidget(self.cmb_code_font, 3)
        code_font_row.addWidget(self.spn_code_size, 1)
        form.addRow(self.lbl_code_font, code_font_row)
        lay.addLayout(form)

        # 4 Tema Profili Kartı
        self.lbl_theme = QLabel()
        self.lbl_theme.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.lbl_theme)

        theme_grid = QGridLayout()
        theme_grid.setSpacing(10)
        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)
        self._theme_buttons: Dict[str, QPushButton] = {}

        for idx, (tid, tdata) in enumerate(THEMES.items()):
            btn = QPushButton(f"●  {tdata['name']}")
            btn.setCheckable(True)
            btn.setMinimumHeight(48)
            btn.clicked.connect(lambda _c=False, k=tid: self._set_theme(k))
            self.theme_group.addButton(btn)
            self._theme_buttons[tid] = btn
            theme_grid.addWidget(btn, idx // 2, idx % 2)
        lay.addLayout(theme_grid)
        lay.addStretch()
        return page

    # ──────────────────────────────────────────
    # ADIM 2: SYSTEM INFORMATION READ...
    # ──────────────────────────────────────────
    def _build_sysinfo_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(16)

        self.lbl_sys_title = QLabel()
        self.lbl_sys_title.setStyleSheet("font-size: 26px; font-weight: bold;")
        lay.addWidget(self.lbl_sys_title)

        self.sys_progress = QProgressBar()
        self.sys_progress.setRange(0, 0)  # Tarama sürerken canlı hareketli çubuk
        self.sys_progress.setFixedHeight(8)
        self.sys_progress.setTextVisible(False)
        lay.addWidget(self.sys_progress)

        self.lbl_sys_status = QLabel()
        self.lbl_sys_status.setWordWrap(True)
        lay.addWidget(self.lbl_sys_status)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.card_ram = self._make_info_card("RAM", "Scanning...")
        self.card_cpu = self._make_info_card("CPU / SIMD", "Scanning...")
        self.card_gpu = self._make_info_card("GPU / VRAM", "Scanning...")
        self.card_tuning = self._make_info_card("Auto-Tuned Engine", "Calculating...")

        grid.addWidget(self.card_ram, 0, 0)
        grid.addWidget(self.card_cpu, 0, 1)
        grid.addWidget(self.card_gpu, 1, 0)
        grid.addWidget(self.card_tuning, 1, 1)
        lay.addLayout(grid)
        lay.addStretch()
        return page

    def _make_info_card(self, title: str, value: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("hwMetricCard")
        flay = QVBoxLayout(frame)
        flay.setContentsMargins(14, 12, 14, 12)
        lbl_t = QLabel(title)
        lbl_t.setStyleSheet("font-size: 11px; font-weight: bold; opacity: 0.75;")
        lbl_v = QLabel(value)
        lbl_v.setObjectName("metricValue")
        lbl_v.setWordWrap(True)
        lbl_v.setStyleSheet("font-size: 14px; font-weight: bold;")
        flay.addWidget(lbl_t)
        flay.addWidget(lbl_v)
        return frame

    def _set_card_value(self, card: QFrame, text: str):
        lbl = card.findChild(QLabel, "metricValue")
        if lbl is not None:
            lbl.setText(text)

    # ──────────────────────────────────────────
    # ADIM 3: CHOOSE YOUR AI ENGINE (Cloud / Local / Both Hybrid)
    # ──────────────────────────────────────────
    def _build_engine_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(14)

        self.lbl_engine_title = QLabel()
        self.lbl_engine_title.setStyleSheet("font-size: 26px; font-weight: bold;")
        lay.addWidget(self.lbl_engine_title)

        self.lbl_engine_sub = QLabel()
        self.lbl_engine_sub.setWordWrap(True)
        lay.addWidget(self.lbl_engine_sub)

        self.engine_group = QButtonGroup(self)
        self.engine_group.setExclusive(True)
        self._engine_buttons: Dict[str, QPushButton] = {}

        for key in ("cloud", "local", "hybrid"):
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setMinimumHeight(84)
            btn.clicked.connect(lambda _c=False, k=key: self._on_engine_card_clicked(k))
            self.engine_group.addButton(btn)
            self._engine_buttons[key] = btn
            lay.addWidget(btn)

        self.lbl_engine_feedback = QLabel("")
        self.lbl_engine_feedback.setWordWrap(True)
        lay.addWidget(self.lbl_engine_feedback)
        lay.addStretch()
        return page

    # ──────────────────────────────────────────
    # DURUM, ANİMASYON VE GEZİNME
    # ──────────────────────────────────────────
    def _load_initial_values(self):
        self.inp_name.setText(str(self._initial.get("user_name", "")))
        self.btn_lang_en.setChecked(self._selected_lang == "EN")
        self.btn_lang_tr.setChecked(self._selected_lang == "TR")
        self.cmb_ui_font.setCurrentFont(QFont(self._initial.get("ui_font_family", "Segoe UI")))
        self.spn_ui_size.setValue(int(self._initial.get("ui_font_size", 13)))
        self.cmb_code_font.setCurrentFont(QFont(self._initial.get("code_font_family", "Consolas")))
        self.spn_code_size.setValue(int(self._initial.get("code_font_size", 12)))
        if self._selected_theme in self._theme_buttons:
            self._theme_buttons[self._selected_theme].setChecked(True)
        if self._selected_ai_pref in self._engine_buttons:
            self._engine_buttons[self._selected_ai_pref].setChecked(True)

    def _set_language(self, lang: str):
        self._selected_lang = lang
        self.btn_lang_en.setChecked(lang == "EN")
        self.btn_lang_tr.setChecked(lang == "TR")
        self._refresh_texts_and_theme()

    def _set_theme(self, theme_id: str):
        self._selected_theme = theme_id
        for k, b in self._theme_buttons.items():
            b.setChecked(k == theme_id)
        self._refresh_texts_and_theme()

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _refresh_texts_and_theme(self):
        lang = self._selected_lang
        theme = get_theme(self._selected_theme)
        ui_font = self.cmb_ui_font.currentFont().family()
        ui_size = self.spn_ui_size.value()

        self.setWindowTitle(t("onboarding_title", lang=lang))
        self.step_labels[0].setText(t("oobe_step_1", lang=lang))
        self.step_labels[1].setText(t("oobe_step_2", lang=lang))
        self.step_labels[2].setText(t("oobe_step_3", lang=lang))
        self.btn_toggle_fs.setText(t("oobe_toggle_fs", lang=lang))

        self.lbl_welcome_title.setText(t("oobe_welcome_title", lang=lang))
        self.lbl_welcome_sub.setText(t("oobe_welcome_sub", lang=lang))
        self.lbl_lang.setText(t("lbl_language", lang=lang))
        self.lbl_name.setText(t("lbl_user_name", lang=lang))
        self.inp_name.setPlaceholderText(t("ph_user_name", lang=lang))
        self.lbl_ui_font.setText(t("lbl_ui_font", lang=lang))
        self.lbl_code_font.setText(t("lbl_code_font", lang=lang))
        self.lbl_theme.setText(t("lbl_theme", lang=lang))

        self.lbl_sys_title.setText(t("oobe_sys_title", lang=lang))
        if self._hw_profile is not None:
            self.lbl_sys_status.setText(t("oobe_sys_done", lang=lang))
        else:
            self.lbl_sys_status.setText(t("oobe_sys_title", lang=lang))

        self.lbl_engine_title.setText(t("oobe_engine_title", lang=lang))
        self.lbl_engine_sub.setText(t("oobe_engine_sub", lang=lang))
        self._engine_buttons["cloud"].setText(
            f"{t('oobe_card_cloud_title', lang=lang)}\n{t('oobe_card_cloud_desc', lang=lang)}"
        )
        self._engine_buttons["local"].setText(
            f"{t('oobe_card_local_title', lang=lang)}\n{t('oobe_card_local_desc', lang=lang)}"
        )
        self._engine_buttons["hybrid"].setText(
            f"{t('oobe_card_hybrid_title', lang=lang)}\n{t('oobe_card_hybrid_desc', lang=lang)}"
        )

        self.btn_back.setText(t("oobe_btn_back", lang=lang))
        self.btn_skip.setText(t("oobe_btn_skip", lang=lang))
        cur_idx = self.stack.currentIndex()
        self.btn_next.setText(t("oobe_btn_finish", lang=lang) if cur_idx == 2 else t("oobe_btn_next", lang=lang))

        base_qss = build_app_qss(self._selected_theme, ui_font, ui_size)
        self.setStyleSheet(base_qss + f"""
            QFrame#oobeCard {{
                background-color: {theme['bg_surface']};
                border: 1px solid {theme['border']};
                border-radius: 14px;
            }}
            QFrame#hwMetricCard {{
                background-color: {theme['bg_sidebar']};
                border: 1px solid {theme['border']};
                border-radius: 8px;
            }}
            QPushButton {{
                background-color: {theme['bg_button']};
                color: {theme['text_strong']};
                border: 1px solid {theme['border']};
                border-radius: 8px;
                padding: 8px 14px;
                font-weight: bold;
            }}
            QPushButton:hover {{ background-color: {theme['bg_button_hover']}; }}
            QPushButton:checked {{
                background-color: {theme['accent']};
                color: #FFFFFF;
                border: 2px solid {theme['assistant_color']};
            }}
            QProgressBar {{
                background-color: {theme['bg_sidebar']};
                border: 1px solid {theme['border']};
                border-radius: 4px;
            }}
            QProgressBar::chunk {{ background-color: {theme['accent']}; border-radius: 3px; }}
        """)

        # Tema kartlarına önizleme renk aksanı ver
        for tid, btn in self._theme_buttons.items():
            tp = THEMES[tid]
            border_col = theme["assistant_color"] if tid == self._selected_theme else tp["border"]
            border_w = 2 if tid == self._selected_theme else 1
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {tp['bg_main']}; color: {tp['text_strong']}; "
                f"border: {border_w}px solid {border_col}; border-radius: 8px; font-weight: bold; }}"
            )

        self.btn_next.setStyleSheet(
            f"QPushButton {{ background-color: {theme['accent']}; color: #FFFFFF; "
            f"border: none; border-radius: 8px; padding: 8px 20px; font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: {theme['accent_hover']}; }}"
        )
        self._update_step_pills()

    def _update_step_pills(self):
        cur = self.stack.currentIndex()
        theme = get_theme(self._selected_theme)
        for idx, lbl in enumerate(self.step_labels):
            if idx == cur:
                lbl.setStyleSheet(f"color: {theme['assistant_color']}; font-weight: bold; font-size: 13px;")
            elif idx < cur:
                lbl.setStyleSheet(f"color: {theme['text_strong']}; font-size: 12px;")
            else:
                lbl.setStyleSheet(f"color: {theme['text_muted']}; font-size: 12px;")

    def _transition_to_page(self, index: int):
        self.stack.setCurrentIndex(index)
        self.btn_back.setVisible(index > 0)
        self._refresh_texts_and_theme()

        # Yumuşak Windows 11 tarzı opaklık geçiş animasyonu
        anim = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        anim.setDuration(240)
        anim.setStartValue(0.25)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_anim = anim
        anim.start()

        if index == 1 and self._hw_profile is None:
            self._start_hardware_scan()

    def _start_hardware_scan(self):
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return
        self.sys_progress.setRange(0, 0)
        worker = HardwareScanWorker()
        self._scan_worker = worker
        worker.scanned.connect(self._on_hardware_scanned)
        worker.start()

    def _on_hardware_scanned(self, profile: HardwareProfile, tuned: Dict[str, Any]):
        self._hw_profile = profile
        self._auto_tuned = dict(tuned)
        self.sys_progress.setRange(0, 100)
        self.sys_progress.setValue(100)

        simd = ", ".join(
            flag for flag, ok in (("AVX2", profile.has_avx2), ("NEON", profile.has_neon)) if ok
        ) or "Standard"
        self._set_card_value(self.card_ram, f"{profile.ram_total_gb:.1f} GB Total ({profile.ram_available_gb:.1f} GB Free)")
        self._set_card_value(self.card_cpu, f"{profile.cpu_name}\n{profile.cpu_physical_cores}C / {profile.cpu_logical_cores}T ({simd})")
        self._set_card_value(self.card_gpu, profile.gpu_summary())
        self._set_card_value(
            self.card_tuning,
            t("oobe_sys_tuned", lang=self._selected_lang, ctx=tuned["num_ctx"], gpu=tuned["num_gpu"], thr=tuned["num_thread"]),
        )
        self.lbl_sys_status.setText(t("oobe_sys_done", lang=self._selected_lang))
        # Otomatik optimize edilen donanım profilini settings.json'a hemen işle
        self.settings_manager.update({"auto_tuned_hardware": tuned})

    def _on_engine_card_clicked(self, pref: str):
        self._selected_ai_pref = pref
        for k, btn in self._engine_buttons.items():
            btn.setChecked(k == pref)

        # Seçilen AI motoruna göre ilgili akıllı kurulum penceresini aç
        if pref in ("cloud", "hybrid"):
            dlg = AddKeyDialog(self.model_registry, theme_id=self._selected_theme, parent=self)
            dlg.exec()
        if pref in ("local", "hybrid"):
            hw_dlg = HardwareRecommenderDialog(
                catalog_manager=self.catalog_manager,
                registry=self.model_registry,
                theme_id=self._selected_theme,
                profile=self._hw_profile,
                parent=self,
            )
            hw_dlg.exec()

        self.lbl_engine_feedback.setText(f"✅ AI Engine preference set: {pref.upper()}")

    def _go_back(self):
        cur = self.stack.currentIndex()
        if cur > 0:
            self._transition_to_page(cur - 1)

    def _go_next(self):
        cur = self.stack.currentIndex()
        if cur < 2:
            self._transition_to_page(cur + 1)
        else:
            self._finish_oobe()

    def _collect_payload(self) -> Dict[str, Any]:
        return {
            "user_name": self.inp_name.text().strip(),
            "language": self._selected_lang,
            "theme": self._selected_theme,
            "ui_font_family": self.cmb_ui_font.currentFont().family(),
            "ui_font_size": self.spn_ui_size.value(),
            "code_font_family": self.cmb_code_font.currentFont().family(),
            "code_font_size": self.spn_code_size.value(),
            "ai_preference": self._selected_ai_pref,
            "auto_tuned_hardware": dict(self._auto_tuned),
        }

    def _finish_oobe(self):
        saved = self.settings_manager.complete_onboarding(self._collect_payload())
        self.settings_saved.emit(saved)
        self.accept()

    def closeEvent(self, event):
        if self._scan_worker is not None:
            sw = self._scan_worker
            self._scan_worker = None
            try:
                sw.scanned.disconnect(self._on_hardware_scanned)
            except Exception:
                pass
            if sw.isRunning():
                sw.wait(1000)
            if sw.isRunning():
                _retire_oobe_worker(sw)
            else:
                sw.deleteLater()
        super().closeEvent(event)
