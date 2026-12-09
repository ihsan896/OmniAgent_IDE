"""
OmniAgent_İDE - Donanıma Uygun Lokal Model Önerici Penceresi (ui/hardware_recommender_dialog.py)
Sürüm: 1.0
Özellikler:
- RAM, CPU (AVX2/NEON) ve GPU/VRAM profilini özet kartta gösterir.
- 2025–2026 yerel Ollama katalog modellerini MoE toplam ağırlığı + KV-Cache hesabıyla puanlar.
- Abliterated / sansürsüz ve uyumluluk filtreleriyle canlı sıralama yapar.
- Seçilen modeli arka planda canlı ilerlemeyle `ollama pull` -> birleşik `omni_base.Modelfile`
  (`build_ollama_model`) -> `ModelRegistry` aktif ekleme hattından tek tıkla kurar.
"""

import os
import platform
import re
import subprocess
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.catalog import CatalogManager
from core.hardware import HardwareProfile, detect_hardware, recommend_local_models
from core.i18n import get_language, t
from core.model_registry import ModelRegistry
from core.modelfile_builder import build_ollama_model
from ui.theme_manager import get_theme

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_PCT_RE = re.compile(r"(\d{1,3})%")

# Pencere kapanırken henüz tamamlanmamış QThread'leri GC crash'inden koruyan modül havuzu
_RETIRED_WORKERS: List[QThread] = []


def _retire_running_worker(worker: Optional[QThread]) -> None:
    """Çalışan bir QThread'i pencereden güvenle ayırıp bitişinde temizlenmek üzere havuza alır."""
    if worker is None:
        return
    try:
        worker.setParent(None)
    except Exception:
        pass
    if worker not in _RETIRED_WORKERS:
        _RETIRED_WORKERS.append(worker)

    def _cleanup(w=worker):
        if w in _RETIRED_WORKERS:
            _RETIRED_WORKERS.remove(w)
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


def _ollama_env() -> Dict[str, str]:
    """Rootless Linux (~/.local/bin) ve Windows (%LOCALAPPDATA%\\Programs\\Ollama) yollarını PATH'e ekler."""
    env = dict(os.environ)
    extra_dirs: List[str] = []
    if platform.system() == "Windows":
        local_app = env.get("LOCALAPPDATA", "")
        if local_app:
            extra_dirs.append(os.path.join(local_app, "Programs", "Ollama"))
    else:
        home = os.path.expanduser("~")
        extra_dirs.append(os.path.join(home, ".local", "bin"))
        extra_dirs.append(os.path.join(home, ".local", "share", "ollama", "bin"))

    sep = os.pathsep
    existing = env.get("PATH", "")
    parts = [d for d in extra_dirs if d and d not in existing.split(sep)]
    if parts:
        env["PATH"] = sep.join(parts + ([existing] if existing else []))
    return env


def list_installed_ollama_models() -> Set[str]:
    """Kurulu Ollama model adlarını (küçük harf, tag'lı ve tag'sız) güvenli şekilde döndürür."""
    installed: Set[str] = set()
    try:
        res = subprocess.run(
            ["ollama", "list"],
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3,
            env=_ollama_env(),
            encoding="utf-8",
            errors="ignore",
        )
        if res.returncode != 0:
            return installed
        for line in res.stdout.splitlines()[1:]:
            parts = line.split()
            if not parts:
                continue
            name = parts[0].strip().lower()
            installed.add(name)
            if ":" in name:
                installed.add(name.split(":", 1)[0])
    except Exception:
        pass
    return installed


def derive_opt_target_name(base_model: str) -> str:
    """Bir temel Ollama etiketinden birleşik Modelfile hedef adını üretir (örn. qwen3.8:27b -> qwen3.8-opt:27b)."""
    raw = str(base_model or "").strip().lower()
    if "/" in raw:
        raw = raw.split("/", 1)[-1]
    if ":" in raw:
        name_part, tag_part = raw.split(":", 1)
        clean_name = re.sub(r"[^a-z0-9._-]", "-", name_part).strip("-") or "omni-local"
        clean_tag = re.sub(r"[^a-z0-9._-]", "-", tag_part).strip("-") or "latest"
        if not clean_name.endswith("-opt"):
            clean_name = f"{clean_name}-opt"
        return f"{clean_name}:{clean_tag}"
    clean_name = re.sub(r"[^a-z0-9._-]", "-", raw).strip("-") or "omni-local"
    return clean_name if clean_name.endswith("-opt") else f"{clean_name}-opt"


