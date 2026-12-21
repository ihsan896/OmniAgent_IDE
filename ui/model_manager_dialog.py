"""
OmniAgent_İDE - Dinamik Model ve API Anahtarı Yönetim Penceresi (ModelManagerDialog)
Sürüm: 1.1
Özellikler:
- cache/models.json üzerinde sınırsız model ekleme, düzenleme, silme ve varsayılana dönme.
- Sağlayıcı türleri: Ollama, OpenAI-Uyumlu, Gemini, OpenRouter, Groq, DeepSeek.
- cache/keys.json üzerinde API anahtarlarını (standart + özel isimli) şifre maskeli yönetim ve anlık reload.
"""

from typing import Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.catalog import CatalogManager
from core.i18n import t
from core.model_registry import (
    DEFAULT_PROVIDER_BASE_URLS,
    DEFAULT_PROVIDER_KEY_NAMES,
    ModelRegistry,
    PROVIDER_LABELS,
    STANDARD_API_KEY_NAMES,
    SUPPORTED_PROVIDERS,
)
from ui.add_key_dialog import AddKeyDialog
from ui.hardware_recommender_dialog import CatalogSyncWorker
from ui.theme_manager import configure_dialog_window, get_theme
from ui.worker_utils import shutdown_worker


class ModelManagerDialog(QDialog):
    """Dinamik model ekleme/düzenleme, API anahtarları ve 2025–2026 Katalog yönetim penceresi."""

    models_updated = Signal()
    keys_updated = Signal()

    def __init__(
        self,
        registry: ModelRegistry,
        catalog_manager: Optional[CatalogManager] = None,
        theme_id: str = "dark_obsidian",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.registry = registry
        self.catalog_manager = catalog_manager or CatalogManager()
        self.theme = get_theme(theme_id)
        self._editing_id: Optional[str] = None
        self._key_inputs: Dict[str, QLineEdit] = {}
        self._catalog_rows: list[dict] = []
        self._catalog_sync_worker: Optional[CatalogSyncWorker] = None

        self.setWindowTitle(t("mm_title"))
        self.resize(940, 620)
        configure_dialog_window(self, min_width=600, min_height=420)
        p = self.theme
        self.setStyleSheet(f"""
            QDialog {{ background-color: {p['bg_main']}; color: {p['text_primary']}; }}
            QTabWidget::pane {{ border: 1px solid {p['border']}; background-color: {p['bg_main']}; }}
            QTabBar::tab {{
                background-color: {p['bg_surface']}; color: {p['text_primary']};
                padding: 8px 18px; border: 1px solid {p['border']}; border-bottom: none;
            }}
            QTabBar::tab:selected {{ background-color: {p['accent']}; color: #FFFFFF; font-weight: bold; }}
            QListWidget {{
                background-color: {p['bg_sidebar']}; color: {p['text_primary']};
                border: 1px solid {p['border']}; border-radius: 4px;
            }}
            QListWidget::item {{ padding: 7px 8px; border-radius: 4px; }}
            QListWidget::item:selected {{ background-color: {p['accent']}; color: #FFFFFF; }}
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
                background-color: {p['bg_surface']}; color: {p['text_strong']};
                border: 1px solid {p['border']}; border-radius: 4px; padding: 5px 8px;
            }}
            QPushButton {{
                background-color: {p['bg_button']}; color: {p['text_strong']};
                border: 1px solid {p['border']}; border-radius: 4px; padding: 6px 12px;
            }}
            QPushButton:hover {{ background-color: {p['bg_button_hover']}; }}
            QLabel {{ color: {p['text_primary']}; }}
        """)

        self._init_ui()
        self._load_models_list()
        self._load_keys_form()
        self._refresh_catalog_list()

    def _init_ui(self):
        root_layout = QVBoxLayout(self)

        self.tabs = QTabWidget()
        self.tab_models = self._build_models_tab()
        self.tab_keys = self._build_keys_tab()
        self.tab_catalog = self._build_catalog_tab()
        self.tabs.addTab(self.tab_models, t("mm_tab_models"))
        self.tabs.addTab(self.tab_keys, t("mm_tab_keys"))
        self.tabs.addTab(self.tab_catalog, t("catalog_tab"))
        root_layout.addWidget(self.tabs)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_close = QPushButton(t("hw_close"))
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_close)
        root_layout.addLayout(footer)

    # ──────────────────────────────────────────
    # SEKME 1: MODEL YÖNETİMİ
    # ──────────────────────────────────────────
    def _build_models_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        splitter = QSplitter(Qt.Horizontal)

        # Sol: Model listesi + Yeni/Sil/Varsayılan butonları
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 6, 0)

        lbl_list = QLabel(t("mm_registered_models"))
        lbl_list.setStyleSheet("font-weight: bold;")
        left_layout.addWidget(lbl_list)

        self.list_models = QListWidget()
        self.list_models.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list_models.currentItemChanged.connect(self._on_model_selected)
        left_layout.addWidget(self.list_models)

        left_btns = QHBoxLayout()
        self.btn_new_model = QPushButton(t("mm_new_model"))
        self.btn_new_model.setStyleSheet("background-color: #0E639C; color: #FFFFFF; font-weight: bold;")
        self.btn_new_model.clicked.connect(self._prepare_new_model)

        self.btn_delete_model = QPushButton(t("mm_delete_selected"))
        self.btn_delete_model.setStyleSheet("background-color: #8B2626; color: #FFFFFF;")
        self.btn_delete_model.clicked.connect(self._delete_selected_model)

        left_btns.addWidget(self.btn_new_model)
        left_btns.addWidget(self.btn_delete_model)
        left_layout.addLayout(left_btns)

        self.btn_prune_ghosts = QPushButton(t("btn_prune_ghosts"))
        self.btn_prune_ghosts.setStyleSheet("background-color: #8C5E14; color: #FFFFFF; font-weight: bold;")
        self.btn_prune_ghosts.clicked.connect(self._prune_ghost_models)
        left_layout.addWidget(self.btn_prune_ghosts)

        self.btn_add_key_quick = QPushButton(t("btn_add_key"))
        self.btn_add_key_quick.setStyleSheet("background-color: #1B7A43; color: #FFFFFF; font-weight: bold;")
        self.btn_add_key_quick.clicked.connect(self._open_add_key_dialog)
        left_layout.addWidget(self.btn_add_key_quick)

        self.btn_reset_defaults = QPushButton(t("mm_reset_defaults"))
        self.btn_reset_defaults.clicked.connect(self._reset_default_models)
        left_layout.addWidget(self.btn_reset_defaults)

        splitter.addWidget(left)

        # Sağ: Model yapılandırma formu
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)

        self.lbl_form_mode = QLabel(t("mm_form_new"))
        self.lbl_form_mode.setStyleSheet("font-weight: bold; color: #4EC9B0; font-size: 13px;")
        right_layout.addWidget(self.lbl_form_mode)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        self.inp_display_name = QLineEdit()
        self.inp_display_name.setPlaceholderText(t("mm_ph_display_name"))
        form.addRow(t("mm_lbl_display_name"), self.inp_display_name)

        self.cmb_provider = QComboBox()
        for prov in SUPPORTED_PROVIDERS:
            self.cmb_provider.addItem(PROVIDER_LABELS.get(prov, prov), prov)
        self.cmb_provider.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow(t("mm_lbl_provider"), self.cmb_provider)

        self.inp_model_id = QLineEdit()
        self.inp_model_id.setPlaceholderText(t("mm_ph_model_id"))
        form.addRow(t("mm_lbl_model_id"), self.inp_model_id)

        self.inp_base_url = QLineEdit()
        self.inp_base_url.setPlaceholderText(t("mm_ph_base_url"))
        form.addRow(t("mm_lbl_base_url"), self.inp_base_url)

        self.inp_key_name = QLineEdit()
        self.inp_key_name.setPlaceholderText(t("mm_ph_key_name"))
        form.addRow(t("mm_lbl_key_name"), self.inp_key_name)

        self.spn_max_ctx = QSpinBox()
        self.spn_max_ctx.setRange(1024, 2_000_000)
        self.spn_max_ctx.setSingleStep(1024)
        self.spn_max_ctx.setValue(16384)
        form.addRow(t("mm_lbl_max_ctx"), self.spn_max_ctx)

        self.spn_temperature = QDoubleSpinBox()
        self.spn_temperature.setRange(0.0, 2.0)
        self.spn_temperature.setSingleStep(0.05)
        self.spn_temperature.setDecimals(2)
        self.spn_temperature.setValue(0.30)
        form.addRow(t("mm_lbl_temp"), self.spn_temperature)

        self.txt_system_prompt = QPlainTextEdit()
        self.txt_system_prompt.setPlaceholderText(t("mm_ph_sys_prompt"))
        self.txt_system_prompt.setFixedHeight(75)
        form.addRow(t("mm_lbl_sys_prompt"), self.txt_system_prompt)

        self.txt_model_memory = QPlainTextEdit()
        self.txt_model_memory.setPlaceholderText(t("add_key_ph_memory"))
        self.txt_model_memory.setFixedHeight(85)
        form.addRow(t("lbl_model_memory"), self.txt_model_memory)

        right_layout.addLayout(form)

        save_row = QHBoxLayout()
        save_row.addStretch()
        self.btn_save_model = QPushButton(t("mm_btn_save_model"))
        self.btn_save_model.setStyleSheet("background-color: #1B7A43; color: #FFFFFF; font-weight: bold;")
        self.btn_save_model.clicked.connect(self._save_model_form)
        save_row.addWidget(self.btn_save_model)
        right_layout.addLayout(save_row)
        right_layout.addStretch()

        splitter.addWidget(right)
        splitter.setSizes([330, 520])
        layout.addWidget(splitter)

        self._on_provider_changed()
        return widget

    def _on_provider_changed(self):
        prov = self.cmb_provider.currentData() or "ollama"
        default_url = DEFAULT_PROVIDER_BASE_URLS.get(prov, "")
        default_key = DEFAULT_PROVIDER_KEY_NAMES.get(prov, "")
        if prov == "openai_compatible":
            self.inp_base_url.setPlaceholderText(t("mm_ph_base_url_req", url=default_url))
        elif default_url:
            self.inp_base_url.setPlaceholderText(t("mm_ph_base_url_def", url=default_url))
        else:
            self.inp_base_url.setPlaceholderText(t("mm_ph_base_url_none"))

        if default_key:
            self.inp_key_name.setPlaceholderText(t("mm_ph_key_name_def", key_name=default_key))
        else:
            self.inp_key_name.setPlaceholderText(t("mm_ph_key_name_none"))

    def _load_models_list(self, select_id: Optional[str] = None):
        self.list_models.blockSignals(True)
        self.list_models.clear()
        models = self.registry.list_models()
        selected_row = -1
        for idx, m in enumerate(models):
            item = QListWidgetItem(f"[{m['provider'].upper()}] {m['display_name']}")
            item.setData(Qt.UserRole, m["id"])
            self.list_models.addItem(item)
            if select_id and m["id"] == select_id:
                selected_row = idx
        self.list_models.blockSignals(False)

        if selected_row >= 0:
            self.list_models.setCurrentRow(selected_row)
        elif self.list_models.count() > 0:
            self.list_models.setCurrentRow(0)
        else:
            self._prepare_new_model()

    def _on_model_selected(self, current: Optional[QListWidgetItem], _prev=None):
        if current is None:
            return
        entry_id = current.data(Qt.UserRole)
        entry = self.registry.get_model(entry_id)
        if not entry:
            return
        self._editing_id = entry["id"]
        self.lbl_form_mode.setText(t("mm_form_edit", name=entry["display_name"]))
        self.inp_display_name.setText(entry["display_name"])

        prov_idx = self.cmb_provider.findData(entry["provider"])
        self.cmb_provider.setCurrentIndex(prov_idx if prov_idx >= 0 else 0)

        self.inp_model_id.setText(entry["model_id"])
        self.inp_base_url.setText(entry["base_url"])
        self.inp_key_name.setText(entry["api_key_name"])
        self.spn_max_ctx.setValue(int(entry["max_ctx"]))
        self.spn_temperature.setValue(float(entry["temperature"]))
        self.txt_system_prompt.setPlainText(entry["custom_system_prompt"])
        self.txt_model_memory.setPlainText(entry.get("model_memory", ""))

    def _prepare_new_model(self):
        self._editing_id = None
        self.list_models.clearSelection()
        self.lbl_form_mode.setText(t("mm_form_new"))
        self.inp_display_name.clear()
        self.cmb_provider.setCurrentIndex(0)
        self.inp_model_id.clear()
        self.inp_base_url.clear()
        self.inp_key_name.clear()
        self.spn_max_ctx.setValue(16384)
        self.spn_temperature.setValue(0.30)
        self.txt_system_prompt.clear()
        self.txt_model_memory.clear()
        self.inp_display_name.setFocus()

    def _save_model_form(self):
        payload = {
            "display_name": self.inp_display_name.text().strip(),
            "provider": self.cmb_provider.currentData(),
            "model_id": self.inp_model_id.text().strip(),
            "base_url": self.inp_base_url.text().strip(),
            "api_key_name": self.inp_key_name.text().strip(),
            "max_ctx": self.spn_max_ctx.value(),
            "temperature": round(self.spn_temperature.value(), 3),
            "custom_system_prompt": self.txt_system_prompt.toPlainText().strip(),
            "model_memory": self.txt_model_memory.toPlainText().strip(),
        }
        try:
            if self._editing_id:
                saved = self.registry.update_model(self._editing_id, payload)
            else:
                saved = self.registry.add_model(payload)
        except Exception as e:
            QMessageBox.warning(self, t("mm_err_validation"), str(e))
            return

        self._load_models_list(select_id=saved["id"])
        self.models_updated.emit()

    def _delete_selected_model(self):
        selected_items = self.list_models.selectedItems()
        if not selected_items:
            cur = self.list_models.currentItem()
            if cur is not None:
                selected_items = [cur]
        if not selected_items:
            return
        entry_ids = [it.data(Qt.UserRole) for it in selected_items if it.data(Qt.UserRole)]
        if not entry_ids:
            return
        if len(entry_ids) > 1:
            reply = QMessageBox.question(
                self,
                t("mm_delete_selected"),
                t("mm_confirm_delete_many", count=len(entry_ids)),
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        if self.registry.delete_models(entry_ids) > 0:
            self._editing_id = None
            self._load_models_list()
            self.models_updated.emit()

    def _prune_ghost_models(self):
        from core.agent import OLLAMA_MODEL_MAPPING

        installed, source = self.registry.list_installed_ollama_tags()
        keys = self.registry.load_api_keys()
        ghosts = self.registry.find_ghost_models(
            installed_ollama=installed,
            api_keys=keys,
            ollama_mapping=OLLAMA_MODEL_MAPPING,
            include_unverified_local=False,
        )
        if not ghosts:
            msg = t("prune_none_msg")
            if source == "offline":
                msg = f"{msg}\n\n{t('prune_ollama_offline_note')}"
            QMessageBox.information(self, t("prune_none_title"), msg)
            return

        preview_lines = []
        for g in ghosts[:15]:
            reason_lbl = t("prune_reason_ollama") if g.get("ghost_reason") == "ollama_not_installed" else t("prune_reason_key")
            preview_lines.append(f"• {g.get('display_name') or g.get('model_id')} ({reason_lbl})")
        if len(ghosts) > 15:
            preview_lines.append(f"... (+{len(ghosts) - 15})")

        prompt = t("prune_confirm_msg", count=len(ghosts), items="\n".join(preview_lines))
        if source == "offline":
            prompt = f"{prompt}\n\n{t('prune_ollama_offline_note')}"

        reply = QMessageBox.question(
            self,
            t("prune_confirm_title"),
            prompt,
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        result = self.registry.prune_ghost_models(
            installed_ollama=installed,
            api_keys=keys,
            ollama_mapping=OLLAMA_MODEL_MAPPING,
            include_unverified_local=False,
        )
        self._editing_id = None
        self._load_models_list()
        self.models_updated.emit()
        QMessageBox.information(
            self,
            t("prune_confirm_title"),
            t("prune_done_msg", count=result["removed_count"], remaining=result["remaining_count"]),
        )

    def _reset_default_models(self):
        reply = QMessageBox.question(
            self,
            t("mm_confirm_reset_title"),
            t("mm_confirm_reset_msg"),
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self.registry.reset_defaults()
            self._editing_id = None
            self._load_models_list()
            self.models_updated.emit()

    # ──────────────────────────────────────────
    # SEKME 2: API ANAHTARLARI YÖNETİMİ
    # ──────────────────────────────────────────
    def _build_keys_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        info = QLabel(t("mm_keys_info"))
        info.setWordWrap(True)
        info.setStyleSheet("color: #9CDCFE; font-size: 12px;")
        layout.addWidget(info)

        self.cb_show_keys = QCheckBox(t("mm_show_keys"))
        self.cb_show_keys.toggled.connect(self._toggle_key_visibility)
        key_top_row = QHBoxLayout()
        key_top_row.addWidget(self.cb_show_keys)
        key_top_row.addStretch()
        self.btn_add_key_tab = QPushButton(t("btn_add_key"))
        self.btn_add_key_tab.setStyleSheet("background-color: #1B7A43; color: #FFFFFF; font-weight: bold;")
        self.btn_add_key_tab.clicked.connect(self._open_add_key_dialog)
        key_top_row.addWidget(self.btn_add_key_tab)
        layout.addLayout(key_top_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        from ui.theme_manager import get_active_theme
        _p = get_active_theme()
        scroll.setStyleSheet(f"QScrollArea {{ border: 1px solid {_p['border']}; background-color: {_p['bg_surface']}; }}")
        self.keys_container = QWidget()
        self.keys_form = QFormLayout(self.keys_container)
        self.keys_form.setLabelAlignment(Qt.AlignRight)
        scroll.setWidget(self.keys_container)
        layout.addWidget(scroll)

        # Özel API anahtarı ekleme satırı
        custom_row = QHBoxLayout()
        self.inp_new_key_name = QLineEdit()
        self.inp_new_key_name.setPlaceholderText(t("mm_ph_new_key_name"))
        self.inp_new_key_val = QLineEdit()
        self.inp_new_key_val.setEchoMode(QLineEdit.Password)
        self.inp_new_key_val.setPlaceholderText(t("mm_ph_new_key_val"))
        btn_add_key = QPushButton(t("mm_btn_add_key_row"))
        btn_add_key.clicked.connect(self._add_custom_key_row)
        custom_row.addWidget(self.inp_new_key_name, 2)
        custom_row.addWidget(self.inp_new_key_val, 3)
        custom_row.addWidget(btn_add_key)
        layout.addLayout(custom_row)

        save_row = QHBoxLayout()
        save_row.addStretch()
        self.btn_save_keys = QPushButton(t("mm_btn_save_keys"))
        self.btn_save_keys.setStyleSheet("background-color: #1B7A43; color: #FFFFFF; font-weight: bold;")
        self.btn_save_keys.clicked.connect(self._save_keys_form)
        save_row.addWidget(self.btn_save_keys)
        layout.addLayout(save_row)

        return widget

    def _open_add_key_dialog(self):
        """Akıllı otomatik sağlayıcı algılayan + Add Key penceresini açar."""
        theme_id = next((k for k, v in __import__("ui.theme_manager", fromlist=["THEMES"]).THEMES.items() if v.get("name") == self.theme.get("name")), "dark_obsidian")
        dlg = AddKeyDialog(self.registry, theme_id=theme_id, parent=self)
        dlg.keys_and_models_added.connect(self._on_smart_key_added)
        dlg.exec()

    def _on_smart_key_added(self, summary: dict):
        added = summary.get("added_models") or []
        first_id = added[0]["id"] if added else None
        self._load_models_list(select_id=first_id)
        self._load_keys_form()
        self.keys_updated.emit()
        self.models_updated.emit()

    def _clear_keys_form(self):
        while self.keys_form.rowCount() > 0:
            self.keys_form.removeRow(0)
        self._key_inputs.clear()

    def _load_keys_form(self):
        self._clear_keys_form()
        keys = self.registry.load_api_keys()
        ordered_names = list(STANDARD_API_KEY_NAMES) + [
            k for k in sorted(keys.keys()) if k not in STANDARD_API_KEY_NAMES
        ]
        echo = QLineEdit.Normal if self.cb_show_keys.isChecked() else QLineEdit.Password
        for key_name in ordered_names:
            inp = QLineEdit(keys.get(key_name, ""))
            inp.setEchoMode(echo)
            inp.setPlaceholderText(t("mm_ph_key_val", key_name=key_name))
            self._key_inputs[key_name] = inp
            self.keys_form.addRow(f"{key_name}:", inp)

    def _toggle_key_visibility(self, visible: bool):
        mode = QLineEdit.Normal if visible else QLineEdit.Password
        for inp in self._key_inputs.values():
            inp.setEchoMode(mode)
        self.inp_new_key_val.setEchoMode(mode)

    def _add_custom_key_row(self):
        name = self.inp_new_key_name.text().strip()
        val = self.inp_new_key_val.text().strip()
        if not name:
            QMessageBox.warning(self, t("mm_missing_key_title"), t("mm_missing_key_msg"))
            return
        if name in self._key_inputs:
            self._key_inputs[name].setText(val)
        else:
            inp = QLineEdit(val)
            inp.setEchoMode(QLineEdit.Normal if self.cb_show_keys.isChecked() else QLineEdit.Password)
            self._key_inputs[name] = inp
            self.keys_form.addRow(f"{name}:", inp)
        self.inp_new_key_name.clear()
        self.inp_new_key_val.clear()

    def _save_keys_form(self):
        payload = {k: inp.text().strip() for k, inp in self._key_inputs.items()}
        try:
            self.registry.save_api_keys(payload)
        except Exception as e:
            QMessageBox.critical(self, t("mm_save_err_title"), t("mm_save_err_msg", error=e))
            return
        self.keys_updated.emit()
        QMessageBox.information(
            self,
            t("mm_saved_title"),
            t("mm_saved_keys_msg"),
        )

    # ──────────────────────────────────────────
    # SEKME 3: 2025–2026 OTOMATİK KATALOG (cache/catalog.json)
    # ──────────────────────────────────────────
    def _build_catalog_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        self.lbl_catalog_meta = QLabel("")
        self.lbl_catalog_meta.setStyleSheet(f"color: {self.theme['assistant_color']}; font-size: 12px;")
        layout.addWidget(self.lbl_catalog_meta)

        filter_row = QHBoxLayout()
        self.inp_catalog_search = QLineEdit()
        self.inp_catalog_search.setPlaceholderText(t("catalog_search_ph"))
        self.inp_catalog_search.textChanged.connect(self._refresh_catalog_list)
        filter_row.addWidget(self.inp_catalog_search, 3)

        self.cmb_catalog_filter = QComboBox()
        self.cmb_catalog_filter.addItem(t("catalog_filter_all"), "all")
        self.cmb_catalog_filter.addItem(t("catalog_filter_local"), "local")
        self.cmb_catalog_filter.addItem(t("catalog_filter_cloud"), "cloud")
        self.cmb_catalog_filter.addItem(t("catalog_filter_free"), "free")
        self.cmb_catalog_filter.currentIndexChanged.connect(self._refresh_catalog_list)
        filter_row.addWidget(self.cmb_catalog_filter, 1)

        self.btn_sync_catalog = QPushButton(t("hw_sync_catalog"))
        self.btn_sync_catalog.clicked.connect(self._start_catalog_sync)
        filter_row.addWidget(self.btn_sync_catalog)
        layout.addLayout(filter_row)

        self.list_catalog = QListWidget()
        self.list_catalog.currentRowChanged.connect(self._on_catalog_selection_changed)
        layout.addWidget(self.list_catalog, 1)

        self.lbl_catalog_detail = QLabel("")
        self.lbl_catalog_detail.setWordWrap(True)
        self.lbl_catalog_detail.setStyleSheet(f"color: {self.theme['text_muted']}; font-size: 12px;")
        layout.addWidget(self.lbl_catalog_detail)

        action_row = QHBoxLayout()
        action_row.addStretch()
        self.btn_add_catalog_model = QPushButton(t("catalog_add_active"))
        self.btn_add_catalog_model.setStyleSheet(
            f"background-color: {self.theme['accent']}; color: #FFFFFF; font-weight: bold;"
        )
        self.btn_add_catalog_model.clicked.connect(self._add_selected_catalog_model)
        action_row.addWidget(self.btn_add_catalog_model)
        layout.addLayout(action_row)

        return widget

    def _refresh_catalog_list(self):
        mode = self.cmb_catalog_filter.currentData() or "all"
        query = self.inp_catalog_search.text().strip()
        self._catalog_rows = self.catalog_manager.list_models(
            local_only=(mode == "local"),
            cloud_only=(mode == "cloud"),
            free_only=(mode == "free"),
            query=query,
        )

        meta = self.catalog_manager.get_meta()
        self.lbl_catalog_meta.setText(
            t(
                "mm_catalog_meta",
                total=meta["total_count"],
                local=meta["local_count"],
                cloud=meta["cloud_count"],
                synced=meta["synced_at"],
            )
        )

        self.list_catalog.clear()
        for entry in self._catalog_rows[:600]:
            prov = str(entry.get("provider", "")).upper()
            name = str(entry.get("display_name") or entry.get("model_id", ""))
            ctx = int(entry.get("max_ctx") or 16384)
            tags = []
            if entry.get("is_free"):
                tags.append("FREE")
            if entry.get("uncensored"):
                tags.append("UNCENSORED")
            if entry.get("expired"):
                tags.append("EXPIRED")
            tag_suffix = f" [{' | '.join(tags)}]" if tags else ""
            item = QListWidgetItem(f"[{prov}] {name} ({ctx:,} ctx){tag_suffix}")
            self.list_catalog.addItem(item)

        if self._catalog_rows:
            self.list_catalog.setCurrentRow(0)
        else:
            self.lbl_catalog_detail.setText("")

    def _on_catalog_selection_changed(self, row: int):
        if row < 0 or row >= len(self._catalog_rows):
            self.lbl_catalog_detail.setText("")
            return
        entry = self._catalog_rows[row]
        caps = ", ".join(entry.get("capabilities", [])) or "-"
        info = f"ID: {entry.get('model_id')} | Max Context: {int(entry.get('max_ctx') or 16384):,} | Caps: {caps}"
        rep = str(entry.get("replacement_id") or "").strip()
        if entry.get("expired") or rep:
            info += f"  |  {t('catalog_expired_hint', rep=rep or 'N/A')}"
        self.lbl_catalog_detail.setText(info)

    def _start_catalog_sync(self):
        if self._catalog_sync_worker is not None and self._catalog_sync_worker.isRunning():
            return
        self.btn_sync_catalog.setEnabled(False)
        self.lbl_catalog_meta.setText(t("hw_sync_running"))
        worker = CatalogSyncWorker(self.catalog_manager)
        self._catalog_sync_worker = worker
        worker.synced.connect(self._on_catalog_synced)
        worker.failed.connect(self._on_catalog_sync_failed)
        worker.start()

    def _on_catalog_synced(self, _res: dict):
        self.btn_sync_catalog.setEnabled(True)
        self._refresh_catalog_list()

    def _on_catalog_sync_failed(self, err: str):
        self.btn_sync_catalog.setEnabled(True)
        self.lbl_catalog_meta.setText(err)

    def _add_selected_catalog_model(self):
        row = self.list_catalog.currentRow()
        if row < 0 or row >= len(self._catalog_rows):
            return
        entry = self._catalog_rows[row]
        prov = str(entry.get("provider", "openrouter")).lower()
        mid = str(entry.get("model_id", "")).strip()

        existing = next(
            (
                m for m in self.registry.list_models()
                if m.get("provider", "").lower() == prov and m.get("model_id", "").lower() == mid.lower()
            ),
            None,
        )
        if existing:
            QMessageBox.information(self, t("catalog_tab"), t("catalog_already_exists"))
            return

        payload = {
            "display_name": str(entry.get("display_name") or mid),
            "provider": prov,
            "model_id": mid,
            "base_url": DEFAULT_PROVIDER_BASE_URLS.get(prov, ""),
            "api_key_name": DEFAULT_PROVIDER_KEY_NAMES.get(prov, ""),
            "max_ctx": int(entry.get("max_ctx") or 32768),
            "temperature": float(entry.get("temperature") or 0.3),
            "custom_system_prompt": "",
        }
        try:
            saved = self.registry.add_model(payload)
        except Exception as e:
            QMessageBox.warning(self, t("catalog_tab"), str(e))
            return

        self._load_models_list(select_id=saved["id"])
        self.models_updated.emit()
        QMessageBox.information(self, t("catalog_tab"), t("catalog_added_msg", name=saved["display_name"]))

    def closeEvent(self, event):
        sw = self._catalog_sync_worker
        self._catalog_sync_worker = None
        shutdown_worker(
            sw,
            disconnect_pairs=(
                (sw.synced, self._on_catalog_synced),
                (sw.failed, self._on_catalog_sync_failed),
            ) if sw is not None else (),
            wait_ms=1500,
        )
        super().closeEvent(event)
