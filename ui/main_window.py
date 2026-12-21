from PySide6.QtWidgets import QInputDialog, QMainWindow, QMenu, QMessageBox, QTabWidget, QWidget, QVBoxLayout, QSplitter
from PySide6.QtCore import Qt, QMutex, QThread, QWaitCondition, Signal
from PySide6.QtGui import QIcon, QShortcut, QKeySequence
import html as html_lib
import os
import re
import threading

from ui.activity_panel import ActivityPanel
from ui.effort_slider import EffortSlider
from ui.terminal_panel import TerminalPanel
from ui.window_actions import (
    open_checkpoint_rollback_dialog as _action_open_rollback,
    open_guide_dialog as _action_open_guide,
    open_latest_diff_tab as _action_open_diff,
    open_model_context_dialog as _action_open_model_ctx,
    prune_ghost_models_quick as _action_prune_ghosts,
)
from ui.workspace_tree import WorkspaceTree
from ui.chat_panel import ChatPanel
from ui.add_key_dialog import AddKeyDialog
from ui.command_palette import CommandPaletteDialog
from ui.hardware_recommender_dialog import HardwareRecommenderDialog
from ui.mcp_manager_dialog import MCPManagerDialog
from ui.model_manager_dialog import ModelManagerDialog
from ui.oobe_wizard import OOBEWizard
from ui.settings_dialog import SettingsDialog
from ui.theme_manager import THEMES, apply_settings_to_app, clamp_window_to_screen, get_theme
from ui.tool_approval_dialog import ToolApprovalDialog
from core.agent import OmniAgent, OLLAMA_MODEL_MAPPING
from core.catalog import CatalogManager, has_any_cloud_api_key
from core.i18n import get_language, set_language, t
from core.paths import (
    CHATS_DIR as _CHATS_PATH,
    LOGS_DIR as _LOGS_PATH,
    PROJECT_ROOT as _PROJ_PATH,
    REPOS_DIR as _REPOS_PATH,
    get_app_icon_path,
)
from core.settings import SettingsManager

# Mutlak ve PyInstaller frozen-uyumlu dizinler — workspace değişiminden etkilenmez
PROJECT_ROOT = str(_PROJ_PATH)
CHATS_DIR = str(_CHATS_PATH)
LOGS_DIR = str(_LOGS_PATH)
REPOS_DIR = str(_REPOS_PATH)


class TaskWorker(QThread):
    """OCR ve git clone gibi uzun I/O işlemlerini GUI ana döngüsünü bloklamadan yürütür."""
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self):
        try:
            res = self._fn(*self._args, **self._kwargs)
            self.completed.emit(res)
        except Exception as e:
            self.failed.emit(str(e))


class AgentWorker(QThread):
    """
    Arayüzün donmaması için model iletişimini (ReAct döngüsünü)
    arka planda yürüten Worker Thread sınıfı.
    Full Ask modunda QMutex + QWaitCondition ile deadlock'sız GUI onayı bekler.
    """
    finished = Signal(str)
    error = Signal(str)
    status = Signal(str)
    approval_requested = Signal(str, object)
    ask_user_requested = Signal(str, str, object)
    stream_delta = Signal(str, str)
    activity_event = Signal(str, str, object)
    terminal_output = Signal(object)
    stopped = Signal()

    def __init__(self, agent: OmniAgent, message: str):
        super().__init__()
        self.agent = agent
        self.message = message
        self._cancel_event = threading.Event()
        self._approval_mutex = QMutex()
        self._approval_cond = QWaitCondition()
        self._approval_pending = False
        self._approval_result = False

    def cancel(self):
        """İşbirlikçi iptal sinyali gönderir ve bekleyen Full Ask / ask_user isteklerini uyandırır."""
        self._cancel_event.set()
        try:
            self.agent.ask_user_broker.cancel_all()
        except Exception:
            pass
        self._approval_mutex.lock()
        try:
            self._approval_result = False
            self._approval_pending = False
            self._approval_cond.wakeAll()
        finally:
            self._approval_mutex.unlock()

    def request_approval(self, tool_name: str, parameters: dict) -> bool:
        """Worker thread'den ana GUI thread'inde ToolApprovalDialog açılmasını isteyip güvenle bekler."""
        if self._cancel_event.is_set():
            return False
        self._approval_mutex.lock()
        try:
            if self._cancel_event.is_set():
                return False
            self._approval_pending = True
            self._approval_result = False
            self.approval_requested.emit(tool_name, dict(parameters or {}))
            while self._approval_pending and not self._cancel_event.is_set():
                self._approval_cond.wait(self._approval_mutex, 250)
            return bool(self._approval_result) and not self._cancel_event.is_set()
        finally:
            self._approval_pending = False
            self._approval_mutex.unlock()

    def resolve_approval(self, approved: bool):
        """Ana GUI thread'inden onay sonucunu iletip bekleyen worker thread'i uyandırır."""
        self._approval_mutex.lock()
        try:
            self._approval_result = bool(approved)
            self._approval_pending = False
            self._approval_cond.wakeAll()
        finally:
            self._approval_mutex.unlock()

    def run(self):
        import time
        try:
            start_time = time.time()
            self.agent.status_callback = lambda msg: (
                None if self._cancel_event.is_set() else self.status.emit(msg)
            )
            self.agent.set_approval_callback(self.request_approval)
            self._ask_cb = lambda req: (
                None
                if self._cancel_event.is_set()
                else self.ask_user_requested.emit(
                    str(req.get("request_id", "")),
                    str(req.get("question", "")),
                    list(req.get("options") or []),
                )
            )
            self.agent.set_ask_user_callback(self._ask_cb)
            self._stream_cb = lambda kind, delta: (
                None if self._cancel_event.is_set() else self.stream_delta.emit(str(kind), str(delta))
            )
            self._activity_cb = lambda kind, msg, meta: (
                self.activity_event.emit(str(kind), str(msg), dict(meta or {}))
            )
            self._term_cb = lambda res: self.terminal_output.emit(dict(res or {}))
            self.agent.stream_callback = self._stream_cb
            self.agent.activity_callback = self._activity_cb
            self.agent.terminal_output_callback = self._term_cb
            response = self.agent.chat(self.message, cancel_event=self._cancel_event)
            if self._cancel_event.is_set():
                return
            elapsed = time.time() - start_time
            # Gerçek geçen süreyi gizli etiketle ekle
            response += f"\n<meta_time>{elapsed}</meta_time>"
            self.finished.emit(response)
        except Exception as e:
            if self._cancel_event.is_set():
                return
            error_msg = str(e)
            if "connection" in error_msg.lower() or "connect" in error_msg.lower():
                error_msg = t("ollama_connect_err")

            # Hata logunu mutlak logs/ dizinine kaydet
            try:
                os.makedirs(LOGS_DIR, exist_ok=True)
                with open(os.path.join(LOGS_DIR, "error_log.txt"), "a", encoding="utf-8") as f:
                    f.write(f"HATA: {error_msg}\n")
            except Exception:
                pass

            self.error.emit(error_msg)
        finally:
            if self.agent.approval_callback == self.request_approval:
                self.agent.set_approval_callback(None)
            if hasattr(self, "_ask_cb") and self.agent._ask_user_callback == self._ask_cb:
                self.agent.set_ask_user_callback(None)
            if hasattr(self, "_stream_cb") and self.agent.stream_callback == self._stream_cb:
                self.agent.stream_callback = None
            if hasattr(self, "_activity_cb") and self.agent.activity_callback == self._activity_cb:
                self.agent.activity_callback = None
            if hasattr(self, "_term_cb") and self.agent.terminal_output_callback == self._term_cb:
                self.agent.terminal_output_callback = None
            self.stopped.emit()


