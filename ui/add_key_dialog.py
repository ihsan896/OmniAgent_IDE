"""
OmniAgent_İDE - Akıllı Otomatik Sağlayıcı Algılayan + Add Key Penceresi (ui/add_key_dialog.py)
Sürüm: 1.0
Özellikler:
- Kullanıcı yalnızca API anahtarını yapıştırır (opsiyonel özel Base URL alanı bulunur).
- Arka planda core.key_detector.detect_and_fetch_models() ile sağlayıcıyı otomatik algılar
  ve canlı güncel model listesini çeker.
- Çoklu model seçimi, özel Context Window (num_ctx) ve kalıcı Model Memory tanımlama sunar.
- Onaylandığında cache/keys.json (0600) ve cache/models.json dosyalarını anında günceller.
"""

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.i18n import t
from core.key_detector import detect_and_fetch_models
from core.model_registry import DEFAULT_PROVIDER_KEY_NAMES, ModelRegistry
from ui.theme_manager import configure_dialog_window, get_theme
from ui.worker_utils import shutdown_worker


class KeyDetectWorker(QThread):
    """API anahtarını arka planda 6 sn zaman aşımıyla algılayıp canlı model listesini çeker."""

    detected = Signal(dict)

    def __init__(self, api_key: str, custom_base_url: str = "", timeout: float = 6.0):
        super().__init__()
        self.api_key = api_key
        self.custom_base_url = custom_base_url
        self.timeout = timeout

    def run(self):
        res = detect_and_fetch_models(
            self.api_key,
            custom_base_url=self.custom_base_url,
            timeout=self.timeout,
        )
        self.detected.emit(res)


