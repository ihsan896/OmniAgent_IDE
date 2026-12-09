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
from ui.theme_manager import get_theme

_RETIRED_KEY_WORKERS: List[QThread] = []


def _retire_key_worker(worker: Optional[QThread]) -> None:
    if worker is None:
        return
    try:
        worker.setParent(None)
    except Exception:
        pass
    if worker not in _RETIRED_KEY_WORKERS:
        _RETIRED_KEY_WORKERS.append(worker)

    def _cleanup(w=worker):
        if w in _RETIRED_KEY_WORKERS:
            _RETIRED_KEY_WORKERS.remove(w)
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

        self.setWindowTitle(t("add_key_title"))
        self.resize(740, 620)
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

        self.inp_custom_url = QLineEdit()
        self.inp_custom_url.setPlaceholderText(t("add_key_ph_url"))
        form.addRow(t("add_key_lbl_url"), self.inp_custom_url)
        layout.addLayout(form)

        detect_row = QHBoxLayout()
        self.btn_detect = QPushButton(t("add_key_btn_detect"))
        self.btn_detect.setStyleSheet(f"background-color: {p['accent']}; color: #FFFFFF; padding: 7px 14px;")
        self.btn_detect.clicked.connect(self._start_detect)
        detect_row.addWidget(self.btn_detect)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"color: {p['assistant_color']}; font-size: 12px;")
        detect_row.addWidget(self.lbl_status, 1)
        layout.addLayout(detect_row)

        # Model arama & çoklu seçim çubuğu
        search_row = QHBoxLayout()
        self.inp_search = QLineEdit()
        self.inp_search.setPlaceholderText(t("add_key_search_ph"))
        self.inp_search.textChanged.connect(self._filter_model_list)
        search_row.addWidget(self.inp_search, 1)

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
        custom_url = self.inp_custom_url.text().strip()
        if not api_key and not custom_url:
            QMessageBox.warning(self, t("add_key_title"), "API anahtarı veya özel Base URL girin.")
            return

        self.btn_detect.setEnabled(False)
        self.btn_apply.setEnabled(False)
        self.lbl_status.setText(t("add_key_detecting"))
        worker = KeyDetectWorker(api_key, custom_base_url=custom_url, timeout=6.0)
        self._detect_worker = worker
        worker.detected.connect(self.populate_detection_result)
        worker.start()

    def populate_detection_result(self, res: Dict[str, Any]):
        """Algılama sonucunu ve çekilen güncel model listesini arayüze yükler."""
        self.btn_detect.setEnabled(True)
        if not res or not res.get("success"):
            self._detection_result = None
            self._discovered_models = []
            self.list_models.clear()
            self.btn_apply.setEnabled(False)
            self.lbl_status.setText(f"❌ {res.get('error', 'Algılama başarısız.')}")
            return

        self._detection_result = dict(res)
        self._discovered_models = list(res.get("models") or [])
        self.lbl_status.setText(
            t(
                "add_key_detected",
                provider=res.get("provider_label", res.get("provider", "")),
                key_name=res.get("api_key_name", ""),
                count=len(self._discovered_models),
            )
        )
        self._rebuild_model_list()
        if self._discovered_models:
            self.spn_ctx.setValue(int(self._discovered_models[0].get("max_ctx", 65536)))
        self.btn_apply.setEnabled(len(self._discovered_models) > 0)

    def _rebuild_model_list(self):
        self.list_models.clear()
        for idx, m in enumerate(self._discovered_models):
            ctx = int(m.get("max_ctx") or 32768)
            item = QListWidgetItem(f"{m['display_name']}  [{m['model_id']}]  ({ctx:,} ctx)")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            # İlk 3 güncel model varsayılan olarak işaretli gelir
            item.setCheckState(Qt.Checked if idx < 3 else Qt.Unchecked)
            item.setData(Qt.UserRole, m)
            self.list_models.addItem(item)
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

    def _on_model_focused(self, current: Optional[QListWidgetItem], _prev=None):
        if current is None:
            return
        meta = current.data(Qt.UserRole)
        if isinstance(meta, dict) and meta.get("max_ctx"):
            self.spn_ctx.setValue(int(meta["max_ctx"]))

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
        base_url = str(self._detection_result.get("base_url") or self.inp_custom_url.text().strip())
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
            payload = {
                "display_name": m["display_name"],
                "provider": provider,
                "model_id": m["model_id"],
                "base_url": base_url,
                "api_key_name": key_name,
                "max_ctx": custom_ctx,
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
        if self._detect_worker is not None:
            dw = self._detect_worker
            self._detect_worker = None
            try:
                dw.detected.disconnect(self.populate_detection_result)
            except Exception:
                pass
            if dw.isRunning():
                dw.wait(1000)
            if dw.isRunning():
                _retire_key_worker(dw)
            else:
                dw.deleteLater()
        super().closeEvent(event)
