"""
==============================================================================
OMNIAGENT_İDE - ÇEKİRDEK YAPAY ZEKA VE KARAR MOTORU (AGENT.PY)
==============================================================================
Sürüm: 3.0 (Unified Provider, Parametric Modelfile & 3 Execution Modes)
Mimari: ReAct (Reasoning and Acting) Döngüsü, Tek Birleşik Sağlayıcı Katmanı
        (UnifiedLLMClient), 3 Yürütme Modu (Turbo / Full Ask / Read-Only),
        Bellek Süpürücü (Memory Sweeper), Otomatik Hata İyileştirme (Auto-Debug),
        Dinamik Donanım ve Efor (Effort) Yönetim Sistemi.
==============================================================================
"""

import os
import sys
import json
import re
import uuid
import time
import datetime
import threading
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple, Union, Callable

# ============================================================================
# 1. MUTLAK VE FROZEN-UYUMLU DİZİN YAPILANDIRMASI (core/paths.py)
# ============================================================================
if not getattr(sys, "frozen", False):
    _DEV_ROOT = Path(__file__).resolve().parent.parent
    if str(_DEV_ROOT) not in sys.path:
        sys.path.insert(0, str(_DEV_ROOT))

from core.ask_user_broker import AskUserBroker
from core.auto_verify import run_auto_verify
from core.blueprint_store import BlueprintStore
from core.checkpoint_store import CheckpointStore
from core.extensions_manager import ExtensionsManager
from core.loop_guard import AgentLoopGuard
from core.prompt_builder import BUILTIN_TOOL_SPECS, build_system_prompt
from core.version import __version__ as AGENT_VERSION
from core.paths import (
    CACHE_DIR,
    CHATS_DIR,
    LOGS_DIR,
    PROJECT_ROOT,
    ensure_runtime_dirs,
)
from core.task_store import TaskHistoryStore, TaskStateStore

# Dizinlerin varlığını garantiye al
ensure_runtime_dirs()

# ============================================================================
# 2. DIŞ BAĞIMLILIKLAR VE SÜRÜM KONTROLLERİ
# ============================================================================
# Psutil Donanım İzleyici Kütüphanesi
try:
    import psutil
except ImportError:
    psutil = None
    print("[UYARI] 'psutil' modülü yüklenemedi. Donanım optimizasyonları varsayılan değerlerle çalışacak.")

# Ollama Kütüphanesi
try:
    import ollama
except ImportError:
    ollama = None
    print("[HATA KODU: ERR_OLLAMA_SERVICE] 'ollama' python kütüphanesi kurulu değil!")

# Araçlar ve Yardımcı Modüller (Hata Maddesi a ve l)
try:
    from tools import TOOLS, get_workspace_dir, set_workspace_dir
except ImportError:
    try:
        import tools
        TOOLS = getattr(tools, "TOOLS", {})
        get_workspace_dir = getattr(tools, "get_workspace_dir", lambda: PROJECT_ROOT)
        set_workspace_dir = getattr(tools, "set_workspace_dir", lambda p: Path(p).resolve() if p else PROJECT_ROOT)
    except Exception as _e_tools:
        TOOLS = {}
        get_workspace_dir = lambda: PROJECT_ROOT
        set_workspace_dir = lambda p: Path(p).resolve() if p else PROJECT_ROOT
        print(f"[UYARI] 'tools' modülü import edilemedi: {_e_tools}")

try:
    from utils import validate_tool_call, ERROR_CODES, get_error_detail
except ImportError:
    try:
        import utils
        validate_tool_call = getattr(utils, "validate_tool_call", None)
        ERROR_CODES = getattr(utils, "ERROR_CODES", {})
        get_error_detail = getattr(utils, "get_error_detail", lambda x: x)
    except Exception as _e_utils:
        validate_tool_call = None
        ERROR_CODES = {}
        get_error_detail = lambda x: f"Hata: {x}"
        print(f"[UYARI] 'utils' modülü import edilemedi: {_e_utils}")

from core.atomic_io import atomic_write_json
from core.i18n import t as _i18n_t
from core.mcp_manager import MCPManager, parse_qualified_tool_name
from core.model_registry import ModelRegistry
from core.modelfile_builder import BASE_MODELFILE_PATH
from core.providers import (
    UnifiedLLMClient,
    should_skip_native_tools_for_reasoning,
)


# ============================================================================
# 3. GLOBAL KONFİGÜRASYON, MODEL EŞLEMELERİ VE EFOR (EFFORT) SABİTLERİ
# ============================================================================

# Efor Seviyeleri (Thinking, Token Bütçesi ve Kaynak Tüketim Konfigürasyonu)
EFFORT_CONFIG = {
    "low": {
        "max_tokens": 512,
        "temperature": 0.7,
        "num_ctx": 4096,
        "thinking_steps": 1,
        "budget_tokens": 1024,
        "max_iterations": 1,
        "description": "Hızlı yanıt odaklı. <thinking> tamamen atlanır, tek cümlelik net cevap."
    },
    "medium": {
        "max_tokens": 1024,
        "temperature": 0.5,
        "num_ctx": 8192,
        "thinking_steps": 2,
        "budget_tokens": 4096,
        "max_iterations": 2,
        "description": "Dengeli asistan modu. Maksimum 2-3 cümlelik kısa düşünme süreci."
    },
    "high": {
        "max_tokens": 4096,
        "temperature": 0.3,
        "num_ctx": 16384,
        "thinking_steps": 4,
        "budget_tokens": 16384,
        "max_iterations": 3,
        "description": "Detaylı analiz modu. Kapsamlı <thinking> bloğu ve çok adımlı doğrulama."
    },
    "max": {
        "max_tokens": 8192,
        "temperature": 0.1,
        "num_ctx": 32768,
        "thinking_steps": 6,
        "budget_tokens": 64000,
        "max_iterations": 5,
        "description": "Baş Mühendis modu. En derin analiz, edge-case hesaplamaları ve rapor çıktısı."
    }
}

# Modellerin Kendine Has Doğal Sıcaklık Değerleri (Prompt 3 Maddesi a)
MODEL_TEMPERATURES = {
    "granite": 0.1,
    "qwen": 0.15,
    "phi": 0.2,
    "llama": 0.4
}

# Ollama Optimize Model Yönlendirme Haritası (Prompt 2 Maddesi c)
OLLAMA_MODEL_MAPPING = {
    "qwen3.5:4b": "qwen3.5-opt:4b",
    "huihui_ai/qwen3.5-abliterated:2B": "qwen3.5-abliterated-opt:2b",
    "llama3.2:3b": "llama3.2-uncensored-opt:3b",
    "phi4-mini": "phi4-mini-opt",
    "granite3.1-dense:2b": "granite-opt:2b",
    "Beelzebub4883/llama-3.2-3b-uncensored": "llama3.2-uncensored-opt:3b"
}

# Antigravity Tarzı 3 Yürütme Modu (İsimler Her Dilde İngilizce)
EXECUTION_MODES = ("Turbo", "Full Ask", "Read-Only")


# Salt-okunur modda izin verilen ve sistem promptunda açılan araçlar
READ_ONLY_TOOLS = frozenset({
    "read_file",
    "list_dir",
    "grep_files",
    "glob_files",
    "browser_search",
    "browser_fetch",
    "browser_analyze",
    "ocr_image",
    "list_processes",
    "ask_user",
})

# Full Ask modunda GUI kullanıcı onayı (QWaitCondition) gerektiren araçlar
APPROVAL_REQUIRED_TOOLS = frozenset({
    "write_file",
    "patch_file",
    "search_replace_file",
    "execute_terminal",
    "read_memory",
})

# Read-Only / Plan modunda kesinlikle engellenen mutasyon/terminal/bellek araçları
RESTRICTED_IN_READ_ONLY = frozenset({
    "write_file",
    "patch_file",
    "search_replace_file",
    "execute_terminal",
    "read_memory",
    "memorize",
    "archive",
})


def normalize_execution_mode(mode: Optional[str], legacy_god_mode: Optional[bool] = None) -> str:
    """Yürütme modunu kanonik İngilizce değerine ('Turbo', 'Full Ask', 'Read-Only') dönüştürür."""
    if mode is not None and str(mode).strip():
        low = str(mode).strip().lower().replace("_", " ").replace("-", " ")
        if low == "turbo":
            return "Turbo"
        if low in ("full ask", "fullask", "ask"):
            return "Full Ask"
        if low in ("read only", "readonly", "ro"):
            return "Read-Only"
    if legacy_god_mode is not None:
        return "Turbo" if bool(legacy_god_mode) else "Full Ask"
    return "Turbo"


# ============================================================================
# 4. OMNIAGENT ÇEKİRDEK MOTOR SINIFI
# ============================================================================