class MainWindow(QMainWindow):
    def __init__(
        self,
        initial_workspace: str | None = None,
        settings_manager: SettingsManager | None = None,
        mock_ai: bool = False,
    ):
        super().__init__()
        self.settings_manager = settings_manager or SettingsManager()
        self.setWindowTitle(t("app_title"))
        icon_path = get_app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(str(icon_path)))
        self.setWindowFlags(
            (self.windowFlags() & ~Qt.FramelessWindowHint)
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowMaximizeButtonHint
            | Qt.WindowCloseButtonHint
        )
        self.setMinimumSize(640, 480)
        clamp_window_to_screen(self, 1200, 800)

        # Aktif ve iptal edilip kapanmayı bekleyen worker referansları (GC crash koruması)
        self._worker: AgentWorker | None = None
        self._retired_workers: list[AgentWorker] = []
        self._bg_tasks: list[TaskWorker] = []
        self._active_approval_dialog: ToolApprovalDialog | None = None
        self._active_ask_dialog: QInputDialog | None = None

        # Ajan Motorunu ve 2025-2026 Katalog Yöneticisini Başlat
        self.agent = OmniAgent(mock_ai=mock_ai)
        self.agent.chats_dir = CHATS_DIR  # Mutlak yol enjeksiyon
        self.catalog_manager = CatalogManager()
        self._startup_fallback_model_name: str | None = None
        try:
            self._startup_pruned_builtins = self.agent.model_registry.prune_unconfigured_builtins(
                ollama_mapping=OLLAMA_MODEL_MAPPING
            )
        except Exception:
            self._startup_pruned_builtins = {"removed": [], "removed_count": 0, "remaining_count": 0}

        self.init_ui()
        if self._startup_pruned_builtins.get("removed_count", 0) > 0:
            pruned_n = int(self._startup_pruned_builtins["removed_count"])
            self.activity_panel.record_event(
                "models",
                f"Auto-pruned {pruned_n} unconfigured builtin model(s).",
                {"removed_count": pruned_n},
            )
        self.setup_shortcuts()
        self.setup_integrations()

        # Kalıcı kişiselleştirme ayarlarını (tema, dil, font, isim) canlı uygula
        from PySide6.QtWidgets import QApplication
        apply_settings_to_app(QApplication.instance(), self.settings_manager.get_all(), window=self)

        # Karşılama mesajı (kişiselleştirilmiş isimle)
        self._append_welcome_message()
        if self._startup_fallback_model_name:
            self.chat_panel.append_message(
                t("system_sender"),
                t("catalog_local_fallback_notice", name=html_lib.escape(self._startup_fallback_model_name)),
                is_user=False,
                allow_html=True,
            )

        # CLI'dan (omniagent /hedef/yol veya --workspace) gelen klasöre açılışta bağlan
        if initial_workspace and os.path.isdir(initial_workspace):
            resolved = str(self.agent.set_workspace(initial_workspace))
            self.workspace_tree.set_root(resolved)
            safe_dir = html_lib.escape(resolved)
            self.chat_panel.append_message(
                t("system_sender"),
                t("workspace_attached", path=safe_dir),
                is_user=False,
                allow_html=True,
            )

    # ──────────────────────────────────────────
    # UI KURULUMU
    # ──────────────────────────────────────────
    def closeEvent(self, event):
        from PySide6.QtWidgets import QApplication
        self._stop_worker(wait_ms=2000)
        for retired in list(self._retired_workers):
            if retired.isRunning():
                retired.cancel()
                retired.wait(1000)
        for task in list(self._bg_tasks):
            if task.isRunning():
                task.wait(2000)
        try:
            if hasattr(self, "terminal_panel"):
                self.terminal_panel.shutdown()
        except Exception:
            pass
        try:
            self.agent.mcp_manager.shutdown_all()
        except Exception:
            pass
        QApplication.quit()
        event.accept()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)

        # Effort Slider & 3 Yürütme Modu (Turbo / Full Ask / Read-Only)
        self.effort_slider = EffortSlider()
        self.effort_slider.effort_changed.connect(self.agent.set_effort)
        self.effort_slider.execution_mode_changed.connect(self.on_execution_mode_changed)

        # Ana Bölücü (Sol: Dizin, Sağ: Sekmeli Çalışma Alanı)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setChildrenCollapsible(True)
        self._main_splitter = splitter
        _init_p = get_theme(self.settings_manager.get("theme", "dark_obsidian"))
        splitter.setStyleSheet(f"QSplitter::handle {{ background-color: {_init_p['border_subtle']}; }}")

        # Sol Panel (Workspace Tree) - Başlangıçta boş başlatılır (otomatik yükleme kaldırıldı)
        self.workspace_tree = WorkspaceTree(None)
        self.workspace_tree.setMinimumWidth(140)
        splitter.addWidget(self.workspace_tree)

        # Merkez Panel (Chat Panel)
        self.chat_panel = ChatPanel()
        self.chat_panel.send_requested.connect(self.process_message)
        self.chat_panel.stop_requested.connect(self.stop_active_request)

        # Effort slider'ı, dinamik Model Seçiciyi, Modeller & API ve Ayarlar butonlarını chat_panel içine ekle
        from PySide6.QtWidgets import QHBoxLayout, QComboBox, QLabel, QPushButton

        effort_container = QHBoxLayout()
        effort_container.setContentsMargins(0, 0, 0, 0)

        self.lbl_model = QLabel(t("active_model"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(90)
        self.model_combo.setContextMenuPolicy(Qt.CustomContextMenu)
        self.model_combo.customContextMenuRequested.connect(self._show_model_combo_context_menu)

        self.btn_model_memory = QPushButton("🧠")
        self.btn_model_memory.setFixedWidth(30)
        self.btn_model_memory.setToolTip(t("model_memory_ctx_tooltip"))
        self.btn_model_memory.clicked.connect(self.open_model_context_dialog)

        self.btn_delete_model = QPushButton("🗑️")
        self.btn_delete_model.setFixedWidth(30)
        self.btn_delete_model.setToolTip(t("delete_active_model_tooltip"))
        self.btn_delete_model.clicked.connect(lambda: self.delete_active_model(confirm=True))

        self.btn_add_key = QPushButton(t("btn_add_key"))
        self.btn_add_key.setToolTip(t("add_key_subtitle"))
        self.btn_add_key.clicked.connect(self.open_add_key_dialog)

        self.btn_manage_models = QPushButton(t("btn_models_api"))
        self.btn_manage_models.setToolTip(t("btn_models_api_tooltip"))
        self.btn_manage_models.clicked.connect(self.open_model_manager)

        self.btn_tools = QPushButton(t("btn_tools_menu"))
        self.btn_tools.setToolTip(t("btn_tools_tooltip"))
        self.tools_menu = QMenu(self)
        self.act_hw_recommend = self.tools_menu.addAction(f"{t('btn_hw_recommend')} (Ctrl+H)")
        self.act_hw_recommend.triggered.connect(self.open_hardware_recommender)
        self.act_mcp_manager = self.tools_menu.addAction(f"{t('btn_mcp')} (Ctrl+K)")
        self.act_mcp_manager.triggered.connect(self.open_mcp_manager)
        self.act_prune_ghosts = self.tools_menu.addAction(t("btn_prune_ghosts"))
        self.act_prune_ghosts.triggered.connect(self.prune_ghost_models_quick)
        self.tools_menu.addSeparator()
        self.act_cmd_palette = self.tools_menu.addAction(t("btn_cmd_palette"))
        self.act_cmd_palette.triggered.connect(self.open_command_palette)
        self.btn_tools.setMenu(self.tools_menu)

        self.btn_lang = QPushButton("🌐 EN")
        self.btn_lang.setToolTip(t("btn_lang_toggle_tooltip"))
        self.btn_lang.clicked.connect(self.toggle_language_live)

        self.btn_settings = QPushButton(t("btn_settings"))
        self.btn_settings.setToolTip(t("btn_settings_tooltip"))
        self.btn_settings.clicked.connect(self.open_settings_dialog)

        self.btn_guide = QPushButton(t("btn_guide"))
        self.btn_guide.setToolTip(t("btn_guide_tooltip"))
        self.btn_guide.clicked.connect(self.open_guide_dialog)

        self._refresh_model_combo(preserve_active=False)
        self.model_combo.currentIndexChanged.connect(self.on_model_changed)

        self.effort_slider.set_model_selector(
            self.lbl_model,
            self.model_combo,
            btn_model_memory=self.btn_model_memory,
            btn_delete_model=self.btn_delete_model,
            btn_add_key=self.btn_add_key,
            btn_manage=self.btn_manage_models,
            btn_tools=self.btn_tools,
            btn_lang=self.btn_lang,
            btn_settings=self.btn_settings,
            btn_guide=self.btn_guide,
        )
        effort_container.addWidget(self.effort_slider)
        self.chat_panel.layout().insertLayout(1, effort_container)

        # Açılışta arayüzdeki seçili modeli ajan motoru ile senkronize et;
        # cache/keys.json içinde bulut API anahtarı yoksa yerel Ollama'ya otomatik geç.
        self._apply_model_at_index(self.model_combo.currentIndex(), announce=False)
        self._ensure_local_fallback_if_no_cloud_keys()

        # Right-side streamlined workspace: Chat | Activity | Terminal
        self.activity_panel = ActivityPanel(parent=self)
        self.activity_panel.rollback_requested.connect(self.open_checkpoint_rollback_dialog)

        self.terminal_panel = TerminalPanel(parent=self)

        self.workspace_tabs = QTabWidget()
        self.workspace_tabs.setMinimumWidth(300)
        self.workspace_tabs.addTab(self.chat_panel, t("tab_chat"))
        self.workspace_tabs.addTab(self.activity_panel, t("tab_activity"))
        self.workspace_tabs.addTab(self.terminal_panel, t("tab_terminal"))
        self.workspace_tabs.setCurrentIndex(0)

        splitter.addWidget(self.workspace_tabs)
        splitter.setSizes([260, 940])
        main_layout.addWidget(splitter)

    def _append_welcome_message(self):
        user_name = str(self.settings_manager.get("user_name", "") or "").strip()
        if user_name:
            msg = t("welcome_named", name=html_lib.escape(user_name))
        else:
            msg = t("welcome_generic")
        self.chat_panel.append_message(t("system_sender"), msg, is_user=False, allow_html=True)

    def apply_personalization(self, settings: dict, theme: dict | None = None):
        """Dil, tema, UI/kod yazı tipi, donanım profili ve kullanıcı adını anında uygular."""
        p = theme or get_theme(settings.get("theme", "dark_obsidian"))
        active_lang = str(settings.get("language", "EN") or "EN").strip().upper()
        set_language(active_lang)
        self.agent.set_language(active_lang)
        self.agent.set_hardware_tuning(settings.get("auto_tuned_hardware"))
        if "auto_verify_enabled" in settings:
            self.agent.auto_verify_enabled = bool(settings.get("auto_verify_enabled"))
        prev_defaults = getattr(self, "_last_applied_defaults", None)
        cur_defaults = (
            settings.get("default_effort"),
            settings.get("default_execution_mode"),
        )
        if prev_defaults != cur_defaults:
            if cur_defaults[0]:
                self.agent.set_effort(str(cur_defaults[0]))
            if cur_defaults[1]:
                self.agent.set_execution_mode(str(cur_defaults[1]))
            self._last_applied_defaults = cur_defaults
        self.effort_slider.sync_state(self.agent.effort_level, self.agent.execution_mode)
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.set_read_only_blocked(self.agent.execution_mode == "Read-Only")
        self.setWindowTitle(t("app_title"))

        self.lbl_model.setText(t("active_model"))
        if self.model_combo.count() == 1 and self.model_combo.itemData(0, Qt.UserRole) is None:
            self.model_combo.setItemText(0, t("no_models_placeholder"))
        self.btn_model_memory.setToolTip(t("model_memory_ctx_tooltip"))
        self.btn_delete_model.setToolTip(t("delete_active_model_tooltip"))
        self.btn_add_key.setText(t("btn_add_key"))
        self.btn_add_key.setToolTip(t("add_key_subtitle"))
        self.btn_manage_models.setText(t("btn_models_api"))
        self.btn_manage_models.setToolTip(t("btn_models_api_tooltip"))
        self.btn_tools.setText(t("btn_tools_menu"))
        self.btn_tools.setToolTip(t("btn_tools_tooltip"))
        self.act_hw_recommend.setText(f"{t('btn_hw_recommend')} (Ctrl+H)")
        self.act_mcp_manager.setText(f"{t('btn_mcp')} (Ctrl+K)")
        self.act_prune_ghosts.setText(t("btn_prune_ghosts"))
        self.act_cmd_palette.setText(t("btn_cmd_palette"))
        if hasattr(self, "btn_lang"):
            self.btn_lang.setText(f"🌐 {active_lang}")
            self.btn_lang.setToolTip(t("btn_lang_toggle_tooltip"))
        self.btn_settings.setText(t("btn_settings"))
        self.btn_settings.setToolTip(t("btn_settings_tooltip"))
        self.btn_guide.setText(t("btn_guide"))
        self.btn_guide.setToolTip(t("btn_guide_tooltip"))

        toolbar_btn_qss = f"""
            QPushButton {{
                background-color: {p['bg_button']}; color: {p['text_strong']};
                border: 1px solid {p['border']}; border-radius: 4px;
                padding: 3px 8px; font-size: 11px; font-weight: bold;
            }}
            QPushButton:hover {{ background-color: {p['bg_button_hover']}; border-color: {p['assistant_color']}; }}
            QPushButton:disabled {{ color: {p['text_muted']}; border-color: {p['border_subtle']}; }}
        """
        menu_qss = f"""
            QMenu {{
                background-color: {p['bg_surface']}; color: {p['text_primary']};
                border: 1px solid {p['border']}; padding: 4px;
            }}
            QMenu::item {{ padding: 5px 14px; border-radius: 3px; }}
            QMenu::item:selected {{ background-color: {p['bg_selection']}; }}
            QMenu::separator {{ height: 1px; background: {p['border_subtle']}; margin: 4px 6px; }}
        """
        self.btn_add_key.setStyleSheet(
            f"QPushButton {{ background-color: {p['accent']}; color: #FFFFFF; "
            f"border: 1px solid {p['border']}; border-radius: 4px; padding: 3px 8px; font-size: 11px; font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: {p['accent_hover']}; }}"
        )
        self.btn_model_memory.setStyleSheet(
            f"QPushButton {{ background-color: {p['bg_button']}; color: {p['text_strong']}; "
            f"border: 1px solid {p['border']}; border-radius: 4px; padding: 3px 4px; font-size: 11px; }}"
            f"QPushButton:hover {{ background-color: {p['bg_button_hover']}; border-color: {p['assistant_color']}; }}"
            f"QPushButton:disabled {{ color: {p['text_muted']}; border-color: {p['border_subtle']}; }}"
        )
        self.btn_delete_model.setStyleSheet(
            f"QPushButton {{ background-color: {p['bg_button']}; color: {p['text_strong']}; "
            f"border: 1px solid {p['border']}; border-radius: 4px; padding: 3px 4px; font-size: 11px; }}"
            f"QPushButton:hover {{ background-color: #B71C1C; color: #FFFFFF; border-color: #E53935; }}"
            f"QPushButton:disabled {{ color: {p['text_muted']}; border-color: {p['border_subtle']}; }}"
        )
        self.btn_manage_models.setStyleSheet(toolbar_btn_qss)
        self.btn_tools.setStyleSheet(toolbar_btn_qss)
        self.tools_menu.setStyleSheet(menu_qss)
        if hasattr(self, "btn_lang"):
            self.btn_lang.setStyleSheet(toolbar_btn_qss)
        self.btn_settings.setStyleSheet(toolbar_btn_qss)
        self.btn_guide.setStyleSheet(toolbar_btn_qss)
        self.model_combo.setStyleSheet(
            f"background-color: {p['bg_surface']}; color: {p['text_strong']}; "
            f"border: 1px solid {p['border']}; border-radius: 4px; padding: 2px 10px;"
        )

        self.chat_panel.apply_personalization(settings, p)
        self.workspace_tree.apply_personalization(settings, p)
        self.effort_slider.apply_personalization(settings, p)
        if hasattr(self, "_main_splitter"):
            self._main_splitter.setStyleSheet(f"QSplitter::handle {{ background-color: {p['border_subtle']}; }}")
        if hasattr(self, "workspace_tabs"):
            self.workspace_tabs.setTabText(0, t("tab_chat"))
            self.workspace_tabs.setTabText(1, t("tab_activity"))
            self.workspace_tabs.setTabText(2, t("tab_terminal"))
        if hasattr(self, "activity_panel"):
            self.activity_panel.apply_personalization(settings, p)
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.apply_personalization(settings, p)

        # Sohbet geçmişi varsa yeni tema/kod fontu/isimle anında yeniden render et
        if self.agent.conversation_history:
            self.reload_chat_ui()

    def toggle_language_live(self) -> str:
        """One-click live EN <-> TR interface toggle (persisted immediately)."""
        from PySide6.QtWidgets import QApplication

        cur = str(self.settings_manager.get("language", "EN") or "EN").strip().upper()
        nxt = "TR" if cur == "EN" else "EN"
        saved = self.settings_manager.update({"language": nxt})
        apply_settings_to_app(QApplication.instance(), saved, window=self)
        self.update_monitor()
        return nxt

    def open_settings_dialog(self):
        """Kişiselleştirme, OOBE yeniden başlatma ve Factory Reset penceresini (Ctrl+,) açar."""
        from PySide6.QtWidgets import QApplication

        dialog = SettingsDialog(self.settings_manager, parent=self)
        dialog.live_settings_changed.connect(
            lambda live_cfg: apply_settings_to_app(QApplication.instance(), live_cfg, window=self)
        )
        dialog.settings_updated.connect(self._on_settings_updated)
        dialog.factory_reset_completed.connect(self._on_factory_reset_completed)
        dialog.reopen_oobe_requested.connect(self.reopen_oobe_wizard)
        dialog.exec()

    def _on_factory_reset_completed(self, _res: dict):
        self._stop_worker()
        self.agent.model_registry.reload()
        self.agent.reload_api_keys()
        self.catalog_manager.load()
        self.agent.mcp_manager.load()
        self._refresh_model_combo(preserve_active=False)
        self._apply_model_at_index(self.model_combo.currentIndex(), announce=False)
        self.agent.reset_conversation()
        self.workspace_tree.refresh_chat_list()

    def reopen_oobe_wizard(self):
        """Tam ekran 3 adımlı OOBE ilk kurulum sihirbazını yeniden açar ve sonuçları canlı uygular."""
        from PySide6.QtWidgets import QApplication
        wizard = OOBEWizard(
            self.settings_manager,
            model_registry=self.agent.model_registry,
            catalog_manager=self.catalog_manager,
            fullscreen=False,
            parent=self,
        )
        wizard.exec()
        self.agent.model_registry.reload()
        self.agent.reload_api_keys()
        self._refresh_model_combo(preserve_active=True)
        self._apply_model_at_index(self.model_combo.currentIndex(), announce=False)
        apply_settings_to_app(QApplication.instance(), self.settings_manager.get_all(), window=self)
        self.update_monitor()

    def build_command_palette_entries(self) -> list[dict]:
        """Ctrl+P Komut Paleti için canlı model, mod, tema, MCP ve araç komut listesini oluşturur."""
        from PySide6.QtWidgets import QApplication
        entries: list[dict] = []

        # Yürütme Modları (her dilde İngilizce)
        for mode_name in ("Turbo", "Full Ask", "Read-Only"):
            entries.append({
                "category": "Mode",
                "label": f"Switch Execution Mode → {mode_name}",
                "keywords": f"execution mode {mode_name} security permission",
                "action": lambda m=mode_name: (
                    self.effort_slider.sync_state(self.agent.effort_level, m),
                    self.on_execution_mode_changed(m),
                ),
            })

        # Aktif Model Değiştirme
        for idx in range(self.model_combo.count()):
            m_label = self.model_combo.itemText(idx)
            entries.append({
                "category": "Model",
                "label": f"Use Model → {m_label}",
                "keywords": f"model llm switch {m_label}",
                "action": lambda i=idx: self.model_combo.setCurrentIndex(i),
            })

        # Çekirdek IDE Eylemleri
        entries.extend([
            {"category": "Action", "label": "🔑 + Add Key (Auto-Detect Provider)", "keywords": "api key add cloud", "action": self.open_add_key_dialog},
            {"category": "Action", "label": "🧠 Edit Active Model Memory & Context (Ctrl+E)", "keywords": "memory context num_ctx system prompt temperature", "action": self.open_model_context_dialog},
            {"category": "Action", "label": "⚙️ Models & API Manager (Ctrl+M)", "keywords": "models api keys catalog", "action": self.open_model_manager},
            {"category": "Action", "label": "🖥️ Hardware Model Recommender (Ctrl+H)", "keywords": "hardware ram vram local ollama pull", "action": self.open_hardware_recommender},
            {"category": "Action", "label": "⚙️ MCP Server Manager (Ctrl+K)", "keywords": "mcp ghidra frida radare2 hexstrike wiremcp", "action": self.open_mcp_manager},
            {"category": "Action", "label": "🎨 Personalization & Settings (Ctrl+,)", "keywords": "settings language font factory reset", "action": self.open_settings_dialog},
            {"category": "Action", "label": "🌐 Toggle Language (EN ⇄ TR)", "keywords": "language english turkish tr en locale", "action": self.toggle_language_live},
            {"category": "Action", "label": "📂 Open Host PC Workspace Folder", "keywords": "workspace folder project open", "action": self.change_workspace},
            {"category": "Action", "label": "➕ New Chat", "keywords": "new chat clear session", "action": self.new_chat},
            {"category": "Action", "label": "🔄 Re-run Welcome Setup (OOBE)", "keywords": "oobe welcome onboarding wizard", "action": self.reopen_oobe_wizard},
            {"category": "Action", "label": "🧹 Prune Ghost Models", "keywords": "ghost prune clean unused ollama api key", "action": self.prune_ghost_models_quick},
            {"category": "Action", "label": "❓ User Guide (F1)", "keywords": "help guide manual documentation shortcuts", "action": self.open_guide_dialog},
        ])

        # Canlı Tema Değiştirme
        for tid, tdata in THEMES.items():
            entries.append({
                "category": "Theme",
                "label": f"Switch Theme → {tdata['name']}",
                "keywords": f"theme color appearance {tid} {tdata['name']}",
                "action": lambda theme_key=tid: apply_settings_to_app(
                    QApplication.instance(),
                    self.settings_manager.update({"theme": theme_key}),
                    window=self,
                ),
            })

        return entries

    def open_command_palette(self):
        """Antigravity / VS Code tarzı hızlı Komut Paletini (Ctrl+P) açar."""
        theme_id = str(self.settings_manager.get("theme", "dark_obsidian"))
        dlg = CommandPaletteDialog(
            commands=self.build_command_palette_entries(),
            theme_id=theme_id,
            parent=self,
        )
        dlg.exec()

    def _on_settings_updated(self, new_settings: dict):
        from PySide6.QtWidgets import QApplication
        apply_settings_to_app(QApplication.instance(), new_settings, window=self)
        self.chat_panel.append_message(
            t("system_sender"),
            t("settings_applied"),
            is_user=False,
        )

    def _refresh_model_combo(self, preserve_active: bool = True):
        """ModelRegistry üzerindeki tüm modelleri anında model_combo listesine yansıtır (boş listeyi destekler)."""
        prev_id = self.model_combo.currentData(Qt.UserRole) if preserve_active and self.model_combo.count() > 0 else self.agent.active_model_entry_id
        models = self.agent.model_registry.list_models()

        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        if not models:
            self.model_combo.addItem(t("no_models_placeholder"), None)
            self.model_combo.setCurrentIndex(0)
            self.agent.active_model_entry_id = None
            self.model_combo.blockSignals(False)
            if hasattr(self, "btn_model_memory"):
                self.btn_model_memory.setEnabled(False)
            if hasattr(self, "btn_delete_model"):
                self.btn_delete_model.setEnabled(False)
            return

        selected_idx = 0
        for idx, entry in enumerate(models):
            self.model_combo.addItem(entry["display_name"], entry["id"])
            if prev_id and entry["id"] == prev_id:
                selected_idx = idx
        self.model_combo.setCurrentIndex(selected_idx)
        self.model_combo.blockSignals(False)
        if hasattr(self, "btn_model_memory"):
            self.btn_model_memory.setEnabled(True)
        if hasattr(self, "btn_delete_model"):
            self.btn_delete_model.setEnabled(True)

    def _show_model_combo_context_menu(self, position):
        menu = QMenu(self)
        entry_id = self.model_combo.currentData(Qt.UserRole)
        act_edit = menu.addAction(t("ctx_edit_active_model"))
        act_edit.setEnabled(bool(entry_id))
        act_delete = menu.addAction(t("ctx_delete_selected_model"))
        act_delete.setEnabled(bool(entry_id))
        act_manage = menu.addAction(t("ctx_open_model_manager"))
        chosen = menu.exec(self.model_combo.mapToGlobal(position))
        if chosen == act_edit:
            self.open_model_context_dialog()
        elif chosen == act_delete:
            self.delete_active_model(confirm=True)
        elif chosen == act_manage:
            self.open_model_manager()

    def open_model_context_dialog(self) -> bool:
        return _action_open_model_ctx(self)

    def delete_active_model(self, confirm: bool = True) -> bool:
        """Deletes the currently selected active model from ModelRegistry and refreshes UI."""
        entry_id = self.model_combo.currentData(Qt.UserRole)
        if not entry_id:
            return False
        entry = self.agent.model_registry.get_model(entry_id)
        display_name = entry["display_name"] if entry else self.model_combo.currentText()
        if confirm:
            reply = QMessageBox.question(
                self,
                t("delete_active_model_title"),
                t("delete_active_model_confirm", name=display_name),
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return False

        deleted = self.agent.model_registry.delete_model(entry_id)
        if not deleted:
            return False

        self._refresh_model_combo(preserve_active=False)
        self._apply_model_at_index(self.model_combo.currentIndex(), announce=False)
        self.update_monitor()
        notice = t("active_model_deleted", name=display_name)
        self.activity_panel.record_event("models", notice, {"deleted_id": entry_id})
        self.chat_panel.append_message(t("system_sender"), notice, is_user=False)
        return True

    def prune_ghost_models_quick(self) -> int:
        return _action_prune_ghosts(self)

    def open_guide_dialog(self):
        _action_open_guide(self)

    def _apply_model_at_index(self, index: int, announce: bool = True):
        if index < 0 or index >= self.model_combo.count():
            return
        entry_id = self.model_combo.itemData(index, Qt.UserRole)
        if not entry_id:
            self.agent.active_model_entry_id = None
            return
        entry = self.agent.model_registry.get_model(entry_id)
        if entry:
            self.agent.set_model_config(entry)
            if announce:
                safe_name = html_lib.escape(entry["display_name"])
                safe_prov = html_lib.escape(entry["provider"].upper())
                self.chat_panel.append_message(
                    t("system_sender"),
                    t("model_changed", name=safe_name, provider=safe_prov),
                    is_user=False,
                    allow_html=True,
                )

    def _ensure_local_fallback_if_no_cloud_keys(self) -> bool:
        """
        cache/keys.json içinde hiçbir geçerli bulut API anahtarı yoksa ve seçili model bulut ise
        hata vermeden ilk yerel Ollama modeline otomatik geçer.
        """
        keys = self.agent.model_registry.load_api_keys()
        if has_any_cloud_api_key(keys):
            return False

        cur_idx = self.model_combo.currentIndex()
        cur_id = self.model_combo.itemData(cur_idx, Qt.UserRole) if cur_idx >= 0 else None
        cur_entry = self.agent.model_registry.get_model(cur_id) if cur_id else None
        if cur_entry and cur_entry.get("provider", "").lower() == "ollama":
            return False

        for i in range(self.model_combo.count()):
            entry_id = self.model_combo.itemData(i, Qt.UserRole)
            entry = self.agent.model_registry.get_model(entry_id) if entry_id else None
            if entry and entry.get("provider", "").lower() == "ollama":
                self.model_combo.blockSignals(True)
                self.model_combo.setCurrentIndex(i)
                self.model_combo.blockSignals(False)
                self._apply_model_at_index(i, announce=False)
                self._startup_fallback_model_name = entry["display_name"]
                return True
        return False

    def open_add_key_dialog(self):
        """Akıllı otomatik sağlayıcı algılayan + Add Key penceresini (Ctrl+Shift+K) açar."""
        theme_id = str(self.settings_manager.get("theme", "dark_obsidian"))
        dialog = AddKeyDialog(
            registry=self.agent.model_registry,
            theme_id=theme_id,
            parent=self,
        )
        dialog.keys_and_models_added.connect(self._on_smart_key_added)
        dialog.exec()

    def _on_smart_key_added(self, summary: dict):
        self.agent.reload_api_keys()
        added = summary.get("added_models") or []
        self._refresh_model_combo(preserve_active=False)
        if added:
            first_id = added[0].get("id")
            for i in range(self.model_combo.count()):
                if self.model_combo.itemData(i, Qt.UserRole) == first_id:
                    self.model_combo.blockSignals(True)
                    self.model_combo.setCurrentIndex(i)
                    self.model_combo.blockSignals(False)
                    self._apply_model_at_index(i, announce=False)
                    break
        self.update_monitor()
        self.chat_panel.append_message(
            t("system_sender"),
            t("add_key_saved_ok", count=len(added), provider=summary.get("provider_label", "")),
            is_user=False,
        )

    def open_model_manager(self):
        """Dinamik Model, API Anahtarı ve 2025–2026 Katalog yönetim penceresini açar."""
        theme_id = str(self.settings_manager.get("theme", "dark_obsidian"))
        dialog = ModelManagerDialog(
            self.agent.model_registry,
            catalog_manager=self.catalog_manager,
            theme_id=theme_id,
            parent=self,
        )
        dialog.models_updated.connect(self._on_models_registry_updated)
        dialog.keys_updated.connect(self._on_api_keys_updated)
        dialog.exec()

    def open_hardware_recommender(self):
        """Donanım profili tarama ve tek tık yerel model kurulum penceresini (Ctrl+H) açar."""
        theme_id = str(self.settings_manager.get("theme", "dark_obsidian"))
        dialog = HardwareRecommenderDialog(
            catalog_manager=self.catalog_manager,
            registry=self.agent.model_registry,
            theme_id=theme_id,
            parent=self,
        )
        dialog.model_installed.connect(self._on_hardware_model_installed)
        dialog.exec()

    def open_mcp_manager(self):
        """Evrensel MCP Sunucu ve Araç İzin penceresini (Ctrl+K) açar."""
        theme_id = str(self.settings_manager.get("theme", "dark_obsidian"))
        ws = str(self.agent.workspace_dir) if self.agent.workspace_dir else None
        dialog = MCPManagerDialog(
            mcp_manager=self.agent.mcp_manager,
            theme_id=theme_id,
            workspace_dir=ws,
            parent=self,
        )
        dialog.mcp_updated.connect(self._on_mcp_updated)
        dialog.exec()

    def _on_mcp_updated(self):
        self.chat_panel.append_message(
            t("system_sender"),
            t("mcp_updated_chat"),
            is_user=False,
        )

    def _on_hardware_model_installed(self, saved_entry: dict):
        self._refresh_model_combo(preserve_active=False)
        target_id = saved_entry.get("id")
        if target_id:
            for i in range(self.model_combo.count()):
                if self.model_combo.itemData(i, Qt.UserRole) == target_id:
                    self.model_combo.blockSignals(True)
                    self.model_combo.setCurrentIndex(i)
                    self.model_combo.blockSignals(False)
                    self._apply_model_at_index(i, announce=False)
                    break
        safe_name = html_lib.escape(str(saved_entry.get("display_name", "")))
        self.chat_panel.append_message(
            t("system_sender"),
            t("hw_model_installed_chat", name=safe_name),
            is_user=False,
            allow_html=True,
        )

    def _on_models_registry_updated(self):
        self._refresh_model_combo(preserve_active=True)
        self._apply_model_at_index(self.model_combo.currentIndex(), announce=False)
        self.chat_panel.append_message(
            t("system_sender"),
            t("models_updated"),
            is_user=False,
        )

    def _on_api_keys_updated(self):
        self.agent.reload_api_keys()
        self.chat_panel.append_message(
            t("system_sender"),
            t("keys_updated"),
            is_user=False,
        )

    def _sync_ui_from_agent(self):
        """load_chat sonrası model_combo, effort_slider, god_mode ve workspace ağacını ajanla senkronize eder."""
        matched_idx = -1
        target_entry_id = self.agent.active_model_entry_id
        target_provider = self.agent.provider.lower()
        target_model = self.agent.model_name.strip().lower()

        for i in range(self.model_combo.count()):
            item_id = self.model_combo.itemData(i, Qt.UserRole)
            if target_entry_id and item_id == target_entry_id:
                matched_idx = i
                break
            entry = self.agent.model_registry.get_model(item_id) if item_id else None
            if entry and entry["provider"].lower() == target_provider:
                raw_mid = entry["model_id"].strip().lower()
                mapped_mid = (
                    OLLAMA_MODEL_MAPPING.get(entry["model_id"], entry["model_id"]).strip().lower()
                    if target_provider == "ollama"
                    else raw_mid
                )
                if target_model in (raw_mid, mapped_mid):
                    matched_idx = i
                    break

        if matched_idx >= 0:
            self.model_combo.blockSignals(True)
            self.model_combo.setCurrentIndex(matched_idx)
            self.model_combo.blockSignals(False)

        self.effort_slider.sync_state(
            self.agent.effort_level,
            self.agent.execution_mode,
        )
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.set_read_only_blocked(self.agent.execution_mode == "Read-Only")

        if self.agent.workspace_dir and os.path.isdir(str(self.agent.workspace_dir)):
            ws_str = str(self.agent.workspace_dir)
            if self.workspace_tree.root != ws_str:
                self.workspace_tree.set_root(ws_str)
        else:
            self.workspace_tree.clear_workspace()

    def on_model_changed(self, index):
        self._apply_model_at_index(index, announce=True)

    def on_execution_mode_changed(self, mode: str):
        self.agent.set_execution_mode(mode)
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.set_read_only_blocked(self.agent.execution_mode == "Read-Only")
        safe_mode = html_lib.escape(self.agent.execution_mode)
        self.chat_panel.append_message(
            t("system_sender"),
            t("mode_changed", mode=safe_mode),
            is_user=False,
            allow_html=True,
        )
        
    def setup_integrations(self):
        from PySide6.QtCore import QTimer

        # Yeni Sohbet
        self.workspace_tree.btn_new_chat.clicked.connect(self.new_chat)

        # Sohbet Seçimi
        self.workspace_tree.chat_list.itemClicked.connect(self.load_selected_chat)

        # Sohbet Silme sinyali (workspace_tree tarafından yayınlanır)
        self.workspace_tree.delete_chat_requested.connect(self.delete_chat)

        # Thinking paneli yenileme
        self.chat_panel.refresh_requested.connect(self.reload_chat_ui)

        # Dizin Açma
        self.workspace_tree.btn_open_folder.clicked.connect(self.change_workspace)

        # Çift Tıklama (Dosya Okuma)
        self.workspace_tree.tree.doubleClicked.connect(self.on_file_double_clicked)

        # Başlangıçta listeyi doldur
        self.workspace_tree.refresh_chat_list()

        # RAM ve Context Canlı İzleyici
        self.monitor_timer = QTimer(self)
        self.monitor_timer.timeout.connect(self.update_monitor)
        self.monitor_timer.start(2000)

    # ──────────────────────────────────────────
    # SOHBET YÖNETİMİ
    # ──────────────────────────────────────────
    def _on_worker_stopped(self, worker: AgentWorker):
        if worker in self._retired_workers:
            self._retired_workers.remove(worker)
        if self._worker is worker:
            self._worker = None
        if worker.isRunning():
            worker.wait(100)
        worker.deleteLater()

    def stop_active_request(self):
        """User clicked the Stop button: abort worker, interrupt terminal & ask_user prompts."""
        had_worker = self._worker is not None and self._worker.isRunning()
        self._stop_worker(wait_ms=500)
        if had_worker:
            self.chat_panel.append_message(
                t("system_sender"),
                t("request_stopped"),
                is_user=False,
            )

    def _stop_worker(self, wait_ms: int = 500):
        """Varsa çalışan worker'ı işbirlikçi iptal bayrağı ile güvenle durdur."""
        if self._active_approval_dialog is not None:
            try:
                self._active_approval_dialog.reject()
            except Exception:
                pass
            self._active_approval_dialog = None

        if self._active_ask_dialog is not None:
            try:
                self._active_ask_dialog.reject()
            except Exception:
                pass
            self._active_ask_dialog = None

        try:
            self.agent.ask_user_broker.cancel_all()
        except Exception:
            pass

        worker = self._worker
        self._worker = None
        self.agent.status_callback = None
        self.agent.set_approval_callback(None)
        self.agent.set_ask_user_callback(None)

        if hasattr(self, "thinking_timer"):
            self.thinking_timer.stop()
        if hasattr(self, "chat_panel"):
            self.chat_panel.lbl_thinking.hide()
            self.chat_panel.set_busy(False)
        if hasattr(self, "effort_slider"):
            self.effort_slider.setEnabled(True)

        if worker is not None:
            worker.cancel()
            try:
                worker.finished.disconnect(self.on_agent_response)
            except Exception:
                pass
            try:
                worker.error.disconnect(self.on_agent_error)
            except Exception:
                pass
            try:
                worker.status.disconnect(self.update_thinking_status)
            except Exception:
                pass
            try:
                worker.approval_requested.disconnect(self._on_tool_approval_requested)
            except Exception:
                pass
            try:
                worker.ask_user_requested.disconnect(self._on_ask_user_requested)
            except Exception:
                pass
            try:
                worker.stream_delta.disconnect(self.chat_panel.append_stream_delta)
            except Exception:
                pass
            try:
                worker.activity_event.disconnect(self.activity_panel.record_event)
            except Exception:
                pass
            try:
                worker.terminal_output.disconnect(self.terminal_panel.append_command_result)
            except Exception:
                pass

            if worker.isRunning():
                worker.wait(wait_ms)

            if worker.isRunning():
                if worker not in self._retired_workers:
                    self._retired_workers.append(worker)
            else:
                worker.deleteLater()

    def new_chat(self):
        self._stop_worker()
        self.agent.reset_conversation()
        self.chat_panel.reset_view_state()
        self.chat_panel.browser.clear()
        self.chat_panel.append_message(t("system_sender"), t("new_chat_started"), is_user=False)
        self.workspace_tree.refresh_chat_list()

    def load_selected_chat(self, item):
        chat_id = item.data(100)
        if not chat_id:
            return
        self._stop_worker()
        self.chat_panel.reset_view_state()
        self.agent.load_chat(chat_id)
        self._sync_ui_from_agent()
        self.reload_chat_ui()
        safe_title = html_lib.escape(str(self.agent.chat_title))
        self.chat_panel.append_message(
            t("system_sender"), t("chat_loaded", title=safe_title), is_user=False, allow_html=True
        )

    def reload_chat_ui(self):
        """Mevcut agent.conversation_history'yi ekrana temiz şekilde basar."""
        from utils import validate_tool_call

        self.chat_panel.browser.clear()
        internal_prefixes = (
            "[Sistem Bilgisi]",
            "[System Info]",
            "Araç sonucu:",
            "Tool result:",
            "[BELLEK SÜPÜRÜCÜ",
            "[MEMORY SWEEPER",
        )
        user_label = self.chat_panel.get_user_display_name()
        for idx, msg in enumerate(self.agent.conversation_history):
            role = msg.get("role", "")
            content = str(msg.get("content", ""))
            if role == "user":
                if content.startswith(internal_prefixes):
                    continue
                self.chat_panel.append_message(user_label, content, is_user=True)
            elif role == "assistant":
                stripped = re.sub(
                    r"<(?:thinking|think|reasoning)>.*?</(?:thinking|think|reasoning)>",
                    "",
                    content,
                    flags=re.DOTALL | re.IGNORECASE,
                ).strip()
                tc = validate_tool_call(content)
                is_pure_tool_json = False
                if tc is not None:
                    unwrapped = re.sub(r"^```(?:json)?\s*|\s*```$", "", stripped, flags=re.IGNORECASE | re.DOTALL).strip()
                    if unwrapped.startswith("{") and unwrapped.endswith("}"):
                        is_pure_tool_json = True
                if is_pure_tool_json and tc is not None:
                    self.chat_panel.append_message(
                        t("system_sender"),
                        f"🛠️ {t('tool_call_summary', tool=tc.get('tool', ''))}",
                        is_user=False,
                    )
                else:
                    self.chat_panel.append_markdown("OmniAgent_IDE", content, msg_id=idx)

    def delete_chat(self, chat_id: str):
        """Bir sohbeti diskten güvenli şekilde sil; eğer aktifse yeni sohbet aç."""
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(chat_id or "").strip())[:64]
        was_active = self.agent.chat_id in (chat_id, safe_id)
        if was_active:
            self._stop_worker()
        self.agent.delete_chat(chat_id)
        if was_active:
            self.new_chat()
        else:
            self.workspace_tree.refresh_chat_list()

    # ──────────────────────────────────────────
    # ÇALIŞMA DİZİNİ (HOST PC WORKSPACE BAĞLANTISI)
    # ──────────────────────────────────────────
    def change_workspace(self):
        from PySide6.QtWidgets import QFileDialog
        directory = QFileDialog.getExistingDirectory(self, t("select_workspace_dialog"))
        if directory and os.path.isdir(directory):
            resolved = str(self.agent.set_workspace(directory))
            self.workspace_tree.set_root(resolved)
            safe_dir = html_lib.escape(resolved)
            self.chat_panel.append_message(
                t("system_sender"),
                t("workspace_attached", path=safe_dir),
                is_user=False,
                allow_html=True,
            )
            self.agent.conversation_history.append({
                "role": "user",
                "content": t("sys_ws_attached", path=resolved),
            })
            self.agent.save_chat()

    def on_file_double_clicked(self, index):
        file_path = self.workspace_tree.model.filePath(index)
        if self.workspace_tree.model.isDir(index):
            return
        from pathlib import Path
        from tools import get_workspace_dir

        ws_dir = Path(self.agent.workspace_dir or get_workspace_dir()).resolve()
        try:
            resolved = Path(file_path).resolve()
            rel_path = resolved.relative_to(ws_dir).as_posix()
        except Exception:
            err_msg = "Path escapes active workspace."
            self.activity_panel.record_event("system", t("editor_open_blocked", error=err_msg), {"reason": "outside_workspace"})
            self.chat_panel.append_message(t("error_sender"), t("editor_open_blocked", error=err_msg))
            return

        try:
            raw_size = resolved.stat().st_size
            size_str = f"{raw_size} B" if raw_size < 1024 else f"{raw_size / 1024.0:.1f} KB"
        except OSError:
            size_str = "?"

        ref_token = f"@{rel_path}"
        existing = self.chat_panel.input_box.toPlainText()
        if ref_token not in existing:
            sep = " " if existing and not existing.endswith((" ", "\n")) else ""
            self.chat_panel.input_box.setPlainText(f"{existing}{sep}{ref_token} ")
        self.workspace_tabs.setCurrentWidget(self.chat_panel)
        self.chat_panel.input_box.setFocus()
        self.activity_panel.record_event(
            "system",
            t("file_ref_added_activity", path=rel_path, size=size_str),
            {"action": "reference_file", "rel_path": rel_path},
        )

    def open_latest_diff_tab(self):
        _action_open_diff(self)

    def open_checkpoint_rollback_dialog(self):
        _action_open_rollback(self)

    # ──────────────────────────────────────────
    # MESAJ İŞLEME VE CANLI SAYAÇ
    # ──────────────────────────────────────────
    def process_message(self, message: str):
        if self._worker is not None and self._worker.isRunning():
            self.chat_panel.append_message(
                t("system_sender"),
                t("prev_task_running"),
                is_user=False,
            )
            return

        if not self.agent.mock_ai and (
            not self.agent.model_registry.list_models() or not self.agent.active_model_entry_id
        ):
            self.chat_panel.append_message(
                t("system_sender"),
                t("no_model_configured"),
                is_user=False,
            )
            return

        self.chat_panel.set_busy(True)
        self.effort_slider.setEnabled(False)
        
        # Canlı Sayaç ve Durum Metni Başlat (timer ile status metni çakışmaz)
        self.thinking_seconds = 0
        self._thinking_status_text = t("thinking_default")
        self._render_thinking_label()
        self.chat_panel.lbl_thinking.show()
        
        if not hasattr(self, 'thinking_timer'):
            from PySide6.QtCore import QTimer
            self.thinking_timer = QTimer(self)
            self.thinking_timer.timeout.connect(self.update_thinking_timer)
            
        self.thinking_timer.start(1000)

        worker = AgentWorker(self.agent, message)
        self._worker = worker
        worker.finished.connect(self.on_agent_response)
        worker.error.connect(self.on_agent_error)
        worker.status.connect(self.update_thinking_status)
        worker.approval_requested.connect(self._on_tool_approval_requested)
        worker.ask_user_requested.connect(self._on_ask_user_requested)
        worker.stream_delta.connect(self.chat_panel.append_stream_delta)
        worker.activity_event.connect(self.activity_panel.record_event)
        worker.terminal_output.connect(self.terminal_panel.append_command_result)
        worker.stopped.connect(lambda w=worker: self._on_worker_stopped(w))
        worker.start()

    def _on_ask_user_requested(self, request_id: str, question: str, options: object):
        """Displays a non-blocking QInputDialog for agent ask_user clarification requests."""
        worker = self.sender()
        if not isinstance(worker, AgentWorker):
            worker = self._worker
        if worker is None or worker is not self._worker or worker._cancel_event.is_set():
            self.agent.ask_user_broker.cancel_request(request_id)
            return

        clean_opts = [str(o) for o in (options if isinstance(options, list) else []) if str(o).strip()]
        prompt = f"{t('ask_user_prompt_prefix')}\n\n{question}"
        dialog = QInputDialog(self)
        dialog.setWindowTitle(t("ask_user_title"))
        dialog.setLabelText(prompt)
        if clean_opts:
            dialog.setComboBoxItems(clean_opts)
            dialog.setComboBoxEditable(True)
        self._active_ask_dialog = dialog
        try:
            accepted = dialog.exec() == QInputDialog.Accepted
            if accepted and not worker._cancel_event.is_set():
                self.agent.ask_user_broker.submit_answer(request_id, dialog.textValue())
            else:
                self.agent.ask_user_broker.cancel_request(request_id)
                self.chat_panel.append_message(
                    t("system_sender"),
                    t("ask_user_cancelled"),
                    is_user=False,
                )
        finally:
            if self._active_ask_dialog is dialog:
                self._active_ask_dialog = None

    def _on_tool_approval_requested(self, tool_name: str, parameters: object):
        """Full Ask modunda worker thread'in beklediği araç onay penceresini ana GUI thread'inde gösterir."""
        worker = self.sender()
        if not isinstance(worker, AgentWorker):
            worker = self._worker
        if worker is None or worker is not self._worker or worker._cancel_event.is_set():
            if isinstance(worker, AgentWorker):
                worker.resolve_approval(False)
            return

        approved = False
        dialog = ToolApprovalDialog(tool_name, parameters if isinstance(parameters, dict) else {}, parent=self)
        self._active_approval_dialog = dialog
        try:
            approved = dialog.exec() == ToolApprovalDialog.Accepted
        finally:
            if self._active_approval_dialog is dialog:
                self._active_approval_dialog = None
            worker.resolve_approval(approved)

    def _render_thinking_label(self):
        mins = self.thinking_seconds // 60
        secs = self.thinking_seconds % 60
        time_str = t("time_min_sec", mins=mins, secs=secs) if mins > 0 else t("time_sec_only", secs=secs)
        status_text = getattr(self, "_thinking_status_text", t("thinking_default"))
        self.chat_panel.lbl_thinking.setText(f"{status_text} ({time_str})")

    def update_thinking_status(self, msg: str):
        self._thinking_status_text = f"OmniAgent_IDE: {msg}"
        self._render_thinking_label()
        self.chat_panel.lbl_thinking.show()

    def update_thinking_timer(self):
        self.thinking_seconds += 1
        self._render_thinking_label()

    def on_agent_response(self, response: str):
        if hasattr(self, 'thinking_timer'):
            self.thinking_timer.stop()
        self.chat_panel.lbl_thinking.hide()

        # Yanıt süresi ve tahmini tok/s hızını canlı çubuğa yansıt
        m_time = re.search(r"<meta_time>([0-9.]+)</meta_time>", response or "")
        if m_time:
            try:
                elapsed = float(m_time.group(1))
                clean_resp = re.sub(r"<meta_time>.*?</meta_time>", "", response or "", flags=re.DOTALL).strip()
                est_tokens = max(1.0, len(clean_resp) / 3.5)
                if elapsed > 0.01:
                    self.effort_slider.update_performance(elapsed, est_tokens / elapsed)
            except Exception:
                pass
        
        msg_id = len(self.agent.conversation_history) - 1
        self.chat_panel.append_markdown("OmniAgent_IDE", response, msg_id=msg_id)
        self._worker = None
        self.workspace_tree.refresh_chat_list()
        self.update_monitor()
        self.chat_panel.set_busy(False)
        self.effort_slider.setEnabled(True)

    def on_agent_error(self, error: str):
        if hasattr(self, 'thinking_timer'):
            self.thinking_timer.stop()
        self.chat_panel.lbl_thinking.hide()

        safe_err = html_lib.escape(str(error))
        self.chat_panel.append_message(
            t("error_sender"), f"<span style='color:#FF6B6B;'>{safe_err}</span>", is_user=False, allow_html=True
        )
        self._worker = None
        self.chat_panel.set_busy(False)
        self.effort_slider.setEnabled(True)

    # ──────────────────────────────────────────
    # İZLEYİCİ
    # ──────────────────────────────────────────
    def update_monitor(self):
        is_tr = get_language() == "TR"
        try:
            import psutil
            pct = psutil.virtual_memory().percent
            ram_usage = f"%{pct}" if is_tr else f"{pct}%"
        except ImportError:
            ram_usage = "N/A"
        stats = self.agent.get_context_stats()
        used_k = f"{stats['used_tokens'] / 1000.0:.1f}K"
        max_k = f"{stats['max_ctx'] / 1000.0:.0f}K"
        fill_str = f"%{stats['fill_pct']}" if is_tr else f"{stats['fill_pct']}%"
        ctx_label = f"Ctx: ~{used_k} / {max_k} ({fill_str}) | {stats['message_count']} msg"
        self.effort_slider.update_monitor(ram_usage, ctx_label, fill_pct=stats["fill_pct"])

    # ──────────────────────────────────────────
    # KISAYOLLAR
    # ──────────────────────────────────────────
    def setup_shortcuts(self):
        self.shortcut_u = QShortcut(QKeySequence("Ctrl+U"), self)
        self.shortcut_u.activated.connect(self.trigger_ocr)
        self.workspace_tree.act_ocr.triggered.connect(self.trigger_ocr)

        self.shortcut_b = QShortcut(QKeySequence("Ctrl+B"), self)
        self.shortcut_b.activated.connect(self.trigger_git)
        self.workspace_tree.act_git.triggered.connect(self.trigger_git)

        self.shortcut_w = QShortcut(QKeySequence("Ctrl+W"), self)
        self.shortcut_w.activated.connect(self.trigger_web_search)
        self.workspace_tree.act_web.triggered.connect(self.trigger_web_search)

        self.shortcut_j = QShortcut(QKeySequence("Ctrl+J"), self)
        self.shortcut_j.activated.connect(self.trigger_rev_eng)
        self.workspace_tree.act_reverse.triggered.connect(self.trigger_rev_eng)

        self.shortcut_m = QShortcut(QKeySequence("Ctrl+M"), self)
        self.shortcut_m.activated.connect(self.open_model_manager)

        self.shortcut_h = QShortcut(QKeySequence("Ctrl+H"), self)
        self.shortcut_h.activated.connect(self.open_hardware_recommender)

        self.shortcut_k = QShortcut(QKeySequence("Ctrl+K"), self)
        self.shortcut_k.activated.connect(self.open_mcp_manager)

        self.shortcut_add_key = QShortcut(QKeySequence("Ctrl+Shift+K"), self)
        self.shortcut_add_key.activated.connect(self.open_add_key_dialog)

        self.shortcut_palette = QShortcut(QKeySequence("Ctrl+P"), self)
        self.shortcut_palette.activated.connect(self.open_command_palette)

        self.shortcut_settings = QShortcut(QKeySequence("Ctrl+,"), self)
        self.shortcut_settings.activated.connect(self.open_settings_dialog)

        self.shortcut_guide = QShortcut(QKeySequence("F1"), self)
        self.shortcut_guide.activated.connect(self.open_guide_dialog)

        self.shortcut_model_ctx = QShortcut(QKeySequence("Ctrl+E"), self)
        self.shortcut_model_ctx.activated.connect(self.open_model_context_dialog)







    def trigger_web_search(self):
        from PySide6.QtWidgets import QInputDialog
        query, ok = QInputDialog.getText(
            self, t("web_search_title"), t("web_search_prompt")
        )
        if ok and query:
            self.chat_panel.append_message(t("user_system_sender"), t("web_search_started", query=query))
            sys_msg = t("sys_web_directive", query=query)
            self.process_message(sys_msg)

    def trigger_rev_eng(self):
        from PySide6.QtWidgets import QInputDialog
        target, ok = QInputDialog.getText(
            self, t("rev_eng_title"), t("rev_eng_prompt")
        )
        if ok and target:
            self.chat_panel.append_message(t("user_system_sender"), t("rev_eng_started", target=target))
            sys_msg = t("sys_rev_directive", target=target)
            self.process_message(sys_msg)

    def _run_bg_task(self, fn, on_done, on_fail, *args, **kwargs):
        """Arka plan TaskWorker başlatır ve tamamlandığında güvenle temizler."""
        task = TaskWorker(fn, *args, **kwargs)
        self._bg_tasks.append(task)

        def _cleanup():
            if task in self._bg_tasks:
                self._bg_tasks.remove(task)
            task.deleteLater()

        task.completed.connect(on_done)
        task.failed.connect(on_fail)
        task.finished.connect(_cleanup)
        task.start()

    def trigger_ocr(self):
        from PySide6.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(
            self, t("ocr_select_title"), "", "Images (*.png *.jpg *.bmp)"
        )
        if not file_path:
            return

        from tools import TOOLS
        self.chat_panel.append_message(t("system_sender"), t("ocr_processing"), is_user=False)

        def _on_ocr_done(result):
            if isinstance(result, dict) and result.get("success"):
                text = result.get("text", "")
                self.chat_panel.append_markdown(t("ocr_result_sender"), f"{t('ocr_detected_header')}\n\n{text}")
                self.agent.conversation_history.append({
                    "role": "user",
                    "content": t("sys_ocr_info", text=text),
                })
                self.agent.save_chat()
            else:
                err = result.get("error") if isinstance(result, dict) else str(result)
                self.chat_panel.append_message(t("error_sender"), t("ocr_failed", error=err))

        self._run_bg_task(
            TOOLS["ocr_image"],
            _on_ocr_done,
            lambda err: self.chat_panel.append_message(t("error_sender"), t("ocr_failed", error=err)),
            file_path
        )

    def trigger_git(self):
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        import subprocess
        url, ok = QInputDialog.getText(
            self, t("git_clone_title"), t("git_clone_prompt")
        )
        if not (ok and url):
            return

        url = url.strip()
        allowed_prefixes = ("https://", "http://", "git@", "ssh://")
        if (
            not url.startswith(allowed_prefixes)
            or url.startswith("-")
            or re.search(r'[\s;|&`$<>()\\\'"\r\n]', url)
        ):
            QMessageBox.warning(
                self,
                t("git_invalid_url_title"),
                t("git_invalid_url_msg"),
            )
            return

        raw_name = url.rstrip("/").split("/")[-1].removesuffix(".git")
        repo_name = os.path.basename(raw_name)
        if not repo_name or repo_name in (".", "..") or not re.fullmatch(r'[A-Za-z0-9._-]+', repo_name):
            QMessageBox.warning(self, t("git_invalid_repo_title"), t("git_invalid_repo_msg"))
            return

        repos_root = REPOS_DIR
        clone_dir = os.path.abspath(os.path.join(repos_root, repo_name))
        if os.path.commonpath([os.path.abspath(repos_root), clone_dir]) != os.path.abspath(repos_root):
            QMessageBox.warning(self, t("git_sec_err_title"), t("git_sec_err_msg"))
            return

        os.makedirs(repos_root, exist_ok=True)
        self.chat_panel.append_message(t("system_sender"), t("git_cloning", repo=repo_name), is_user=False)

        def _do_clone():
            return subprocess.run(
                ["git", "clone", "--depth", "1", "--", url, clone_dir],
                shell=False,
                capture_output=True,
                text=True,
                timeout=60
            )

        def _on_clone_done(result):
            if result.returncode == 0:
                QMessageBox.information(self, t("git_clone_ok_title"), t("git_clone_ok_msg", path=clone_dir))
            else:
                QMessageBox.critical(self, t("error_sender"), t("git_clone_err_msg", error=result.stderr))

        def _on_clone_fail(err):
            if "timed out" in err.lower():
                QMessageBox.critical(self, t("git_timeout_title"), t("git_timeout_msg"))
            else:
                self.chat_panel.append_message(t("error_sender"), err)

        self._run_bg_task(_do_clone, _on_clone_done, _on_clone_fail)