class CatalogSyncWorker(QThread):
    """2025–2026 kataloğunu arka planda çevrimiçi senkronize eder."""

    synced = Signal(dict)
    failed = Signal(str)

    def __init__(self, catalog_manager: CatalogManager):
        super().__init__()
        self.catalog_manager = catalog_manager

    def run(self):
        try:
            res = self.catalog_manager.sync_online()
            self.synced.emit(res)
        except Exception as e:
            self.failed.emit(str(e))


class ModelInstallWorker(QThread):
    """Seçili yerel modeli `ollama pull` + birleşik `omni_base.Modelfile` + `ModelRegistry` ile kurar."""

    progress = Signal(int, str)
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        model_entry: Dict[str, Any],
        registry: ModelRegistry,
        target_ctx: int = 8192,
    ):
        super().__init__()
        self.model_entry = dict(model_entry)
        self.registry = registry
        self.target_ctx = int(target_ctx)
        self._cancel_requested = False
        self._proc: Optional[subprocess.Popen] = None

    def request_cancel(self, force_kill: bool = False):
        self._cancel_requested = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                if force_kill:
                    proc.kill()
                else:
                    proc.terminate()
            except Exception:
                pass

    def run(self):
        base_model = str(self.model_entry.get("model_id", "")).strip()
        if not base_model:
            self.failed.emit("Model ID boş.")
            return

        env = _ollama_env()
        self.progress.emit(2, t("hw_pulling", model=base_model, pct=0, detail="starting..."))

        try:
            proc = subprocess.Popen(
                ["ollama", "pull", base_model],
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="ignore",
                env=env,
            )
            self._proc = proc
        except FileNotFoundError:
            self.failed.emit("ollama komutu bulunamadı. Lütfen başlatıcıyı çalıştırın veya Ollama kurun.")
            return
        except Exception as e:
            self.failed.emit(str(e))
            return

        last_pct = 2
        tail_lines: List[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if self._cancel_requested:
                try:
                    proc.terminate()
                except Exception:
                    pass
                self.failed.emit("İptal edildi.")
                return
            cleaned = _ANSI_RE.sub("", raw_line).replace("\r", " ").strip()
            if not cleaned:
                continue
            tail_lines.append(cleaned)
            if len(tail_lines) > 10:
                tail_lines.pop(0)
            m = _PCT_RE.search(cleaned)
            if m:
                pct = min(88, max(last_pct, int(int(m.group(1)) * 0.88)))
                last_pct = pct
            else:
                pct = last_pct
            self.progress.emit(pct, t("hw_pulling", model=base_model, pct=pct, detail=cleaned[:90]))

        rc = proc.wait()
        self._proc = None
        if self._cancel_requested:
            self.failed.emit("İptal edildi.")
            return
        if rc != 0:
            detail = " | ".join(tail_lines[-3:]) or f"exit code {rc}"
            self.failed.emit(f"ollama pull başarısız: {detail}")
            return

        # Adım 2: Birleşik omni_base.Modelfile üzerinden optimize edilmiş hedef modeli derle (global os.environ mutasyonu olmadan)
        target_name = derive_opt_target_name(base_model)
        temp_val = float(self.model_entry.get("temperature", 0.25))
        self.progress.emit(92, t("hw_building", target=target_name))

        build_res = build_ollama_model(
            target_name=target_name,
            base_model=base_model,
            temperature=temp_val,
            num_ctx=self.target_ctx,
            env=env,
        )
        final_model_id = target_name if build_res.get("success") else base_model

        # Adım 3: ModelRegistry'ye kaydet veya güncelle
        display_name = str(self.model_entry.get("display_name") or f"Ollama - {base_model}").strip()
        payload = {
            "display_name": display_name,
            "provider": "ollama",
            "model_id": final_model_id,
            "base_url": "",
            "api_key_name": "",
            "max_ctx": self.target_ctx,
            "temperature": temp_val,
            "custom_system_prompt": "",
        }
        try:
            existing = next(
                (
                    m for m in self.registry.list_models()
                    if m.get("provider") == "ollama"
                    and m.get("model_id", "").lower() in (final_model_id.lower(), base_model.lower())
                ),
                None,
            )
            if existing:
                saved = self.registry.update_model(existing["id"], payload)
            else:
                saved = self.registry.add_model(payload)
        except Exception as e:
            self.failed.emit(f"ModelRegistry kayıt hatası: {e}")
            return

        self.progress.emit(100, t("hw_install_success", name=saved["display_name"]))
        self.completed.emit(saved)


class HardwareRecommenderDialog(QDialog):
    """Donanım profilini tarayıp 2025–2026 yerel modelleri puanlayan ve tek tıkla kuran pencere."""

    model_installed = Signal(dict)

    def __init__(
        self,
        catalog_manager: CatalogManager,
        registry: ModelRegistry,
        theme_id: str = "dark_obsidian",
        profile: Optional[HardwareProfile] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.catalog_manager = catalog_manager
        self.registry = registry
        self.theme = get_theme(theme_id)
        self.profile: HardwareProfile = profile or detect_hardware()
        self._scored_rows: List[Dict[str, Any]] = []
        self._installed_set: Set[str] = list_installed_ollama_models()
        self._install_worker: Optional[ModelInstallWorker] = None
        self._sync_worker: Optional[CatalogSyncWorker] = None

        self.setWindowTitle(t("hw_dialog_title"))
        self.resize(960, 620)
        self._apply_theme_styles()
        self._init_ui()
        self._populate_table()

    def _apply_theme_styles(self):
        p = self.theme
        self.setStyleSheet(f"""
            QDialog {{ background-color: {p['bg_main']}; color: {p['text_primary']}; }}
            QFrame#hwCard {{
                background-color: {p['bg_surface']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                padding: 8px;
            }}
            QTableWidget {{
                background-color: {p['bg_sidebar']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                gridline-color: {p['border_subtle']};
                selection-background-color: {p['accent']};
                selection-color: #FFFFFF;
            }}
            QHeaderView::section {{
                background-color: {p['bg_surface']};
                color: {p['text_strong']};
                padding: 6px;
                border: 1px solid {p['border_subtle']};
                font-weight: bold;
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
            QProgressBar {{
                border: 1px solid {p['border']};
                border-radius: 4px;
                background-color: {p['bg_surface']};
                text-align: center;
                color: {p['text_strong']};
            }}
            QProgressBar::chunk {{ background-color: {p['accent']}; }}
        """)

    def _init_ui(self):
        p = self.theme
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        lbl_header = QLabel(t("hw_header"))
        lbl_header.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {p['text_strong']};")
        layout.addWidget(lbl_header)

        lbl_sub = QLabel(t("hw_subtitle"))
        lbl_sub.setWordWrap(True)
        lbl_sub.setStyleSheet(f"font-size: 12px; color: {p['text_muted']};")
        layout.addWidget(lbl_sub)

        # Donanım Özet Kartı
        card = QFrame()
        card.setObjectName("hwCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(10, 8, 10, 8)
        card_layout.setSpacing(4)

        simd_flags = []
        if self.profile.has_avx2:
            simd_flags.append("AVX2")
        if self.profile.has_neon:
            simd_flags.append("NEON")
        simd_str = ", ".join(simd_flags) if simd_flags else "Standard"

        self.lbl_hw_line1 = QLabel(
            f"<b>OS:</b> {self.profile.os_name} ({self.profile.arch})  |  "
            f"<b>RAM:</b> {self.profile.ram_total_gb:.1f} GB ({self.profile.ram_available_gb:.1f} GB free)  |  "
            f"<b>CPU:</b> {self.profile.cpu_name} ({self.profile.cpu_physical_cores}C/{self.profile.cpu_logical_cores}T, {simd_str})"
        )
        self.lbl_hw_line1.setWordWrap(True)
        self.lbl_hw_line2 = QLabel(
            f"<b>GPU / VRAM:</b> {self.profile.gpu_summary()}  |  "
            f"<b>Dedicated VRAM:</b> {self.profile.dedicated_vram_gb:.1f} GB"
        )
        self.lbl_hw_line2.setWordWrap(True)
        self.lbl_hw_line2.setStyleSheet(f"color: {p['assistant_color']};")
        card_layout.addWidget(self.lbl_hw_line1)
        card_layout.addWidget(self.lbl_hw_line2)
        layout.addWidget(card)

        # Filtre ve Katalog Senkronizasyon Satırı
        controls = QHBoxLayout()
        controls.addWidget(QLabel(t("hw_target_ctx")))
        self.cmb_ctx = QComboBox()
        for ctx_val in (4096, 8192, 16384, 32768, 65536):
            self.cmb_ctx.addItem(f"{ctx_val:,}", ctx_val)
        self.cmb_ctx.setCurrentIndex(1)  # 8192 varsayılan
        self.cmb_ctx.currentIndexChanged.connect(self._populate_table)
        controls.addWidget(self.cmb_ctx)

        self.cb_uncensored = QCheckBox(t("hw_uncensored_only"))
        self.cb_uncensored.toggled.connect(self._populate_table)
        controls.addWidget(self.cb_uncensored)

        self.cb_compatible = QCheckBox(t("hw_compatible_only"))
        self.cb_compatible.toggled.connect(self._populate_table)
        controls.addWidget(self.cb_compatible)

        controls.addStretch()
        self.btn_sync = QPushButton(t("hw_sync_catalog"))
        self.btn_sync.clicked.connect(self._start_catalog_sync)
        controls.addWidget(self.btn_sync)
        layout.addLayout(controls)

        # Model Öneri Tablosu
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([
            t("hw_col_model"),
            t("hw_col_params"),
            t("hw_col_mem"),
            t("hw_col_fit"),
            t("hw_col_caps"),
            t("hw_col_status"),
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 1)

        # İlerleme Çubuğu & Durum
        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet(f"font-size: 12px; color: {p['assistant_color']};")
        layout.addWidget(self.lbl_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        # Alt Butonlar
        footer = QHBoxLayout()
        self.btn_install = QPushButton(t("hw_install_btn"))
        self.btn_install.setStyleSheet(
            f"background-color: {p['accent']}; color: #FFFFFF; padding: 7px 16px; font-weight: bold;"
        )
        self.btn_install.clicked.connect(self._start_install_selected)
        footer.addWidget(self.btn_install)

        footer.addStretch()
        self.btn_close = QPushButton(t("hw_close"))
        self.btn_close.clicked.connect(self.accept)
        footer.addWidget(self.btn_close)
        layout.addLayout(footer)

    def _is_model_installed(self, model_id: str) -> bool:
        low = str(model_id or "").strip().lower()
        opt_low = derive_opt_target_name(low).lower()
        return low in self._installed_set or opt_low in self._installed_set

    def _tier_color(self, tier: str) -> QColor:
        if tier == "optimal_gpu":
            return QColor("#4EC9B0")
        if tier == "compatible_hybrid":
            return QColor("#569CD6")
        if tier == "borderline":
            return QColor("#E5C07B")
        return QColor("#FF6B6B")

    def _populate_table(self):
        target_ctx = int(self.cmb_ctx.currentData() or 8192)
        local_models = self.catalog_manager.list_models(local_only=True)
        self._scored_rows = recommend_local_models(
            self.profile,
            local_models,
            target_ctx=target_ctx,
            lang=get_language(),
            uncensored_only=self.cb_uncensored.isChecked(),
            compatible_only=self.cb_compatible.isChecked(),
        )

        self.table.setRowCount(len(self._scored_rows))
        for row_idx, item in enumerate(self._scored_rows):
            mem = item["memory"]
            name_text = item.get("display_name") or item.get("model_id", "")
            if item.get("uncensored"):
                name_text = f"🔓 {name_text}"

            params_text = item["moe_note"] if item.get("moe_note") else f"{mem['params_total_b']}B ({mem['quant']})"
            mem_text = f"{mem['weights_gb']:.1f} + {mem['kv_cache_gb']:.1f} KV = {mem['total_required_gb']:.1f} GB"
            fit_text = f"{item['tier_label']} ({item['score']})"
            caps_text = ", ".join(item.get("capabilities", [])[:4])
            status_text = t("hw_status_installed") if self._is_model_installed(item.get("model_id", "")) else t("hw_status_available")

            vals = [name_text, params_text, mem_text, fit_text, caps_text, status_text]
            for col_idx, text in enumerate(vals):
                cell = QTableWidgetItem(text)
                if col_idx == 3:
                    cell.setForeground(self._tier_color(item["tier"]))
                self.table.setItem(row_idx, col_idx, cell)

        if self._scored_rows:
            self.table.selectRow(0)

    def _start_catalog_sync(self):
        if self._sync_worker is not None and self._sync_worker.isRunning():
            return
        self.btn_sync.setEnabled(False)
        self.lbl_status.setText(t("hw_sync_running"))
        worker = CatalogSyncWorker(self.catalog_manager)
        self._sync_worker = worker
        worker.synced.connect(self._on_catalog_synced)
        worker.failed.connect(self._on_catalog_sync_failed)
        worker.start()

    def _on_catalog_synced(self, res: dict):
        self.btn_sync.setEnabled(True)
        meta = self.catalog_manager.get_meta()
        self.lbl_status.setText(
            t("hw_sync_done", total=meta["total_count"], local=meta["local_count"], cloud=meta["cloud_count"])
        )
        self._populate_table()

    def _on_catalog_sync_failed(self, err: str):
        self.btn_sync.setEnabled(True)
        self.lbl_status.setText(err)

    def _start_install_selected(self):
        if self._install_worker is not None and self._install_worker.isRunning():
            return
        row = self.table.currentRow()
        if row < 0 or row >= len(self._scored_rows):
            QMessageBox.information(self, t("hw_dialog_title"), t("hw_select_first"))
            return

        selected = self._scored_rows[row]
        target_ctx = int(self.cmb_ctx.currentData() or 8192)
        self.btn_install.setEnabled(False)
        self.btn_sync.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.show()

        worker = ModelInstallWorker(selected, self.registry, target_ctx=target_ctx)
        self._install_worker = worker
        worker.progress.connect(self._on_install_progress)
        worker.completed.connect(self._on_install_completed)
        worker.failed.connect(self._on_install_failed)
        worker.start()

    def _on_install_progress(self, pct: int, msg: str):
        self.progress_bar.setValue(max(0, min(100, pct)))
        self.lbl_status.setText(msg)

    def _on_install_completed(self, saved_entry: dict):
        self.btn_install.setEnabled(True)
        self.btn_sync.setEnabled(True)
        self.progress_bar.setValue(100)
        self._installed_set = list_installed_ollama_models()
        self._populate_table()
        self.lbl_status.setText(t("hw_install_success", name=saved_entry.get("display_name", "")))
        self.model_installed.emit(saved_entry)

    def _on_install_failed(self, err: str):
        self.btn_install.setEnabled(True)
        self.btn_sync.setEnabled(True)
        self.lbl_status.setText(t("hw_install_fail", error=err))
        QMessageBox.warning(self, t("hw_dialog_title"), t("hw_install_fail", error=err))

    def closeEvent(self, event):
        if self._install_worker is not None:
            iw = self._install_worker
            self._install_worker = None
            for sig, slot in (
                (iw.progress, self._on_install_progress),
                (iw.completed, self._on_install_completed),
                (iw.failed, self._on_install_failed),
            ):
                try:
                    sig.disconnect(slot)
                except Exception:
                    pass
            if iw.isRunning():
                iw.request_cancel(force_kill=False)
                iw.wait(1000)
            if iw.isRunning():
                iw.request_cancel(force_kill=True)
                iw.wait(500)
            if iw.isRunning():
                _retire_running_worker(iw)
            else:
                iw.deleteLater()

        if self._sync_worker is not None:
            sw = self._sync_worker
            self._sync_worker = None
            for sig, slot in (
                (sw.synced, self._on_catalog_synced),
                (sw.failed, self._on_catalog_sync_failed),
            ):
                try:
                    sig.disconnect(slot)
                except Exception:
                    pass
            if sw.isRunning():
                sw.wait(1000)
            if sw.isRunning():
                _retire_running_worker(sw)
            else:
                sw.deleteLater()
        super().closeEvent(event)