class OmniAgent:
    """
    OmniAgent_IDE Ana Ajan Motoru.
    Birleşik sağlayıcı katmanı (UnifiedLLMClient) ve 3 yürütme modu (Turbo / Full Ask / Read-Only)
    ile tam kontrollü, düşük-sansürlü ve donanım optimize ReAct döngüsü yürütür.
    """

    def __init__(
        self,
        model_name: str = "qwen3.5:4b",
        provider: str = "ollama",
        mcp_manager: Optional[MCPManager] = None,
        mock_ai: bool = False,
    ):
        """Ajan motorunu başlangıç parametreleri ile hazırlar."""
        self._state_lock = threading.RLock()
        self.model_registry = ModelRegistry()
        self.mcp_manager = mcp_manager or MCPManager()
        self.mock_ai = bool(mock_ai or os.environ.get("OMNIAGENT_MOCK_AI") == "1")
        self.ask_user_broker = AskUserBroker()
        self._ask_user_callback: Optional[Callable[[Dict[str, Any]], None]] = None
        self.task_store = TaskStateStore()
        self.task_history = TaskHistoryStore()
        self.loop_guard = AgentLoopGuard()
        self.checkpoint_store = CheckpointStore()
        self.blueprint_store = BlueprintStore()
        self.extensions_manager = ExtensionsManager()
        self.auto_verify_enabled: bool = False
        self.stream_callback: Optional[Callable[[str, str], None]] = None
        self.activity_callback: Optional[Callable[[str, str, Dict[str, Any]], None]] = None
        self.terminal_output_callback: Optional[Callable[[Dict[str, Any]], None]] = None
        self._active_task_id: Optional[str] = None

        self.provider = provider.lower()
        self.model_name = model_name
        self.active_model_entry_id: Optional[str] = None
        self.custom_base_url: str = ""
        self.custom_api_key_name: str = ""
        self.custom_temperature: Optional[float] = None
        self.custom_system_prompt: str = ""
        self.model_memory: str = ""
        self.conversation_history: List[Dict[str, str]] = []
        
        # Efor ve İterasyon Ayarları
        self.effort_level = "Medium"
        self.max_iterations = 2
        self.model_max_ctx = 16384
        self.num_ctx = 8192
        self.num_predict = 1024
        self.active_num_ctx = self.num_ctx
        
        # Yürütme Modu (Turbo / Full Ask / Read-Only) ve Durum Bayrakları
        self.execution_mode: str = "Turbo"
        self.response_language: str = "EN"
        self.auto_tuned_hardware: Dict[str, Any] = {}
        self.approval_callback: Optional[Callable[[str, Dict[str, Any]], bool]] = None
        self.chat_id = str(uuid.uuid4())
        self.chat_title = _i18n_t("new_chat_title", lang=self.response_language)
        self.status_callback: Optional[Callable[[str], None]] = None
        self._chats_dir = CHATS_DIR
        self.workspace_dir: Optional[Path] = None

        # P0-12: cached system prompt size & context stats so GUI QTimer never hits disk
        self._cached_sys_prompt_chars: int = 0
        self._cached_tools_chars: int = 0
        self._last_api_prompt_tokens: int = 0
        self._sys_prompt_dirty: bool = True
        self._last_context_stats: Dict[str, Any] = {
            "used_tokens": 0,
            "max_ctx": self.active_num_ctx,
            "fill_pct": 0,
            "message_count": 0,
        }
        
        # Thinking ve Akıl Yürütme Parametreleri
        self.thinking_steps = 2
        self.budget_tokens = 4096
        self.last_reasoning_content: str = ""
        
        # API Anahtar Önbelleği ve Birleşik LLM İstemcisi
        self._api_keys: Dict[str, str] = {}
        self.llm_client = UnifiedLLMClient(
            api_key_getter=self._get_api_key,
            error_logger=self._log_api_error,
        )
        
        # Mesaj Sayacı (Memory Sweeper periyodik kontrolü için)
        self._interaction_count = 0

        # Başlangıç model konfigürasyonunu uygula
        initial_entry = self.model_registry.find_by_provider_and_model(
            self.provider, self.model_name, OLLAMA_MODEL_MAPPING
        )
        if initial_entry:
            self.set_model_config(initial_entry)
        else:
            self.set_model(self.provider, self.model_name)
        self.set_effort(self.effort_level)

        print(f"[OmniAgent_IDE v{AGENT_VERSION}] Çekirdek başlatıldı. Model: {self.model_name} | Sağlayıcı: {self.provider.upper()} | Mod: {self.execution_mode}")

    # ------------------------------------------------------------------------
    # 4.1 Model, Efor ve Güvenlik Seviyesi Yönetimi
    # ------------------------------------------------------------------------

    @property
    def chats_dir(self) -> Path:
        """Kullanılan sohbet kayıt dizinini döndürür."""
        return self._chats_dir

    @chats_dir.setter
    def chats_dir(self, path: Union[str, Path]):
        """Sohbet kayıt dizinini dışarıdan (UI tarafından) mutlak yolla günceller."""
        p = Path(path).resolve()
        p.mkdir(parents=True, exist_ok=True)
        self._chats_dir = p

    def set_ask_user_callback(self, callback: Optional[Callable[[Dict[str, Any]], None]]) -> None:
        """Connects or clears the GUI listener for interactive ask_user clarification prompts."""
        self._ask_user_callback = callback
        self.ask_user_broker.set_listener(callback)

    def _emit_activity(self, kind: str, message: str, meta: Optional[Dict[str, Any]] = None) -> None:
        """Emits structured lifecycle events to ActivityPanel (never token deltas)."""
        if kind in ("token_delta", "stream_delta", "stream_chunk", "text_delta", "thinking_delta", "reasoning_delta"):
            return
        cb = self.activity_callback
        if cb is not None:
            try:
                cb(kind, str(message), dict(meta or {}))
            except Exception:
                pass

    def is_tool_allowed(self, tool_name: str, *, is_mcp: bool = False, mcp_mutating: bool = True) -> Tuple[bool, str]:
        """Checks tool permission against active execution_mode (Turbo / Full Ask / Read-Only)."""
        ex = self.execution_mode

        if is_mcp:
            if ex == "Read-Only" and mcp_mutating:
                return False, "mode:Read-Only"
            return True, ""

        is_mutating = tool_name in RESTRICTED_IN_READ_ONLY or tool_name not in READ_ONLY_TOOLS
        if ex == "Read-Only" and is_mutating:
            return False, "mode:Read-Only"
        return True, ""

    def uses_native_tool_calling(self) -> bool:
        """Returns True when the active streaming call sends native function-calling schemas."""
        if self.mock_ai or self.stream_callback is None:
            return False
        prov = str(self.provider or "").strip().lower()
        if prov not in (
            "openai",
            "anthropic",
            "gemini",
            "openrouter",
            "groq",
            "deepseek",
            "xai",
            "mistral",
            "openai_compatible",
        ):
            return False
        if prov == "gemini" and "gemma" in str(self.model_name or "").lower():
            return False
        if should_skip_native_tools_for_reasoning(prov, self.model_name, self.effort_level):
            return False
        return True

    def get_active_tool_specs(self) -> List[Dict[str, Any]]:
        """Returns JSON-schema tool specs filtered by active execution_mode."""
        specs: List[Dict[str, Any]] = []
        for spec in BUILTIN_TOOL_SPECS:
            allowed, _ = self.is_tool_allowed(spec["name"], is_mcp=False)
            if allowed:
                specs.append(dict(spec))

        include_mutating = self.execution_mode != "Read-Only"
        try:
            for desc in self.mcp_manager.get_active_tools(include_mutating=include_mutating):
                schema = desc.get("inputSchema")
                if not isinstance(schema, dict):
                    schema = {"type": "object", "properties": {}}
                specs.append({
                    "name": desc["qualified_name"],
                    "description": str(desc.get("description") or ""),
                    "parameters": schema,
                })
        except Exception:
            pass
        return specs

    def _set_active_task_status(self, status: str, *, detail: str = "", error: str = "", result_preview: str = "") -> None:
        tid = self._active_task_id
        if not tid:
            return
        try:
            self.task_store.update_status(
                tid,
                status,
                detail=detail,
                error=error,
                result_preview=result_preview,
            )
        except Exception:
            pass

    def _mark_prompt_dirty(self) -> None:
        self._sys_prompt_dirty = True

    def set_workspace(self, path: Optional[Union[str, Path]]) -> Path:
        """
        Host PC üzerinde ajanın çalışacağı hedef proje dizinini (Workspace) bağlar.
        Tüm dosya araçları ve execute_terminal bu dizini temel alır; cache/ ve logs/
        sabit olarak OmniAgent_IDE PROJECT_ROOT dizininde kalır.
        """
        if path is None or str(path).strip() == "":
            self.workspace_dir = None
            self._mark_prompt_dirty()
            return set_workspace_dir(None)
        resolved = set_workspace_dir(path)
        self.workspace_dir = resolved
        self._mark_prompt_dirty()
        print(f"[Workspace] Hedef proje bağlandı: {resolved}")
        return resolved

    def set_model_config(self, entry: Dict[str, Any]):
        """
        ModelRegistry kaydından tam dinamik model konfigürasyonunu uygular
        (sağlayıcı, model_id, base_url, api_key_name, max_ctx, temperature, custom_system_prompt).
        """
        with self._state_lock:
            provider = str(entry.get("provider", "ollama")).strip().lower()
            model_id = str(entry.get("model_id", "")).strip()
            self.active_model_entry_id = str(entry.get("id", "")).strip() or None
            self.custom_base_url = str(entry.get("base_url", "")).strip()
            self.custom_api_key_name = str(entry.get("api_key_name", "")).strip()
            self.custom_system_prompt = str(entry.get("custom_system_prompt", "")).strip()
            self.model_memory = str(entry.get("model_memory", "") or "").strip()
            try:
                self.custom_temperature = float(entry["temperature"]) if entry.get("temperature") is not None else None
            except (TypeError, ValueError):
                self.custom_temperature = None

            self.set_model(provider, model_id, preserve_custom=True)

            try:
                custom_ctx = int(entry.get("max_ctx", 0))
            except (TypeError, ValueError):
                custom_ctx = 0
            if custom_ctx >= 1024:
                self.model_max_ctx = custom_ctx
                effort_ctx = EFFORT_CONFIG.get(self.effort_level.lower(), {}).get("num_ctx", self.model_max_ctx)
                # Bulut modellerde kullanıcının seçtiği context tavanı doğrudan uygulanır; yerel Ollama'da RAM korumalı efor sınırı uygulanır
                self.num_ctx = custom_ctx if provider != "ollama" else min(self.model_max_ctx, effort_ctx)
                self.active_num_ctx = self.num_ctx

    def set_model(self, provider: str, model_name: str, preserve_custom: bool = False):
        """
        Model ve sağlayıcıyı günceller.
        Ollama modellerini yerel optimize edilmiş Modelfile isimlerine eşler.
        (Hata Maddesi d: active_num_ctx güncellenir)
        """
        with self._state_lock:
            self.provider = provider.lower().strip()
            raw_model = model_name.strip()

            if not preserve_custom:
                self.active_model_entry_id = None
                self.custom_base_url = ""
                self.custom_api_key_name = ""
                self.custom_temperature = None
                self.custom_system_prompt = ""
                self.model_memory = ""

            # Ollama için optimize edilmiş modelfile eşlemesi
            if self.provider == "ollama":
                self.model_name = OLLAMA_MODEL_MAPPING.get(raw_model, raw_model)
            elif self.provider == "deepseek":
                low = raw_model.lower()
                if low in ("deepseek-chat", "deepseek-reasoner"):
                    self.model_name = low
                elif "reasoner" in low or "pro" in low or "r1" in low:
                    self.model_name = "deepseek-reasoner"
                elif "flash" in low or "chat" in low:
                    self.model_name = "deepseek-chat"
                else:
                    self.model_name = raw_model
            else:
                self.model_name = raw_model

            # Modele özgü context ve token ayarlarını yenile
            self._update_context_size()
            self._mark_prompt_dirty()
            print(f"[Model] Seçildi: {raw_model} -> Aktif: {self.model_name} ({self.provider.upper()}) | Context: {self.active_num_ctx}")

    def _update_context_size(self):
        """
        Model mimarisine ve parametre boyutuna göre maksimum context tavanını belirler
        ve aktif efor ayarıyla uyumlu effective num_ctx değerini senkronize eder.
        """
        model_lower = self.model_name.lower()
        if "claude" in model_lower:
            self.model_max_ctx = 200000
        elif "gemini" in model_lower:
            self.model_max_ctx = 1048576 if self.provider != "ollama" else 32768
        elif any(tok in model_lower for tok in ("gpt-4", "gpt-5", "o1", "o3", "o4")):
            self.model_max_ctx = 128000
        elif "grok" in model_lower:
            self.model_max_ctx = 131072
        elif "mistral" in model_lower:
            self.model_max_ctx = 128000
        elif "deepseek" in model_lower:
            self.model_max_ctx = 128000 if self.provider != "ollama" else 32768
        elif "phi" in model_lower:
            self.model_max_ctx = 32768
        elif "qwen" in model_lower:
            self.model_max_ctx = 131072 if self.provider != "ollama" else 16384
        elif "granite" in model_lower:
            self.model_max_ctx = 32768
        elif "llama" in model_lower:
            self.model_max_ctx = 8192
        else:
            self.model_max_ctx = 8192

        effort_ctx = EFFORT_CONFIG.get(self.effort_level.lower(), {}).get("num_ctx", self.model_max_ctx)
        self.num_ctx = self.model_max_ctx if self.provider != "ollama" else min(self.model_max_ctx, effort_ctx)
        self.active_num_ctx = self.num_ctx

    def set_effort(self, level: str):
        """
        Kullanıcının seçtiği efor (thinking/kaynak) seviyesini ayarlar.
        (Low, Medium, High, Max değerlerini hem büyük hem küçük harfle destekler)
        """
        normalized_level = level.lower().strip()
        if normalized_level in EFFORT_CONFIG:
            cfg = EFFORT_CONFIG[normalized_level]
            self.effort_level = normalized_level.capitalize()
            self.max_iterations = cfg["max_iterations"]
            self.num_predict = cfg["max_tokens"]
            model_cap = getattr(self, "model_max_ctx", cfg["num_ctx"])
            self.num_ctx = model_cap if self.provider != "ollama" else min(model_cap, cfg["num_ctx"])
            self.active_num_ctx = self.num_ctx
            self.thinking_steps = cfg.get("thinking_steps", 2)
            self.budget_tokens = cfg.get("budget_tokens", 4096)
            self._mark_prompt_dirty()
            print(f"[Effort] Düzey: {self.effort_level} | Max Iter: {self.max_iterations} | Max Token: {self.num_predict} | Thinking Steps: {self.thinking_steps} | Budget: {self.budget_tokens} | Context: {self.active_num_ctx}")
        else:
            print(f"[Effort] Geçersiz seviye: {level}. Geçerli seçenekler: Low, Medium, High, Max")

    @property
    def god_mode(self) -> bool:
        """Geriye dönük uyumluluk özelliği: Turbo modunda True döndürür."""
        return self.execution_mode == "Turbo"

    @god_mode.setter
    def god_mode(self, enabled: bool):
        self.execution_mode = "Turbo" if bool(enabled) else "Full Ask"

    def set_execution_mode(self, mode: str):
        """
        Antigravity tarzı 3 yürütme modundan birini etkinleştirir:
        - 'Turbo'     : Tüm araçlar onay sormadan tam otonom çalışır.
        - 'Full Ask'  : Dosya yazma/yama, terminal ve bellek okuma öncesi GUI onayı ister.
        - 'Read-Only' : Hem prompt şemasında hem yürütücü kapısında mutasyon/terminal kesin engellenir.
        """
        with self._state_lock:
            self.execution_mode = normalize_execution_mode(mode)
            self._mark_prompt_dirty()
        print(f"[Execution Mode] Aktif mod: {self.execution_mode}")

    def set_god_mode(self, enabled: bool):
        """Geriye dönük uyumluluk: True -> Turbo, False -> Full Ask."""
        self.set_execution_mode("Turbo" if bool(enabled) else "Full Ask")

    def set_approval_callback(self, callback: Optional[Callable[[str, Dict[str, Any]], bool]]):
        """Full Ask modunda araç yürütme öncesi kullanıcı onayı alacak callback'i atar."""
        self.approval_callback = callback

    def set_language(self, lang: str):
        """Ajanın varsayılan yanıt dilini ('EN' veya 'TR') günceller."""
        normalized = str(lang or "EN").strip().upper()
        self.response_language = normalized if normalized in ("EN", "TR") else "EN"
        self._mark_prompt_dirty()

    def set_hardware_tuning(self, tuning: Optional[Dict[str, Any]]):
        """OOBE donanım taramasından gelen otomatik num_ctx / num_gpu / num_thread profilini uygular."""
        if not isinstance(tuning, dict):
            return
        with self._state_lock:
            self.auto_tuned_hardware = dict(tuning)
            if self.provider == "ollama" and tuning.get("num_ctx"):
                try:
                    tuned_ctx = int(tuning["num_ctx"])
                    if tuned_ctx >= 2048:
                        self.num_ctx = min(self.model_max_ctx, tuned_ctx)
                        self.active_num_ctx = self.num_ctx
                except (TypeError, ValueError):
                    pass

    def set_status_callback(self, callback: Callable[[str], None]):
        """Arayüz durum çubuğuna bilgi basmak için callback atar."""
        self.status_callback = callback

    def _get_effective_temperature(self, base_effort_temp: float) -> float:
        """
        Özel model sıcaklığı tanımlıysa onu, değilse model ailesi tablosunu
        (Granite=0.1, Qwen=0.15, Phi=0.2, Llama=0.4) veya efor sıcaklığını döndürür.
        """
        if self.custom_temperature is not None:
            return self.custom_temperature
        model_lower = self.model_name.lower()
        for key, temp in MODEL_TEMPERATURES.items():
            if key in model_lower:
                return temp
        return base_effort_temp

    # ------------------------------------------------------------------------
    # 4.2 Ortak Sistem Promptu ve Mod Bazlı Araç Şeması
    # ------------------------------------------------------------------------

    def _build_system_prompt(self) -> str:
        """Delegates system prompt assembly (Blueprint, Memory, Archive, Skills, Tools) to core/prompt_builder.py."""
        active_workspace = str(self.workspace_dir or get_workspace_dir())
        prompt = build_system_prompt(self, active_workspace)
        self._cached_sys_prompt_chars = len(prompt)
        try:
            if self.uses_native_tool_calling():
                self._cached_tools_chars = len(json.dumps(self.get_active_tool_specs(), ensure_ascii=False))
            else:
                self._cached_tools_chars = 0
        except Exception:
            self._cached_tools_chars = 0
        self._sys_prompt_dirty = False
        return prompt

    # ------------------------------------------------------------------------
    # 4.3 API Anahtar Yönetimi
    # ------------------------------------------------------------------------

    def reload_api_keys(self) -> Dict[str, str]:
        """cache/keys.json dosyasını yeniden başlatma gerektirmeden anında tazeler."""
        with self._state_lock:
            self._api_keys.clear()
            fresh = self.model_registry.load_api_keys()
            self._api_keys.update(fresh)
            return dict(self._api_keys)

    def _get_api_key(self, key_name: str) -> str:
        """
        cache/keys.json dosyasından API anahtarını güvenle okur.
        (Hata Maddesi h: Dosya yoksa ERR_API_KEYS uyarısı verir ve boş döndürür)
        """
        with self._state_lock:
            if key_name in self._api_keys and self._api_keys[key_name]:
                return self._api_keys[key_name]

            keys_path = CACHE_DIR / "keys.json"
            if not keys_path.exists():
                print(f"[UYARI] [HATA KODU: ERR_API_KEYS] {keys_path} dosyası bulunamadı!")
                print("Lütfen 'cache/keys.json' şablonunu oluşturup API anahtarlarınızı girin.")
                return ""

            try:
                with open(keys_path, "r", encoding="utf-8") as f:
                    keys_data = json.load(f)
                    if not isinstance(keys_data, dict):
                        print(f"[UYARI] [HATA KODU: ERR_API_KEYS] {keys_path} geçerli bir JSON sözlüğü değil.")
                        return ""
                    
                    val = str(keys_data.get(key_name, "") or "").strip()
                    self._api_keys[key_name] = val
                    return val
            except Exception as e:
                print(f"[HATA] [HATA KODU: ERR_API_KEYS] keys.json okunamadı: {e}")
                return ""


    # ------------------------------------------------------------------------
    # 4.4 Donanım Optimizasyonu (Psutil Analizi)
    # ------------------------------------------------------------------------

    def _get_hardware_options(self) -> Dict[str, Any]:
        """
        Prompt 3 Maddesi c: RAM ve CPU durumuna göre dinamik donanım seçenekleri üretir.
        - RAM < 4GB ise num_ctx = 4096
        - RAM < 2GB ise num_ctx = 2048
        - CPU çekirdeklerine göre num_thread (maksimum 4 thread)
        - num_gpu = -1 (Tüm katmanlar GPU'ya offload)
        """
        base_temp = EFFORT_CONFIG.get(self.effort_level.lower(), {}).get("temperature", 0.5)
        effective_temp = self._get_effective_temperature(base_temp)

        tuned = getattr(self, "auto_tuned_hardware", {}) or {}
        raw_tuned_thread = tuned.get("num_thread")
        has_tuned_thread = (
            not isinstance(raw_tuned_thread, bool)
            and raw_tuned_thread is not None
        )
        tuned_thread = 4
        if has_tuned_thread:
            try:
                parsed_thread = int(raw_tuned_thread)
                if parsed_thread >= 1:
                    tuned_thread = parsed_thread
                else:
                    has_tuned_thread = False
            except (TypeError, ValueError):
                has_tuned_thread = False

        options = {
            "temperature": effective_temp,
            "top_p": 0.9,
            "num_ctx": self.num_ctx,
            "num_predict": self.num_predict,
            "num_gpu": int(tuned.get("num_gpu", -1)),
            "use_mmap": True,
            "num_thread": tuned_thread,
        }

        if psutil is not None:
            try:
                if self.provider == "ollama":
                    vm = psutil.virtual_memory()
                    available_gb = vm.available / (1024 ** 3)

                    if available_gb < 2.0:
                        options["num_ctx"] = min(self.num_ctx, 2048)
                        self.active_num_ctx = options["num_ctx"]
                        print(f"[Donanım] Kritik RAM ({available_gb:.2f} GB kullanılabilir). num_ctx -> 2048.")
                    elif available_gb < 4.0:
                        options["num_ctx"] = min(self.num_ctx, 4096)
                        self.active_num_ctx = options["num_ctx"]
                        print(f"[Donanım] Düşük RAM ({available_gb:.2f} GB kullanılabilir). num_ctx -> 4096.")
                    else:
                        self.active_num_ctx = self.num_ctx
                else:
                    self.active_num_ctx = self.num_ctx

                # Fiziksel çekirdek sayısına göre thread yapılandır (OOBE otomatik ayarı yoksa)
                if not has_tuned_thread:
                    physical_cores = psutil.cpu_count(logical=False) or 2
                    options["num_thread"] = min(max(physical_cores, 1), 4)

            except Exception as e:
                print(f"[Donanım] Psutil inceleme hatası: {e}")

        return options

    # ------------------------------------------------------------------------
    # 4.5 Bağlam Yönetimi ve Bellek Süpürücü (Memory Sweeper)
    # ------------------------------------------------------------------------

    def get_context_stats(self) -> Dict[str, Any]:
        """Non-blocking cached context stats for the 2s GUI monitor (zero repeated disk I/O)."""
        acquired = self._state_lock.acquire(blocking=False)
        if not acquired:
            return dict(self._last_context_stats)
        try:
            max_ctx = max(1024, int(getattr(self, "active_num_ctx", self.num_ctx) or 8192))
            if self._sys_prompt_dirty or self._cached_sys_prompt_chars <= 0:
                self._cached_sys_prompt_chars = len(self._build_system_prompt())
            sys_chars = self._cached_sys_prompt_chars
            tools_chars = self._cached_tools_chars
            hist_chars = sum(len(str(m.get("content", ""))) for m in self.conversation_history)
            est_tokens = max(1, int((sys_chars + tools_chars + hist_chars) / 3.5))
            api_pt = int(getattr(self, "_last_api_prompt_tokens", 0) or 0)
            used_tokens = max(est_tokens, api_pt) if api_pt > 0 else est_tokens
            fill_pct = min(100, int(round((used_tokens / max_ctx) * 100)))
            stats = {
                "used_tokens": used_tokens,
                "max_ctx": max_ctx,
                "fill_pct": fill_pct,
                "message_count": len(self.conversation_history),
                "api_prompt_tokens": api_pt,
            }
            self._last_context_stats = stats
            return dict(stats)
        finally:
            self._state_lock.release()

    def _manage_context(self):
        """
        Cline-style two-stage Smart Context Compaction:
        1. Compact oversized older tool outputs (>1200 chars outside last 4 messages).
        2. If history still exceeds 85% char budget or 24 messages, preserve last 6
           messages and summarize older user goals, touched files, tool actions & errors.
        """
        active_ctx = max(1024, int(getattr(self, "active_num_ctx", self.num_ctx) or 8192))
        max_chars = int(active_ctx * 3.5 * 0.85)
        tool_prefixes = ("Araç sonucu:", "Tool result:")

        # Stage 1: Compact oversized older tool outputs in-place
        if len(self.conversation_history) > 4:
            cutoff = len(self.conversation_history) - 4
            for idx in range(cutoff):
                msg = self.conversation_history[idx]
                content = str(msg.get("content", ""))
                if msg.get("role") == "user" and content.startswith(tool_prefixes) and len(content) > 1200:
                    head = content[:600].rstrip()
                    tail = content[-250:].lstrip()
                    compacted = f"{head}\n... [compacted {len(content) - 850} chars] ...\n{tail}"
                    self.conversation_history[idx] = {**msg, "content": compacted}

        sys_prompt_chars = self._cached_sys_prompt_chars or len(self._build_system_prompt())
        history_chars = sum(len(str(m.get("content", ""))) for m in self.conversation_history)
        total_chars = sys_prompt_chars + history_chars
        history_len = len(self.conversation_history)

        should_sweep = (
            history_len > 24
            or total_chars > max_chars
            or (self._interaction_count > 0 and self._interaction_count % 10 == 0 and history_len > 15)
        )

        if should_sweep and history_len > 6:
            recent_messages = self.conversation_history[-6:]
            older_messages = self.conversation_history[:-6]

            goals: List[str] = []
            tools_seen: List[str] = []
            errors_seen: List[str] = []
            assistant_notes: List[str] = []
            for msg in older_messages:
                role = msg.get("role", "")
                content = str(msg.get("content", "")).strip()
                if role == "user":
                    if content.startswith(tool_prefixes):
                        if '"success": false' in content.lower() or '"error"' in content.lower():
                            errors_seen.append(content[:120].replace("\n", " "))
                        m_fp = re.search(r'"file_path"\s*:\s*"([^"]+)"', content)
                        if m_fp:
                            tools_seen.append(f"touched:{m_fp.group(1)}")
                    elif not content.startswith(("[BELLEK SÜPÜRÜCÜ", "[MEMORY SWEEPER")):
                        goals.append(content[:160].replace("\n", " "))
                elif role == "assistant":
                    m_tool = re.search(r'"tool"\s*:\s*"([^"]+)"', content)
                    if m_tool:
                        tools_seen.append(m_tool.group(1))
                    elif content.startswith(("HATA:", "ERROR:")):
                        errors_seen.append(content[:120].replace("\n", " "))
                    elif "{" not in content:
                        assistant_notes.append(content[:120].replace("\n", " "))

            parts = ["[MEMORY SWEEPER — COMPACTED CONTEXT SUMMARY]"]
            if goals:
                parts.append("Goals: " + " | ".join(goals[-4:]))
            if tools_seen:
                parts.append("Tools/Files: " + ", ".join(list(dict.fromkeys(tools_seen))[-10:]))
            if errors_seen:
                parts.append("Errors: " + " | ".join(errors_seen[-3:]))
            if assistant_notes:
                parts.append("Notes: " + " | ".join(assistant_notes[-3:]))
            if len(parts) == 1:
                parts.append("Previous tool steps were compacted to free context budget.")

            self.conversation_history = [{"role": "user", "content": "\n".join(parts)}] + recent_messages
            print(f"[Memory Sweeper] Compacted context: {history_len} -> {len(self.conversation_history)} messages.")

    # ------------------------------------------------------------------------
    # 4.6 Araç Yürütme ve Güvenlik Denetimi
    # ------------------------------------------------------------------------

    def _execute_tool(
        self,
        tool_name: str,
        parameters: Dict[str, Any],
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """
        Model tarafından talep edilen yerleşik veya dinamik MCP aracını aktif yürütme moduna
        (Turbo / Full Ask / Read-Only) göre yürütür.
        - Read-Only : Mutasyon/terminal/bellek araçları ve mutating MCP araçları kesin reddedilir.
        - Full Ask  : write_file, patch_file, execute_terminal, read_memory ve mutating MCP araçları
                      öncesi kullanıcı onayı (ToolApprovalDialog) istenir.
        - Turbo     : Tüm aktif yerleşik ve MCP araçları otonom yürütülür.
        """
        mode = self.execution_mode
        active_cwd = str(self.workspace_dir or get_workspace_dir())

        # 0. Interactive ask_user clarification broker (available across all execution modes)
        if tool_name == "ask_user":
            question = str((parameters or {}).get("question", "")).strip()
            if not question:
                return {"success": False, "error": "ask_user requires a non-empty 'question' parameter."}
            if self._ask_user_callback is None and not self.ask_user_broker.has_listener():
                return {"success": False, "error": "Interactive ask_user channel is not attached."}
            options = (parameters or {}).get("options") or []
            if not isinstance(options, list):
                options = []
            default_val = str((parameters or {}).get("default", "") or "")
            self._set_active_task_status("waiting_for_user", detail=f"ask_user: {question[:120]}")
            try:
                res = self.ask_user_broker.ask(
                    question,
                    options=options,
                    default=default_val,
                    cancel_event=cancel_event,
                    on_request=self._ask_user_callback,
                )
            finally:
                if not (cancel_event and cancel_event.is_set()):
                    self._set_active_task_status("running", detail="resumed after ask_user")
            return res

        # 0.5 Loop guard check (throttles identical failing/repeating calls)
        blocked = self.loop_guard.check_before_call(tool_name, parameters)
        if blocked is not None:
            return blocked

        # 1. Dinamik MCP Araç Yönlendiricisi (mcp__<server>__<tool>)
        if parse_qualified_tool_name(tool_name) is not None:
            desc = self.mcp_manager.get_tool_descriptor(tool_name)
            if desc is None:
                res = {"success": False, "error": f"Bilinmeyen veya devre dışı MCP aracı: '{tool_name}'"}
                self.loop_guard.record_result(tool_name, parameters, res, active_cwd)
                return res

            is_mutating = desc.get("access_mode", "mutating") != "read_only"

            allowed, _reason = self.is_tool_allowed(tool_name, is_mcp=True, mcp_mutating=is_mutating)
            if not allowed:
                return {
                    "success": False,
                    "error": f"Read-Only mode active: MCP tool '{tool_name}' is blocked.",
                    "blocked_by_mode": "Read-Only",
                }

            if mode == "Full Ask" and is_mutating:
                if self.approval_callback is None:
                    return {
                        "success": False,
                        "error": f"Full Ask modu aktif ancak onay kanalı bağlı değil; '{tool_name}' MCP aracı güvenlik gereği engellendi.",
                        "blocked_by_mode": "Full Ask",
                    }
                self._set_active_task_status("waiting_for_user", detail=f"approval: {tool_name}")
                try:
                    approved = bool(self.approval_callback(tool_name, dict(parameters or {})))
                except Exception as cb_err:
                    return {
                        "success": False,
                        "error": f"Full Ask onay penceresi hatası ({tool_name}): {cb_err}",
                        "blocked_by_mode": "Full Ask",
                    }
                finally:
                    if not (cancel_event and cancel_event.is_set()):
                        self._set_active_task_status("running", detail=f"after approval: {tool_name}")
                if not approved:
                    return {
                        "success": False,
                        "error": f"Full Ask onayı reddedildi: Kullanıcı '{tool_name}' MCP aracının çalıştırılmasına izin vermedi.",
                        "rejected_by_user": True,
                    }

            res = self.mcp_manager.call_qualified_tool(
                tool_name,
                arguments=dict(parameters or {}),
                cwd=active_cwd,
                cancel_event=cancel_event,
            )
            self.loop_guard.record_result(tool_name, parameters, res, active_cwd)
            return res

        # 2. Yerleşik Araçlar
        if not TOOLS or tool_name not in TOOLS:
            return {"success": False, "error": f"Bilinmeyen araç: '{tool_name}'"}

        # Katman 2 (Yürütücü Kapısı): Read-Only modunda mutasyon araçları kesin engellenir
        allowed, _reason = self.is_tool_allowed(tool_name, is_mcp=False)
        if not allowed:
            return {
                "success": False,
                "error": f"Read-Only mode active: tool '{tool_name}' is blocked.",
                "blocked_by_mode": "Read-Only",
            }

        # Full Ask: Mutasyon/yetkili araçlar öncesi thread-safe kullanıcı onayı
        if mode == "Full Ask" and tool_name in APPROVAL_REQUIRED_TOOLS:
            if self.approval_callback is None:
                return {
                    "success": False,
                    "error": f"Full Ask modu aktif ancak onay kanalı bağlı değil; '{tool_name}' güvenlik gereği engellendi.",
                    "blocked_by_mode": "Full Ask",
                }
            self._set_active_task_status("waiting_for_user", detail=f"approval: {tool_name}")
            try:
                approved = bool(self.approval_callback(tool_name, dict(parameters)))
            except Exception as cb_err:
                return {
                    "success": False,
                    "error": f"Full Ask onay penceresi hatası ({tool_name}): {cb_err}",
                    "blocked_by_mode": "Full Ask",
                }
            finally:
                if not (cancel_event and cancel_event.is_set()):
                    self._set_active_task_status("running", detail=f"after approval: {tool_name}")
            if not approved:
                return {
                    "success": False,
                    "error": f"Full Ask onayı reddedildi: Kullanıcı '{tool_name}' aracının çalıştırılmasına izin vermedi.",
                    "rejected_by_user": True,
                }

        # Unchanged read_file cache hit
        if tool_name == "read_file":
            cached = self.loop_guard.get_cached_read(parameters, active_cwd)
            if cached is not None:
                self.loop_guard.record_result(tool_name, parameters, cached, active_cwd)
                return cached

        try:
            call_params = dict(parameters)
            if tool_name == "memorize":
                if "chat_id" not in call_params or not call_params["chat_id"]:
                    call_params["chat_id"] = self.chat_id
            elif tool_name == "execute_terminal":
                call_params["cancel_event"] = cancel_event
                if mode == "Turbo":
                    call_params.setdefault("privileged", True)
            elif mode == "Turbo" and tool_name in ("write_file", "patch_file", "read_memory"):
                # Turbo modunda yetkili köprü (sudo -n / Windows Admin) otomatik etkinleşir
                call_params.setdefault("privileged", True)

            # Checkpoint pre-edit snapshot for write_file / patch_file / search_replace_file
            ckpt_task_id = self._active_task_id or self.chat_id
            ckpt_target = ""
            if tool_name in ("write_file", "patch_file", "search_replace_file"):
                ckpt_target = str(call_params.get("file_path") or "").strip()
                if ckpt_target:
                    snap = self.checkpoint_store.capture_before(ckpt_task_id, ckpt_target, active_cwd)
                    if snap.get("captured"):
                        self._emit_activity(
                            "checkpoint",
                            f"[checkpoint] Captured {snap.get('rel_path', ckpt_target)}",
                            {"task_id": snap.get("task_id", ckpt_task_id), "rel_path": snap.get("rel_path", "")},
                        )

            self._emit_activity("tool_call", f"Running {tool_name}", {"tool": tool_name})
            tool_func = TOOLS[tool_name]
            result = tool_func(**call_params)
            if tool_name == "execute_terminal" and isinstance(result, dict) and self.terminal_output_callback is not None:
                try:
                    self.terminal_output_callback(dict(result))
                except Exception:
                    pass
            if tool_name in ("write_file", "patch_file", "search_replace_file") and isinstance(result, dict) and result.get("success") and ckpt_target:
                self.checkpoint_store.record_after(ckpt_task_id, ckpt_target, active_cwd)
                self._emit_activity("patch", f"Updated {ckpt_target} ({tool_name})", {"tool": tool_name, "file_path": ckpt_target, "task_id": ckpt_task_id})
                if self.auto_verify_enabled:
                    verify_res = run_auto_verify(active_cwd, cancel_event=cancel_event)
                    result = dict(result)
                    result["auto_verify"] = verify_res
                    if verify_res.get("ran"):
                        self._emit_activity(
                            "tool_result",
                            f"auto_verify {'passed' if verify_res['success'] else 'failed'} ({', '.join(verify_res.get('passed', []) + verify_res.get('failed', []))})",
                            {"tool": "auto_verify", "success": bool(verify_res["success"])},
                        )
            else:
                ok_flag = result.get("success") if isinstance(result, dict) else True
                self._emit_activity("tool_result", f"{tool_name} {'ok' if ok_flag else 'failed'}", {"tool": tool_name, "success": bool(ok_flag)})
            if tool_name in ("memorize", "archive") and isinstance(result, dict) and result.get("success"):
                self._mark_prompt_dirty()
            self.loop_guard.record_result(tool_name, parameters, result, active_cwd)
            return result
        except TypeError as te:
            if tool_name == "memorize":
                fact_val = parameters.get("fact") or parameters.get("chat_id") or str(parameters)
                res = TOOLS["memorize"](chat_id=self.chat_id, fact=str(fact_val))
                self.loop_guard.record_result(tool_name, parameters, res, active_cwd)
                return res
            res = {"success": False, "error": f"Araç parametre hatası ({tool_name}): {str(te)}"}
            self.loop_guard.record_result(tool_name, parameters, res, active_cwd)
            return res
        except Exception as e:
            res = {"success": False, "error": f"Araç yürütme istisnası ({tool_name}): {str(e)}"}
            self.loop_guard.record_result(tool_name, parameters, res, active_cwd)
            return res

    def _extract_tool_call(self, response: str) -> Optional[Dict[str, Any]]:
        """Model yanıtından kayıtlı araçlarla sınırlı JSON araç çağrısını doğrular ve çıkarır."""
        if validate_tool_call is not None:
            allowed = set(TOOLS.keys()) | {"ask_user"}
            try:
                allowed.update(
                    d["qualified_name"] for d in self.mcp_manager.get_active_tools(include_mutating=True)
                )
            except Exception:
                pass
            return validate_tool_call(response, allowed_tools=allowed)
        return None

    def _mock_llm_response(self, messages: List[Dict[str, str]]) -> str:
        """Deterministic offline LLM response generator for --mock-ai & pytest."""
        last_msg = messages[-1] if messages else {}
        last_content = str(last_msg.get("content", ""))
        if last_content.startswith(("Araç sonucu:", "Tool result:")):
            first_line = last_content.splitlines()[1] if len(last_content.splitlines()) > 1 else ""
            return f"MOCK_AI_DONE: {last_content[:260]}" if "{" in first_line else f"MOCK_AI_DONE: {last_content[:260]}"

        if last_content.startswith("MOCK_TOOL:"):
            parts = last_content.split(":", 2)
            if len(parts) == 3:
                tool_name = parts[1].strip()
                try:
                    params = json.loads(parts[2].strip())
                except Exception:
                    params = {}
                return json.dumps({"tool": tool_name, "parameters": params}, ensure_ascii=False)

        if last_content.startswith("MOCK_ASK:"):
            question = last_content.split(":", 1)[1].strip() or "Confirm?"
            return json.dumps({"tool": "ask_user", "parameters": {"question": question}}, ensure_ascii=False)

        return f"<thinking>Mock reasoning.</thinking>\n[Mock AI] Deterministic reply: {last_content[:200]}"

    # ------------------------------------------------------------------------
    # 4.7 Tek Birleşik Sağlayıcı Katmanı İletişimi (UnifiedLLMClient)
    # ------------------------------------------------------------------------

    def _call_llm_stream(
        self,
        messages: List[Dict[str, str]],
        hw_options: Dict[str, Any],
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Streams tokens to `stream_callback` and returns `(content, native_tool_call)`."""
        cb = self.stream_callback
        if self.mock_ai:
            full_text = self._mock_llm_response(messages)
            self.last_reasoning_content = "Mock reasoning."
            if cb is not None and full_text:
                step = max(8, len(full_text) // 4)
                for i in range(0, len(full_text), step):
                    if cancel_event is not None and cancel_event.is_set():
                        return _i18n_t("op_cancelled", lang=self.response_language), None
                    cb("text_delta", full_text[i : i + step])
            return full_text, None

        active_specs = self.get_active_tool_specs()
        allowed_names = {s["name"] for s in active_specs}
        text_parts: List[str] = []
        think_parts: List[str] = []
        native_tc: Optional[Dict[str, Any]] = None
        err_msg = ""

        for evt in self.llm_client.stream(
            provider=self.provider.lower(),
            model=self.model_name,
            messages=messages,
            temperature=hw_options.get("temperature", 0.5),
            max_tokens=hw_options.get("num_predict", self.num_predict),
            num_ctx=hw_options.get("num_ctx", self.active_num_ctx),
            top_p=hw_options.get("top_p", 0.9),
            num_thread=hw_options.get("num_thread"),
            num_gpu=hw_options.get("num_gpu", -1),
            use_mmap=hw_options.get("use_mmap", True),
            base_url=self.custom_base_url,
            api_key_name=self.custom_api_key_name,
            tools=active_specs,
            cancel_event=cancel_event,
            language=self.response_language,
            effort_level=self.effort_level,
            budget_tokens=self.budget_tokens,
        ):
            etype = evt.get("type")
            if etype == "cancelled":
                return _i18n_t("op_cancelled", lang=self.response_language), None
            if etype == "error":
                err_msg = str(evt.get("error") or "Stream error")
                break
            if etype == "usage":
                pt = evt.get("prompt_tokens")
                if isinstance(pt, int) and pt > 0:
                    self._last_api_prompt_tokens = pt
            elif etype == "thinking_delta":
                delta = str(evt.get("text") or "")
                if delta:
                    think_parts.append(delta)
                    if cb is not None:
                        cb("thinking_delta", delta)
            elif etype == "text_delta":
                delta = str(evt.get("text") or "")
                if delta:
                    text_parts.append(delta)
                    if cb is not None:
                        cb("text_delta", delta)
            elif etype == "tool_call" and native_tc is None:
                cand = evt.get("tool_call")
                if isinstance(cand, dict) and cand.get("tool") in allowed_names:
                    native_tc = cand

        if err_msg:
            return err_msg, None
        reasoning = "".join(think_parts).strip()
        content = "".join(text_parts)
        if reasoning:
            self.last_reasoning_content = reasoning
            if "<thinking>" not in content and "<think>" not in content:
                content = f"<thinking>\n{reasoning}\n</thinking>\n\n{content}"
        return content, native_tc

    def _call_llm(
        self,
        messages: List[Dict[str, str]],
        hw_options: Dict[str, Any],
        provider_override: Optional[str] = None,
        model_override: Optional[str] = None
    ) -> str:
        """Tüm yerel ve bulut LLM çağrılarını UnifiedLLMClient üzerinden yürütür."""
        if self.mock_ai:
            self.last_reasoning_content = "Mock reasoning."
            return self._mock_llm_response(messages)

        active_provider = (provider_override or self.provider).lower()
        active_model = model_override or self.model_name
        use_custom = provider_override is None

        content, reasoning = self.llm_client.generate(
            provider=active_provider,
            model=active_model,
            messages=messages,
            temperature=hw_options.get("temperature", 0.5),
            max_tokens=hw_options.get("num_predict", self.num_predict),
            num_ctx=hw_options.get("num_ctx", self.active_num_ctx),
            top_p=hw_options.get("top_p", 0.9),
            num_thread=hw_options.get("num_thread"),
            num_gpu=hw_options.get("num_gpu", -1),
            use_mmap=hw_options.get("use_mmap", True),
            base_url=self.custom_base_url if use_custom else "",
            api_key_name=self.custom_api_key_name if use_custom else "",
            language=self.response_language,
            effort_level=self.effort_level,
            budget_tokens=self.budget_tokens,
        )
        api_pt = (self.llm_client.last_usage or {}).get("prompt_tokens")
        if isinstance(api_pt, int) and api_pt > 0:
            self._last_api_prompt_tokens = api_pt
        if reasoning:
            self.last_reasoning_content = reasoning
        return content

    def _log_api_error(self, model: str, status_code: str, error_msg: str):
        """API ve model bağlantı hatalarını logs/api_errors.log dosyasına kaydeder."""
        try:
            log_file = LOGS_DIR / "api_errors.log"
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"[{timestamp}] Model: {model} | Kod: {status_code} | Hata: {error_msg}\n")
        except Exception:
            pass

    # ------------------------------------------------------------------------
    # 4.8 ReAct (Düşünme ve Eyleme Geçme) Ana Sohbet Döngüsü
    # ------------------------------------------------------------------------

    def _is_chat_aborted(self, cancel_event: Optional[threading.Event], expected_chat_id: str) -> bool:
        """Retired worker'ların iptal sonrası veya sohbet değiştikten sonra yazmasını (race condition) engeller."""
        if cancel_event and cancel_event.is_set():
            return True
        with self._state_lock:
            return self.chat_id != expected_chat_id

    def _safe_append_and_save(
        self,
        expected_chat_id: str,
        cancel_event: Optional[threading.Event],
        message: Dict[str, str],
        save: bool = False,
    ) -> bool:
        """Yalnızca aktif sohbet kimliği değişmediyse ve iptal edilmediyse geçmişe ekler ve kaydeder."""
        with self._state_lock:
            if (cancel_event and cancel_event.is_set()) or self.chat_id != expected_chat_id:
                return False
            self.conversation_history.append(message)
            if save:
                self.save_chat()
            return True

    def chat(self, user_message: str, cancel_event: Optional[threading.Event] = None) -> str:
        """
        Kullanıcı mesajını kabul eder, ReAct döngüsü işletir, araçları tetikler ve yanıt döndürür.
        TaskStateStore & TaskHistoryStore üzerinden yaşam döngüsünü atomik kaydeder.
        """
        self.loop_guard.reset()
        task_record = self.task_store.create_task(
            self.chat_id,
            user_message,
            model=self.model_name,
            provider=self.provider,
            mode=self.execution_mode,
        )
        task_id = task_record["task_id"]
        self._active_task_id = task_id
        self._set_active_task_status("running", detail="ReAct loop started")
        final_status = "completed"
        final_error = ""
        final_result = ""

        try:
            final_result = self._chat_impl(user_message, cancel_event=cancel_event)
            if cancel_event and cancel_event.is_set():
                final_status = "stopped"
            elif final_result == _i18n_t("op_cancelled", lang=self.response_language):
                final_status = "stopped"
            elif isinstance(final_result, str) and final_result.startswith(("HATA:", "ERROR:", "[HATA KODU:", "ReAct Döngü Hatası:")):
                final_status = "failed"
                final_error = final_result[:400]
            return final_result
        except Exception as exc:
            final_status = "failed"
            final_error = str(exc)[:400]
            raise
        finally:
            try:
                updated = self.task_store.update_status(
                    task_id,
                    final_status,
                    error=final_error,
                    result_preview=str(final_result or "")[:300],
                )
                self.task_history.record(updated)
            except Exception:
                pass
            if self._active_task_id == task_id:
                self._active_task_id = None

    def _chat_impl(self, user_message: str, cancel_event: Optional[threading.Event] = None) -> str:
        """
        Internal ReAct loop implementation invoked by chat().
        """
        with self._state_lock:
            expected_chat_id = self.chat_id
            if cancel_event and cancel_event.is_set():
                return _i18n_t("op_cancelled", lang=self.response_language)
            self._interaction_count += 1
            self.conversation_history.append({"role": "user", "content": user_message})
            self.save_chat()

            # Efor ve Donanım Ayarlarını Çek (bulut modellerde max_ctx korunur; yerelde RAM/efor sınırı uygulanır)
            cfg = EFFORT_CONFIG.get(self.effort_level.lower(), EFFORT_CONFIG["medium"])
            self.num_predict = cfg["max_tokens"]
            model_cap = getattr(self, "model_max_ctx", cfg["num_ctx"])
            self.num_ctx = model_cap if self.provider != "ollama" else min(model_cap, cfg["num_ctx"])
            self.active_num_ctx = self.num_ctx
            self.max_iterations = cfg["max_iterations"]

            hw_options = self._get_hardware_options()
            hw_options["num_predict"] = self.num_predict
            hw_options["num_ctx"] = self.active_num_ctx

            # Bağlam Temizliği (Memory Sweeper)
            self._manage_context()

            max_allowed_iterations = min(self.max_iterations + 2, 8)
            current_max_iterations = self.max_iterations
            active_ws = str(self.workspace_dir or get_workspace_dir())

        # FIELD-2: Lazy auto-discovery for enabled MCP servers with empty tools_cache
        try:
            disc_summary = self.mcp_manager.ensure_discovered(cwd=active_ws, cancel_event=cancel_event)
            if disc_summary.get("discovered"):
                self._mark_prompt_dirty()
            if disc_summary.get("errors") and self.status_callback:
                err_txt = "; ".join(
                    f"{e['server_name']}: {e['error'][:80]}" for e in disc_summary["errors"][:3]
                )
                self.status_callback(_i18n_t("mcp_autodiscover_warn", lang=self.response_language, detail=err_txt))
        except Exception:
            pass

        iteration = 0

        while iteration < current_max_iterations:
            if self._is_chat_aborted(cancel_event, expected_chat_id):
                return _i18n_t("op_cancelled", lang=self.response_language)

            iteration += 1

            if self.status_callback:
                from core.i18n import t as _t
                self.status_callback(_t("status_thinking_iter", iter=iteration, max_iter=current_max_iterations))

            try:
                # Sistem Promptu ve Konuşma Geçmişini Birleştir (anlık kopya ile thread-safe)
                with self._state_lock:
                    if self._is_chat_aborted(cancel_event, expected_chat_id):
                        return _i18n_t("op_cancelled", lang=self.response_language)
                    messages = [{"role": "system", "content": self._build_system_prompt()}] + list(self.conversation_history)

                # LLM Çıktısını Al (stream_callback bağlıysa gerçek token streaming + native tool calling)
                native_tool_call: Optional[Dict[str, Any]] = None
                if self.stream_callback is not None:
                    assistant_message, native_tool_call = self._call_llm_stream(
                        messages, hw_options, cancel_event=cancel_event
                    )
                else:
                    assistant_message = self._call_llm(messages, hw_options)

                if self._is_chat_aborted(cancel_event, expected_chat_id):
                    return _i18n_t("op_cancelled", lang=self.response_language)

                # API Hatası Varsa Döngüyü Durdur ve Bildir
                if assistant_message.startswith(("HATA:", "ERROR:", "[HATA KODU:", "[ERROR CODE:")):
                    self._safe_append_and_save(
                        expected_chat_id, cancel_event,
                        {"role": "assistant", "content": assistant_message}, save=True
                    )
                    return assistant_message

                # Araç Çağrısı Kontrolü (native tool_call öncelikli, validate_tool_call fallback korunur)
                tool_call = native_tool_call or self._extract_tool_call(assistant_message)

                if tool_call:
                    tool_name = tool_call.get("tool", "")
                    parameters = tool_call.get("parameters", {})

                    if self.status_callback:
                        from core.i18n import t as _t
                        self.status_callback(_t("status_running_tool", tool=tool_name))

                    print(f"[ReAct] Araç Çağrısı: {tool_name} | Parametreler: {parameters}")
                    tool_result = self._execute_tool(tool_name, parameters, cancel_event=cancel_event)

                    if self._is_chat_aborted(cancel_event, expected_chat_id):
                        return _i18n_t("op_cancelled", lang=self.response_language)

                    # Asistanın araç çağrısını geçmişe ekle
                    if not self._safe_append_and_save(
                        expected_chat_id, cancel_event,
                        {"role": "assistant", "content": assistant_message}, save=False
                    ):
                        return _i18n_t("op_cancelled", lang=self.response_language)

                    is_error = tool_result.get("success") is False

                    # Auto-Debug Mekanizması: Hata varsa ve sınır aşılmadıysa ekstra iterasyon ver
                    if is_error and current_max_iterations < max_allowed_iterations:
                        current_max_iterations += 1
                        print(f"[Auto-Debug] Araç hatası tespit edildi. Ekstra hata ayıklama hakkı verildi ({current_max_iterations}/{max_allowed_iterations})")

                    # İterasyon sınırına ulaşıldıysa sonucu ilet ve son yanıtı hemen LLM'den al
                    if iteration >= current_max_iterations:
                        if not self._safe_append_and_save(
                            expected_chat_id, cancel_event,
                            {
                                "role": "user",
                                "content": (
                                    f"Araç sonucu:\n{json.dumps(tool_result, ensure_ascii=False, indent=2)}\n\n"
                                    "Maksimum araç adımına ulaşıldı. Artık yeni araç çağırma (JSON üretme); "
                                    "yukarıdaki araç sonucuna dayanarak kullanıcı sorusunu doğrudan ve anlaşılır biçimde yanıtla."
                                )
                            },
                            save=False
                        ):
                            return _i18n_t("op_cancelled", lang=self.response_language)
                        if self.status_callback:
                            from core.i18n import t as _t
                            self.status_callback(_t("status_finalizing"))
                        with self._state_lock:
                            if self._is_chat_aborted(cancel_event, expected_chat_id):
                                return _i18n_t("op_cancelled", lang=self.response_language)
                            final_messages = [{"role": "system", "content": self._build_system_prompt()}] + list(self.conversation_history)
                        final_response = self._call_llm(final_messages, hw_options)
                        if not self._safe_append_and_save(
                            expected_chat_id, cancel_event,
                            {"role": "assistant", "content": final_response}, save=True
                        ):
                            return _i18n_t("op_cancelled", lang=self.response_language)
                        return final_response
                    else:
                        tool_msg = f"Araç sonucu:\n{json.dumps(tool_result, ensure_ascii=False, indent=2)}"
                        if is_error:
                            tool_msg += "\n\n[Auto-Debug Bildirimi] İşlem başarısız oldu. Kullanıcıya hata bildirmeden hatayı analiz et ve doğru komutla tekrar dene."
                        if not self._safe_append_and_save(
                            expected_chat_id, cancel_event,
                            {"role": "user", "content": tool_msg}, save=False
                        ):
                            return _i18n_t("op_cancelled", lang=self.response_language)

                    continue

                else:
                    # Model doğrudan metin yanıtı üretti (Araç çağrısı yok)
                    if not self._safe_append_and_save(
                        expected_chat_id, cancel_event,
                        {"role": "assistant", "content": assistant_message}, save=True
                    ):
                        return _i18n_t("op_cancelled", lang=self.response_language)
                    return assistant_message

            except Exception as e:
                err_msg = f"ReAct Döngü Hatası: {str(e)}"
                self._safe_append_and_save(
                    expected_chat_id, cancel_event,
                    {"role": "assistant", "content": err_msg}, save=True
                )
                return err_msg

        # Döngü sonlandıysa son asistan yanıtını bul ve döndür
        with self._state_lock:
            if self._is_chat_aborted(cancel_event, expected_chat_id):
                return _i18n_t("op_cancelled", lang=self.response_language)
            for msg in reversed(self.conversation_history):
                if msg.get("role") == "assistant":
                    self.save_chat()
                    return msg.get("content", "")

        return "Yanıt oluşturulamadı (Döngü sonlandı)."

    # ------------------------------------------------------------------------
    # 4.9 Sohbet Yönetimi (Kaydetme, Yükleme, Sıfırlama)
    # ------------------------------------------------------------------------

    def reset_conversation(self):
        """Konuşma geçmişini sıfırlar ve yeni bir sohbet UUID'si oluşturur."""
        with self._state_lock:
            self.conversation_history = []
            self.chat_id = str(uuid.uuid4())
            self.chat_title = _i18n_t("new_chat_title", lang=self.response_language)
            self._interaction_count = 0
            self._last_api_prompt_tokens = 0
            self._mark_prompt_dirty()
            print(f"[Sohbet] Sıfırlandı. Yeni Chat ID: {self.chat_id}")

    def save_chat(self):
        """Mevcut sohbet oturumunu diskteki JSON dosyasına mutlak yolla kaydeder."""
        with self._state_lock:
            try:
                self.chats_dir.mkdir(parents=True, exist_ok=True)

                if self.conversation_history and self.chat_title in ("Yeni Sohbet", "New Chat"):
                    for msg in self.conversation_history:
                        if msg.get("role") == "user":
                            c = str(msg.get("content", "")).strip()
                            if not c.startswith(("[Sistem Bilgisi]", "[System Info]", "[BELLEK SÜPÜRÜCÜ", "[MEMORY SWEEPER")):
                                self.chat_title = c[:35] + ("..." if len(c) > 35 else "")
                                break

                chat_data = {
                    "chat_id": self.chat_id,
                    "title": self.chat_title,
                    "model": self.model_name,
                    "provider": self.provider,
                    "model_entry_id": self.active_model_entry_id or "",
                    "effort": self.effort_level,
                    "execution_mode": self.execution_mode,
                    "god_mode": self.execution_mode == "Turbo",
                    "workspace_dir": str(self.workspace_dir) if self.workspace_dir else "",
                    "history": self.conversation_history,
                    "updated_at": datetime.datetime.now().isoformat()
                }

                safe_id = re.sub(r'[^a-zA-Z0-9_-]', '', str(self.chat_id or '').strip())[:64] or "default"
                filepath = self.chats_dir / f"{safe_id}.json"
                atomic_write_json(filepath, chat_data)
            except Exception as e:
                print(f"[Sohbet] Kaydetme hatası: {e}")

    def load_chat(self, chat_id: str):
        """Diskte kayıtlı bir sohbeti yükler; kayıtlı workspace yoksa aktif workspace'i sıfırlar."""
        with self._state_lock:
            safe_id = re.sub(r'[^a-zA-Z0-9_-]', '', str(chat_id or '').strip())[:64]
            filepath = self.chats_dir / f"{safe_id}.json"
            if filepath.exists():
                try:
                    with open(filepath, "r", encoding="utf-8") as f:
                        chat_data = json.load(f)
                    self.chat_id = chat_data.get("chat_id", safe_id)
                    self.chat_title = chat_data.get("title", "Kayıtlı Sohbet")
                    self.effort_level = chat_data.get("effort", self.effort_level)
                    # Geriye dönük uyumlu yürütme modu yüklemesi (execution_mode -> legacy god_mode)
                    self.execution_mode = normalize_execution_mode(
                        chat_data.get("execution_mode"),
                        legacy_god_mode=chat_data.get("god_mode"),
                    )
                    self.conversation_history = chat_data.get("history", [])

                    # Kayıtlı model yapılandırmasını ModelRegistry üzerinden geri yükle
                    saved_entry_id = str(chat_data.get("model_entry_id", "") or "").strip()
                    saved_provider = chat_data.get("provider", self.provider)
                    saved_model = chat_data.get("model", self.model_name)
                    matched_entry = (
                        self.model_registry.get_model(saved_entry_id) if saved_entry_id else None
                    ) or self.model_registry.find_by_provider_and_model(
                        saved_provider, saved_model, OLLAMA_MODEL_MAPPING
                    )
                    if matched_entry:
                        self.set_model_config(matched_entry)
                    else:
                        self.set_model(saved_provider, saved_model)

                    # Kayıtlı workspace yoksa veya silinmişse aktif workspace'i sıfırla
                    saved_ws = str(chat_data.get("workspace_dir", "") or "").strip()
                    if saved_ws and Path(saved_ws).is_dir():
                        self.set_workspace(saved_ws)
                    else:
                        self.set_workspace(None)

                    self._last_api_prompt_tokens = 0
                    self._mark_prompt_dirty()
                    print(f"[Sohbet] Başarıyla yüklendi: '{self.chat_title}' ({self.chat_id})")
                except Exception as e:
                    print(f"[Sohbet] Yükleme hatası ({chat_id}): {e}")
            else:
                print(f"[Sohbet] Dosya bulunamadı: {filepath}")

    def get_chat_history(self) -> List[Dict[str, str]]:
        """Mevcut konuşma geçmişi kopyasını döndürür."""
        with self._state_lock:
            return list(self.conversation_history)

    def delete_chat(self, chat_id: str) -> bool:
        """Belirtilen sohbet dosyasını diskten kaldırır."""
        with self._state_lock:
            safe_id = re.sub(r'[^a-zA-Z0-9_-]', '', str(chat_id or '').strip())[:64]
            filepath = self.chats_dir / f"{safe_id}.json"
            if filepath.exists():
                try:
                    filepath.unlink()
                    if self.chat_id == chat_id or self.chat_id == safe_id:
                        self.reset_conversation()
                    return True
                except Exception as e:
                    print(f"[Sohbet] Silme hatası: {e}")
                    return False
            return False


# ============================================================================
# 5. DİAGNOSTİK, TEST VE ÇALIŞTIRMA BÖLÜMÜ
# ============================================================================

def run_preflight_diagnostics() -> Dict[str, Any]:
    """
    Sistem açılışı öncesi bağımlılıkları, araçları ve konfigürasyonları denetler.
    """
    report = {
        "tools_ready": False,
        "utils_ready": False,
        "tenacity_ver": "Bilinmiyor",
        "psutil_ready": psutil is not None,
        "ollama_installed": ollama is not None,
        "keys_file_exists": (CACHE_DIR / "keys.json").exists(),
        "omni_base_modelfile_ready": BASE_MODELFILE_PATH.exists(),
    }

    if TOOLS and len(TOOLS) >= 10:
        report["tools_ready"] = True
    else:
        print("[UYARI - TEST] TOOLS sözlüğü eksik veya araçlar yüklenemedi!")

    if validate_tool_call is not None:
        report["utils_ready"] = True
    else:
        print("[UYARI - TEST] utils.validate_tool_call fonksiyonu bulunamadı!")

    try:
        import importlib.metadata
        report["tenacity_ver"] = importlib.metadata.version("tenacity")
    except Exception:
        report["tenacity_ver"] = getattr(tenacity, "__version__", "Mevcut")

    return report


if __name__ == "__main__":
    print("=" * 72)
    print("🚀 OMNIAGENT_İDE v3.0 - TEST VE ETKİLEŞİM PANELİ 🚀")
    print("=" * 72)

    diag = run_preflight_diagnostics()
    print(f"[*] Araç Takımı (Tools)     : {'[OK] ' + str(len(TOOLS)) + ' Araç' if diag['tools_ready'] else '[HATA] Eksik'}")
    print(f"[*] Yardımcılar (Utils)      : {'[OK] Aktif' if diag['utils_ready'] else '[HATA] Eksik'}")
    print(f"[*] Tenacity Sürümü          : {diag['tenacity_ver']}")
    print(f"[*] Donanım İzleme (psutil)  : {'[OK] Aktif' if diag['psutil_ready'] else '[UYARI] Pasif'}")
    print(f"[*] Anahtar Dosyası          : {'[OK] Mevcut' if diag['keys_file_exists'] else '[UYARI] cache/keys.json eksik'}")
    print(f"[*] Birleşik Modelfile       : {'[OK] Hazır' if diag['omni_base_modelfile_ready'] else '[UYARI] Eksik'}")
    print("=" * 72)

    test_agent = OmniAgent(model_name="qwen3.5:4b", provider="ollama")
    test_agent.set_effort("Medium")
    test_agent.set_execution_mode("Turbo")

    print("\nKomut Listesi:")
    print("  effort <Low|Medium|High|Max>         : Düşünme seviyesini değiştir")
    print("  mode <Turbo|Full Ask|Read-Only>      : Yürütme modunu değiştir")
    print("  model <provider> <name>              : Modeli değiştir (örn: ollama qwen3.5:4b)")
    print("  reset                                : Sohbeti sıfırla")
    print("  status                               : Ajan durum raporu")
    print("  quit / exit                          : Çıkış yap\n")

    while True:
        try:
            raw_input = input("\n[Kullanıcı] > ").strip()
            if not raw_input:
                continue

            low_in = raw_input.lower()
            if low_in in ["quit", "exit", "çık"]:
                print("OmniAgent_IDE kapatılıyor...")
                break

            if low_in.startswith("effort "):
                parts = raw_input.split()
                if len(parts) > 1:
                    test_agent.set_effort(parts[1])
                continue

            if low_in.startswith("mode "):
                test_agent.set_execution_mode(raw_input[5:].strip())
                continue

            if low_in.startswith("model "):
                parts = raw_input.split()
                if len(parts) >= 3:
                    test_agent.set_model(parts[1], parts[2])
                continue

            if low_in == "reset":
                test_agent.reset_conversation()
                continue

            if low_in == "status":
                print(f"--- AJAN DURUMU ---")
                print(f"Model         : {test_agent.model_name}")
                print(f"Sağlayıcı     : {test_agent.provider}")
                print(f"Effort        : {test_agent.effort_level}")
                print(f"Active num_ctx: {test_agent.active_num_ctx}")
                print(f"Execution Mode: {test_agent.execution_mode}")
                print(f"Sohbet ID     : {test_agent.chat_id}")
                print(f"Geçmiş Boyutu : {len(test_agent.conversation_history)} mesaj")
                continue

            start_t = time.time()
            reply = test_agent.chat(raw_input)
            duration = time.time() - start_t
            print(f"\n[OmniAgent_IDE ({test_agent.model_name}) - {duration:.2f} sn]:\n{reply}")

        except KeyboardInterrupt:
            print("\nOturum sonlandırıldı.")
            break
        except Exception as general_err:
            print(f"\n[Beklenmeyen Hata]: {general_err}")