class AddKeyDialog(QDialog):
    """Tek bir API anahtarından sağlayıcıyı + güncel modelleri otomatik keşfeden akıllı pencere."""

    keys_and_models_added = Signal(dict)

    def __init__(
        self,
        registry: ModelRegistry,
        theme_id: str = "dark_obsidian",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.registry = registry
        self.theme = get_theme(theme_id)
        self._detect_worker: Optional[KeyDetectWorker] = None
        self._detection_result: Optional[Dict[str, Any]] = None
        self._discovered_models: List[Dict[str, Any]] = []
        self._all_discovered_models: List[Dict[str, Any]] = []
        self._ctx_user_modified: bool = False

        self.setWindowTitle(t("add_key_title"))
        self.resize(740, 620)
        configure_dialog_window(self, min_width=520, min_height=420)
        self._apply_theme_styles()
        self._init_ui()

    def _apply_theme_styles(self):
        p = self.theme
        self.setStyleSheet(f"""
            QDialog {{ background-color: {p['bg_main']}; color: {p['text_primary']}; }}
            QListWidget {{
                background-color: {p['bg_sidebar']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 4px;
            }}
            QListWidget::item {{ padding: 5px 8px; }}
            QListWidget::item:selected {{ background-color: {p['accent']}; color: #FFFFFF; }}
            QLineEdit, QSpinBox, QPlainTextEdit {{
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
                padding: 6px 12px;
                font-weight: bold;
            }}
            QPushButton:hover {{ background-color: {p['bg_button_hover']}; }}
        """)

    def _init_ui(self):
        p = self.theme
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        lbl_head = QLabel(t("add_key_header"))
        lbl_head.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {p['text_strong']};")
        layout.addWidget(lbl_head)

        lbl_sub = QLabel(t("add_key_subtitle"))
        lbl_sub.setWordWrap(True)
        lbl_sub.setStyleSheet(f"font-size: 12px; color: {p['text_muted']};")
        layout.addWidget(lbl_sub)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        key_row = QHBoxLayout()
        self.inp_api_key = QLineEdit()
        self.inp_api_key.setEchoMode(QLineEdit.Password)
        self.inp_api_key.setPlaceholderText(t("add_key_ph_key"))
        self.cb_show_key = QCheckBox("👁")
        self.cb_show_key.toggled.connect(
            lambda vis: self.inp_api_key.setEchoMode(QLineEdit.Normal if vis else QLineEdit.Password)
        )
        key_row.addWidget(self.inp_api_key, 1)
        key_row.addWidget(self.cb_show_key)
        form.addRow(t("add_key_lbl_key"), key_row)
        layout.addLayout(form)

        # Advanced Custom Endpoint hidden by default to keep UI clean
        self.cb_advanced_endpoint = QCheckBox(t("add_key_adv_endpoint"))
        self.cb_advanced_endpoint.setChecked(False)
        layout.addWidget(self.cb_advanced_endpoint)

        self.custom_url_container = QWidget()
        adv_form = QFormLayout(self.custom_url_container)
        adv_form.setContentsMargins(0, 0, 0, 0)
        adv_form.setLabelAlignment(Qt.AlignRight)
        self.inp_custom_url = QLineEdit()
        self.inp_custom_url.setPlaceholderText(t("add_key_ph_url"))
        adv_form.addRow(t("add_key_lbl_url"), self.inp_custom_url)
        self.custom_url_container.setVisible(False)
        self.inp_custom_url.setVisible(False)
        layout.addWidget(self.custom_url_container)

        def _toggle_adv_endpoint(checked: bool):
            self.custom_url_container.setVisible(bool(checked))
            self.inp_custom_url.setVisible(bool(checked))

        self.cb_advanced_endpoint.toggled.connect(_toggle_adv_endpoint)

        detect_row = QHBoxLayout()
        self.btn_detect = QPushButton(t("add_key_btn_detect"))
        self.btn_detect.setStyleSheet(f"background-color: {p['accent']}; color: #FFFFFF; padding: 7px 14px;")
        self.btn_detect.clicked.connect(self._start_detect)
        detect_row.addWidget(self.btn_detect)

        self.lbl_tier_badge = QLabel("")
        self.lbl_tier_badge.setVisible(False)
        detect_row.addWidget(self.lbl_tier_badge)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"color: {p['assistant_color']}; font-size: 12px;")
        detect_row.addWidget(self.lbl_status, 1)
        layout.addLayout(detect_row)

        # Model search, paid toggle & multi-select bar
        search_row = QHBoxLayout()
        self.inp_search = QLineEdit()
        self.inp_search.setPlaceholderText(t("add_key_search_ph"))
        self.inp_search.textChanged.connect(self._filter_model_list)
        search_row.addWidget(self.inp_search, 1)

        self.cb_show_paid = QCheckBox(t("add_key_show_paid"))
        self.cb_show_paid.setChecked(False)
        self.cb_show_paid.setVisible(False)
        self.cb_show_paid.toggled.connect(lambda _v: self._rebuild_model_list())
        search_row.addWidget(self.cb_show_paid)

        self.btn_sel_all = QPushButton(t("add_key_select_all"))
        self.btn_sel_all.clicked.connect(lambda: self._set_visible_checked(True))
        self.btn_clr_all = QPushButton(t("add_key_clear_all"))
        self.btn_clr_all.clicked.connect(lambda: self._set_visible_checked(False))
        search_row.addWidget(self.btn_sel_all)
        search_row.addWidget(self.btn_clr_all)
        layout.addLayout(search_row)

        self.list_models = QListWidget()
        self.list_models.currentItemChanged.connect(self._on_model_focused)
        layout.addWidget(self.list_models, 1)

        # Model Bazlı Context Window & Kalıcı Model Memory
        cfg_form = QFormLayout()
        cfg_form.setLabelAlignment(Qt.AlignRight)

        self.spn_ctx = QSpinBox()
        self.spn_ctx.setRange(1024, 2_000_000)
        self.spn_ctx.setSingleStep(4096)
        self.spn_ctx.setValue(65536)
        self.spn_ctx.valueChanged.connect(self._on_ctx_user_changed)
        cfg_form.addRow(t("add_key_lbl_ctx"), self.spn_ctx)

        self.txt_model_memory = QPlainTextEdit()
        self.txt_model_memory.setPlaceholderText(t("add_key_ph_memory"))
        self.txt_model_memory.setFixedHeight(85)
        cfg_form.addRow(t("add_key_lbl_memory"), self.txt_model_memory)
        layout.addLayout(cfg_form)

        footer = QHBoxLayout()
        self.btn_apply = QPushButton(t("add_key_btn_apply"))
        self.btn_apply.setStyleSheet("background-color: #1B7A43; color: #FFFFFF; padding: 7px 16px;")
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self._apply_selection)
        footer.addWidget(self.btn_apply)
        footer.addStretch()

        btn_cancel = QPushButton(t("btn_cancel"))
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)
        layout.addLayout(footer)

    def _start_detect(self):
        if self._detect_worker is not None and self._detect_worker.isRunning():
            return
        api_key = self.inp_api_key.text().strip()
        custom_url = (
            self.inp_custom_url.text().strip()
            if self.cb_advanced_endpoint.isChecked()
            else ""
        )
        if not api_key and not custom_url:
            QMessageBox.warning(self, t("add_key_title"), t("add_key_empty_input"))
            return

        self.btn_detect.setEnabled(False)
        self.btn_apply.setEnabled(False)
        self.lbl_tier_badge.setVisible(False)
        self.cb_show_paid.setVisible(False)
        self.lbl_status.setText(t("add_key_detecting"))
        worker = KeyDetectWorker(api_key, custom_base_url=custom_url, timeout=6.0)
        self._detect_worker = worker
        worker.detected.connect(self.populate_detection_result)
        worker.start()

    def _update_tier_badge(self, tier: str) -> None:
        t_low = str(tier or "").strip().lower()
        if t_low == "free":
            text, bg = t("add_key_tier_free"), "#1B7A43"
        elif t_low == "local":
            text, bg = t("add_key_tier_local"), "#6A1B9A"
        else:
            text, bg = t("add_key_tier_paid"), "#0E639C"
        self.lbl_tier_badge.setText(text)
        self.lbl_tier_badge.setStyleSheet(
            f"background-color: {bg}; color: #FFFFFF; font-size: 11px; "
            "font-weight: bold; border-radius: 4px; padding: 3px 8px;"
        )
        self.lbl_tier_badge.setVisible(True)

    def populate_detection_result(self, res: Dict[str, Any]):
        """Algılama sonucunu ve çekilen güncel model listesini arayüze yükler."""
        self.btn_detect.setEnabled(True)
        if not res or not res.get("success"):
            self._detection_result = None
            self._discovered_models = []
            self._all_discovered_models = []
            self.lbl_tier_badge.setVisible(False)
            self.cb_show_paid.setVisible(False)
            self.list_models.clear()
            self.btn_apply.setEnabled(False)
            self.lbl_status.setText(f"❌ {res.get('error', t('add_key_detect_failed'))}")
            return

        self._detection_result = dict(res)
        self._discovered_models = list(res.get("models") or [])
        self._all_discovered_models = list(res.get("all_models") or self._discovered_models)
        tier = str(res.get("tier") or "paid").strip().lower()
        self._update_tier_badge(tier)

        free_count = sum(1 for m in self._all_discovered_models if m.get("is_free"))
        has_hidden_paid = tier == "free" and len(self._all_discovered_models) > free_count
        self.cb_show_paid.blockSignals(True)
        self.cb_show_paid.setChecked(False)
        self.cb_show_paid.setVisible(has_hidden_paid)
        self.cb_show_paid.blockSignals(False)

        status_msg = t(
            "add_key_detected",
            provider=res.get("provider_label", res.get("provider", "")),
            key_name=res.get("api_key_name", ""),
            count=len(self._discovered_models),
        )
        if has_hidden_paid:
            status_msg = f"{status_msg} {t('add_key_free_only_hint')}"
        self.lbl_status.setText(status_msg)
        self._rebuild_model_list()
        self._ctx_user_modified = False
        if self._discovered_models:
            self._set_ctx_programmatic(int(self._discovered_models[0].get("max_ctx", 65536)))
        self.btn_apply.setEnabled(self.list_models.count() > 0)

    def _rebuild_model_list(self):
        self.list_models.clear()
        det_tier = str((self._detection_result or {}).get("tier") or "paid").strip().lower()
        if det_tier == "free" and self.cb_show_paid.isChecked() and self._all_discovered_models:
            source = self._all_discovered_models
        else:
            source = self._discovered_models
        for idx, m in enumerate(source):
            ctx = int(m.get("max_ctx") or 32768)
            m_tier = str(m.get("tier") or ("free" if m.get("is_free") else "paid")).strip().upper()
            badge = f"[{m_tier}]"
            item = QListWidgetItem(f"{badge} {m['display_name']}  [{m['model_id']}]  ({ctx:,} ctx)")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            # Check first 3 visible models by default
            item.setCheckState(Qt.Checked if idx < 3 else Qt.Unchecked)
            item.setData(Qt.UserRole, m)
            self.list_models.addItem(item)
        self.btn_apply.setEnabled(self.list_models.count() > 0)
        self._filter_model_list()

    def _filter_model_list(self):
        q = self.inp_search.text().strip().lower()
        for i in range(self.list_models.count()):
            item = self.list_models.item(i)
            item.setHidden(bool(q) and q not in item.text().lower())

    def _set_visible_checked(self, checked: bool):
        state = Qt.Checked if checked else Qt.Unchecked
        for i in range(self.list_models.count()):
            item = self.list_models.item(i)
            if not item.isHidden():
                item.setCheckState(state)

    def _on_ctx_user_changed(self, _value: int):
        self._ctx_user_modified = True

    def _set_ctx_programmatic(self, value: int):
        self.spn_ctx.blockSignals(True)
        self.spn_ctx.setValue(max(1024, min(int(value), 2_000_000)))
        self.spn_ctx.blockSignals(False)

    def _on_model_focused(self, current: Optional[QListWidgetItem], _prev=None):
        if current is None or self._ctx_user_modified:
            return
        meta = current.data(Qt.UserRole)
        if isinstance(meta, dict) and meta.get("max_ctx"):
            self._set_ctx_programmatic(int(meta["max_ctx"]))

    def _apply_selection(self):
        if not self._detection_result:
            return
        selected: List[Dict[str, Any]] = []
        for i in range(self.list_models.count()):
            item = self.list_models.item(i)
            if item.checkState() == Qt.Checked:
                meta = item.data(Qt.UserRole)
                if isinstance(meta, dict):
                    selected.append(meta)

        if not selected:
            QMessageBox.information(self, t("add_key_title"), t("add_key_select_one"))
            return

        provider = str(self._detection_result.get("provider", "openai_compatible"))
        key_name = str(
            self._detection_result.get("api_key_name")
            or DEFAULT_PROVIDER_KEY_NAMES.get(provider, "CUSTOM_API_KEY")
        )
        adv_url = self.inp_custom_url.text().strip() if self.cb_advanced_endpoint.isChecked() else ""
        base_url = str(self._detection_result.get("base_url") or adv_url)
        api_key = self.inp_api_key.text().strip()
        custom_ctx = int(self.spn_ctx.value())
        model_memory = self.txt_model_memory.toPlainText().strip()

        # 1. API anahtarını cache/keys.json (0600) içine kaydet
        if api_key:
            keys = self.registry.load_api_keys()
            keys[key_name] = api_key
            self.registry.save_api_keys(keys)

        # 2. Seçili modelleri özel Context Window ve Model Memory ile aktif listeye ekle/güncelle
        added_entries: List[Dict[str, Any]] = []
        existing_models = self.registry.list_models()
        for m in selected:
            effective_ctx = (
                custom_ctx
                if self._ctx_user_modified
                else int(m.get("max_ctx") or custom_ctx)
            )
            payload = {
                "display_name": m["display_name"],
                "provider": provider,
                "model_id": m["model_id"],
                "base_url": base_url,
                "api_key_name": key_name,
                "max_ctx": effective_ctx,
                "temperature": float(m.get("temperature", 0.3)),
                "custom_system_prompt": "",
                "model_memory": model_memory,
            }
            existing = next(
                (
                    em for em in existing_models
                    if em["provider"].lower() == provider.lower()
                    and em["model_id"].lower() == m["model_id"].lower()
                ),
                None,
            )
            if existing:
                saved = self.registry.update_model(existing["id"], payload)
            else:
                saved = self.registry.add_model(payload)
            added_entries.append(saved)

        summary = {
            "provider": provider,
            "provider_label": self._detection_result.get("provider_label", provider),
            "api_key_name": key_name,
            "added_models": added_entries,
        }
        self.keys_and_models_added.emit(summary)
        QMessageBox.information(
            self,
            t("add_key_title"),
            t("add_key_saved_ok", count=len(added_entries), provider=summary["provider_label"]),
        )
        self.accept()

    def closeEvent(self, event):
        dw = self._detect_worker
        self._detect_worker = None
        shutdown_worker(
            dw,
            disconnect_pairs=(
                (dw.detected, self.populate_detection_result),
            ) if dw is not None else (),
            wait_ms=1000,
        )
        super().closeEvent(event)
