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
import platform
import getpass
import time
import datetime
import subprocess
import math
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

from core.paths import (
    CACHE_DIR,
    CHATS_DIR,
    LOGS_DIR,
    MODELFILES_DIR,
    PROJECT_ROOT,
    ensure_runtime_dirs,
)

# Dizinlerin varlığını garantiye al
ensure_runtime_dirs()

# ============================================================================
# 2. DIŞ BAĞIMLILIKLAR VE SÜRÜM KONTROLLERİ
# ============================================================================
# Tenacity Kütüphanesi ve Sürüm Doğrulaması (Hata Maddesi k)
try:
    import tenacity
    from tenacity import (
        retry,
        stop_after_attempt,
        wait_exponential,
        retry_if_exception_type,
        RetryError
    )
    try:
        import importlib.metadata
        _tenacity_ver = importlib.metadata.version("tenacity")
    except Exception:
        _tenacity_ver = getattr(tenacity, "__version__", "Bilinmiyor")
    # Tenacity sürüm doğrulaması başarılı
except ImportError:
    print("[HATA KODU: ERR_PY_ENV] 'tenacity' kütüphanesi bulunamadı!")
    print("Öneri: Lütfen 'pip install tenacity>=8.0.0' komutunu çalıştırın.")
    # Fallback dummy retry decorator
    def retry(*args, **kwargs):
        def decorator(f):
            return f
        return decorator
    stop_after_attempt = lambda x: None
    wait_exponential = lambda **kwargs: None
    retry_if_exception_type = lambda x: None
    class RetryError(Exception):
        pass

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

from core.mcp_manager import MCPManager, parse_qualified_tool_name
from core.model_registry import ModelRegistry, DEFAULT_PROVIDER_BASE_URLS, DEFAULT_PROVIDER_KEY_NAMES
from core.modelfile_builder import BASE_MODELFILE_PATH
from core.providers import COMMON_RESEARCH_DIRECTIVE, UnifiedLLMClient


# ============================================================================
# 3. GLOBAL KONFİGÜRASYON, MODEL EŞLEMELERİ VE EFOR (EFFORT) SABİTLERİ
# ============================================================================

# Entegrasyon Hata Kodları Sözlüğü
SYSTEM_ERROR_MESSAGES = {
    "ERR_PY_ENV": "Python ortamı veya sanal ortam (venv) hatası. Gerekli kütüphaneler kurulamadı.",
    "ERR_OLLAMA_SERVICE": "Ollama servisi çalışmıyor veya erişilemiyor. Lütfen 'ollama serve' çalıştırın.",
    "ERR_MODEL_PULL": "Yapay zeka modeli indirilemedi. İnternet ve disk alanını (min 10GB) denetleyin.",
    "ERR_API_KEYS": "API anahtarları eksik veya biçimi bozuk. 'cache/keys.json' dosyasını kontrol edin."
}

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
    "browser_search",
    "browser_fetch",
    "browser_analyze",
    "ocr_image",
    "list_processes",
})

# Full Ask modunda GUI kullanıcı onayı (QWaitCondition) gerektiren araçlar
APPROVAL_REQUIRED_TOOLS = frozenset({
    "write_file",
    "patch_file",
    "execute_terminal",
    "read_memory",
})

# Read-Only modda kesinlikle engellenen mutasyon/terminal/bellek araçları
RESTRICTED_IN_READ_ONLY = frozenset({
    "write_file",
    "patch_file",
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
    OmniAgent_İDE Ana Ajan Motoru.
    Birleşik sağlayıcı katmanı (UnifiedLLMClient) ve 3 yürütme modu (Turbo / Full Ask / Read-Only)
    ile tam kontrollü, düşük-sansürlü ve donanım optimize ReAct döngüsü yürütür.
    """

    def __init__(
        self,
        model_name: str = "qwen3.5:4b",
        provider: str = "ollama",
        mcp_manager: Optional[MCPManager] = None,
    ):
        """Ajan motorunu başlangıç parametreleri ile hazırlar."""
        self._state_lock = threading.RLock()
        self.model_registry = ModelRegistry()
        self.mcp_manager = mcp_manager or MCPManager()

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
        self.chat_title = "Yeni Sohbet"
        self.status_callback: Optional[Callable[[str], None]] = None
        self._chats_dir = CHATS_DIR
        self.workspace_dir: Optional[Path] = None
        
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

        print(f"[OmniAgent_İDE] Çekirdek başlatıldı. Model: {self.model_name} | Sağlayıcı: {self.provider.upper()} | Mod: {self.execution_mode}")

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

    def set_workspace(self, path: Optional[Union[str, Path]]) -> Path:
        """
        Host PC üzerinde ajanın çalışacağı hedef proje dizinini (Workspace) bağlar.
        Tüm dosya araçları ve execute_terminal bu dizini temel alır; cache/ ve logs/
        sabit olarak OmniAgent_İDE PROJECT_ROOT dizininde kalır.
        """
        if path is None or str(path).strip() == "":
            self.workspace_dir = None
            return set_workspace_dir(None)
        resolved = set_workspace_dir(path)
        self.workspace_dir = resolved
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
            print(f"[Model] Seçildi: {raw_model} -> Aktif: {self.model_name} ({self.provider.upper()}) | Context: {self.active_num_ctx}")

    def _update_context_size(self):
        """
        Model mimarisine ve parametre boyutuna göre maksimum context tavanını belirler
        ve aktif efor ayarıyla uyumlu effective num_ctx değerini senkronize eder.
        """
        model_lower = self.model_name.lower()
        if "phi" in model_lower:
            self.model_max_ctx = 32768
        elif "qwen" in model_lower:
            self.model_max_ctx = 16384
        elif "granite" in model_lower:
            self.model_max_ctx = 32768
        elif "llama" in model_lower:
            self.model_max_ctx = 8192
        elif "deepseek" in model_lower:
            self.model_max_ctx = 32768
        elif "gemini" in model_lower:
            self.model_max_ctx = 32768
        else:
            self.model_max_ctx = 8192

        effort_ctx = EFFORT_CONFIG.get(self.effort_level.lower(), {}).get("num_ctx", self.model_max_ctx)
        self.num_ctx = min(self.model_max_ctx, effort_ctx)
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
        """
        Tüm sağlayıcılar için ortak düşük-sansürlü araştırma direktifi,
        aktif yürütme modu (Turbo / Full Ask / Read-Only) ve Efor yönergelerini inşa eder.
        """
        os_name = platform.system()
        user_name = getpass.getuser()
        active_workspace = str(self.workspace_dir or get_workspace_dir())
        mode = self.execution_mode

        if mode == "Read-Only":
            mode_desc = "Read-Only — YALNIZCA salt-okunur analiz. Dosya yazma, yamalama, terminal yürütme ve bellek okuma KESİNLİKLE DEVRE DIŞIDIR."
        elif mode == "Full Ask":
            mode_desc = "Full Ask — Dosya yazma/yamalama, terminal komutu ve bellek okuma işlemleri kullanıcı onayından geçer."
        else:
            mode_desc = "Turbo — Tam otonom yürütme (tüm dosya, terminal ve tersine mühendislik araçları doğrudan çalışır)."

        base_prompt = f"""{COMMON_RESEARCH_DIRECTIVE}

AKTİF MODEL VE ORTAM:
- Model: {self.model_name} (Sağlayıcı: {self.provider.upper()})
- İşletim Sistemi: {os_name} ({platform.platform()})
- Mevcut Kullanıcı: {user_name}
- Aktif Hedef Proje / Workspace (Host PC): {active_workspace}
- OmniAgent_İDE Kökü: {PROJECT_ROOT}
- YÜRÜTME MODU: {mode_desc}
- AKTİF EFOR SEVİYESİ: {self.effort_level}
- NOT: Tüm göreceli dosya işlemleri ve terminal komutları doğrudan Aktif Hedef Proje / Workspace dizininde yürütülür.
"""

        # Yalnızca ModelRegistry üzerinden modele özel tanımlanan custom_system_prompt varsa eklenir
        if self.custom_system_prompt:
            base_prompt += f"\n[MODELE ÖZEL SİSTEM DİREKTİFİ]:\n{self.custom_system_prompt}\n"

        # Model bazlı kalıcı hafıza (tüm sohbetler boyunca otomatik hatırlanır)
        if self.model_memory:
            base_prompt += f"\n[PERSISTENT MODEL MEMORY]:\n{self.model_memory}\n"

        # Kalıcı Hafızayı (Memory) Yükle (path traversal korumalı chat_id)
        safe_chat_id = re.sub(r'[^a-zA-Z0-9_-]', '', str(self.chat_id or '').strip())[:64] or "default"
        memory_filename = f"memory_{safe_chat_id}.json"
        memory_path = CACHE_DIR / memory_filename
        global_memory_path = CACHE_DIR / "memory.json"
        
        loaded_facts: List[str] = []
        for mp in [global_memory_path, memory_path]:
            if mp.exists():
                try:
                    with open(mp, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, list):
                            for item in data:
                                if isinstance(item, dict):
                                    fact_text = str(item.get("fact", "")).strip()
                                    if fact_text:
                                        cat = str(item.get("category", "")).strip()
                                        loaded_facts.append(f"[{cat}] {fact_text}" if cat else fact_text)
                                elif isinstance(item, str):
                                    fact_text = item.strip()
                                    if fact_text:
                                        loaded_facts.append(fact_text)
                                elif item is not None:
                                    loaded_facts.append(str(item))
                except Exception:
                    pass

        base_prompt += "\n[ÖĞRENİLMİŞ BİLGİLER VE HAFIZA]:\n"
        if loaded_facts:
            unique_facts = list(dict.fromkeys(loaded_facts))[-15:]
            base_prompt += "\n".join([f"- {fact}" for fact in unique_facts]) + "\n"
        else:
            base_prompt += "Henüz kayıtlı hafıza bilgisi bulunmuyor.\n"

        # Efor Seviyesine Özel Düşünme (Thinking) Yönergeleri
        effort_key = self.effort_level.lower()
        if effort_key == "low":
            base_prompt += """
[DÜŞÜNME YÖNERGESİ - LOW (HIZ ODAKLI)]:
- KURAL: <thinking> etiketi ASLA KULLANMA. Düşünme sürecini tamamen atla.
- KURAL: Doğrudan ve anında tek bir net cümleyle veya gerekli araç çağrısıyla yanıt ver.
- KURAL: Uzun listeler, açıklamalar veya kod blokları üretme. Hız önceliklidir.
"""
        elif effort_key == "medium":
            base_prompt += """
[DÜŞÜNME YÖNERGESİ - MEDIUM (DENGELİ)]:
- KURAL: En fazla 2-3 cümlelik kısa bir <thinking>...</thinking> bloğu kullan.
- KURAL: Düşünceyi tamamladıktan sonra doğrudan sonuca odaklanmış özlü bir yanıt ver.
"""
        elif effort_key == "high":
            base_prompt += """
[DÜŞÜNME YÖNERGESİ - HIGH (AYRINTILI)]:
- KURAL: Kapsamlı bir <thinking>...</thinking> bloğu kullanarak adımları, bağımlılıkları ve olası hataları planla.
- KURAL: Yanıt detaylı, açıklayıcı ve teknik açıdan sağlam olmalıdır.
"""
        elif effort_key == "max":
            base_prompt += """
[DÜŞÜNME YÖNERGESİ - MAX (BAŞ MÜHENDİS)]:
- KURAL: Çok kapsamlı, derin bir <thinking>...</thinking> süreci işlet. Tüm edge-case'leri ve alternatifleri hesapla.
- KURAL: Nihai çıktı tam teşekküllü bir mühendislik raporu formatında, eksiksiz ve derinlemesine olmalıdır. Kısa yanıt vermek YASAKTIR.
"""

        # Araç Çağrı Formatı — Read-Only modda mutasyon/terminal/bellek araçları şemadan tamamen çıkarılır
        read_only_schema = """- read_file(file_path, encoding="utf-8") : Dosya içeriğini okur.
- list_dir(directory=".", recursive=False) : Dizin içeriğini listeler.
- browser_search(query, max_results=5) : DuckDuckGo üzerinden webde arama yapar.
- browser_fetch(url) : Verilen URL'deki sayfanın metin içeriğini çeker.
- browser_analyze(url, query) : Sayfa içeriğini belirli sorguya göre analiz için döndürür.
- ocr_image(image_path) : Görsellerden metin ayıklar (RapidOCR).
- list_processes(name_filter="") : Çalışan sistem süreçlerini ve PID'lerini listeler."""

        mutating_schema = """- write_file(file_path, content, encoding="utf-8") : Dosyayı oluşturur veya üzerine yazar.
- patch_file(file_path, old_text, new_text) : Dosyada eski metni yenisiyle değiştirir.
- execute_terminal(command, timeout=30, shell=True) : Aktif Workspace içinde terminal komutu çalıştırır.
- read_memory(pid, address_hex, size=64) : Belirtilen PID ve Hex adresten bellek okur.
- memorize(chat_id, fact, category="genel") : Önemli bir bilgiyi kalıcı hafızaya kaydeder.
- archive(content, category, tags=[]) : Yapılan analizleri global arşive kaydeder."""

        tools_block = (
            read_only_schema
            if mode == "Read-Only"
            else f"{read_only_schema}\n{mutating_schema}"
        )

        # Dinamik MCP Araç Havuzu (Read-Only modda yalnızca read_only MCP araçları;
        # num_ctx ile orantılı karakter/araç bütçesi uygulanır)
        active_ctx = max(2048, int(getattr(self, "active_num_ctx", self.num_ctx) or 8192))
        mcp_char_budget = max(1200, min(int(active_ctx * 3.5 * 0.25), 14000))
        mcp_tool_limit = max(12, min(active_ctx // 256, 80))
        mcp_tools_block = self.mcp_manager.format_tools_for_prompt(
            include_mutating=(mode != "Read-Only"),
            max_prompt_chars=mcp_char_budget,
            max_tools=mcp_tool_limit,
        )
        if mcp_tools_block:
            tools_block = f"{tools_block}\n\n[DİNAMİK MCP ARAÇLARI]:\n{mcp_tools_block}"

        read_only_notice = (
            "\nNOT (Read-Only): Yazma, yamalama, terminal yürütme ve bellek okuma araçları şu an KAPALIDIR; yalnızca salt-okunur analiz yap.\n"
            if mode == "Read-Only"
            else ""
        )

        lang_line = (
            "Response Language: English (unless the user writes in another language)."
            if self.response_language == "EN"
            else "Yanıt Dili: Türkçe (Kullanıcı başka bir dilde sormadığı sürece)."
        )

        base_prompt += f"""
ARAÇ ÇAĞRI FORMATI (SADECE GEÇERLİ JSON ÜRET):
Bir işlem yapman gerektiğinde yanıtında SADECE aşağıdaki JSON nesnesini üret:
{{
  "tool": "araç_adı",
  "parameters": {{
    "param1": "değer1"
  }}
}}

KULLANILABİLİR ARAÇLAR:
{tools_block}
{read_only_notice}
{lang_line}
"""
        return base_prompt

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

    def _get_all_api_keys(self) -> Dict[str, str]:
        """Tüm API anahtarlarını sözlük olarak döndürür; dosya yoksa boş sözlük döner."""
        keys_path = CACHE_DIR / "keys.json"
        if not keys_path.exists():
            print(f"[UYARI] [HATA KODU: ERR_API_KEYS] {keys_path} bulunamadı. Boş sözlük döndürülüyor.")
            return {}
        try:
            with open(keys_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}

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
        options = {
            "temperature": effective_temp,
            "top_p": 0.9,
            "num_ctx": self.num_ctx,
            "num_predict": self.num_predict,
            "num_gpu": int(tuned.get("num_gpu", -1)),
            "use_mmap": True,
            "num_thread": int(tuned.get("num_thread", 4)),
        }

        if psutil is not None:
            try:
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

                # Fiziksel çekirdek sayısına göre thread yapılandır
                physical_cores = psutil.cpu_count(logical=False) or 2
                options["num_thread"] = min(max(physical_cores, 1), 4)

            except Exception as e:
                print(f"[Donanım] Psutil inceleme hatası: {e}")

        return options

    # ------------------------------------------------------------------------
    # 4.5 Bağlam Yönetimi ve Bellek Süpürücü (Memory Sweeper)
    # ------------------------------------------------------------------------

    def get_context_stats(self) -> Dict[str, Any]:
        """Canlı arayüz context doluluk çubuğu için anlık tahmini token ve doluluk oranını döndürür."""
        with self._state_lock:
            max_ctx = max(1024, int(getattr(self, "active_num_ctx", self.num_ctx) or 8192))
            sys_chars = len(self._build_system_prompt())
            hist_chars = sum(len(str(m.get("content", ""))) for m in self.conversation_history)
            used_tokens = max(1, int((sys_chars + hist_chars) / 3.5))
            fill_pct = min(100, int(round((used_tokens / max_ctx) * 100)))
            return {
                "used_tokens": used_tokens,
                "max_ctx": max_ctx,
                "fill_pct": fill_pct,
                "message_count": len(self.conversation_history),
            }

    def _manage_context(self):
        """
        Prompt 1 Maddesi i ve Prompt 3 Maddesi d:
        Konuşma geçmişi 30 mesajı aşarsa veya toplam karakter sayısı (num_ctx * 3.5) sınırını geçerse:
        - Son 5 mesajı olduğu gibi korur.
        - Önceki mesajları özetler (Kullanıcı mesajlarının ilk 200 karakteri alınır, araç çıktıları atılır).
        - Bellek süpürücü her 10 etkileşimde veya eşik aşıldığında temizlik yapar.
        """
        active_ctx = getattr(self, "active_num_ctx", self.num_ctx)
        max_chars = int(active_ctx * 3.5)

        sys_prompt_chars = len(self._build_system_prompt())
        history_chars = sum(len(str(m.get("content", ""))) for m in self.conversation_history)
        total_chars = sys_prompt_chars + history_chars
        history_len = len(self.conversation_history)

        should_sweep = (
            history_len > 30 or
            total_chars > max_chars or
            (self._interaction_count > 0 and self._interaction_count % 10 == 0 and history_len > 15)
        )

        if should_sweep and history_len > 5:
            # Hata Maddesi i: Son 5 mesajı koru, gerisini özetle
            recent_messages = self.conversation_history[-5:]
            older_messages = self.conversation_history[:-5]

            summary_items = []
            for msg in older_messages:
                role = msg.get("role", "")
                content = str(msg.get("content", ""))

                # Araç çıktısı olmayan kullanıcı mesajlarının ilk 200 karakterini koru
                if role == "user" and not content.startswith("Araç sonucu:"):
                    clean_content = content[:200].strip()
                    if len(content) > 200:
                        clean_content += "..."
                    summary_items.append(f"Kullanıcı Talebi: {clean_content}")
                elif role == "assistant" and not content.startswith("HATA:"):
                    # Asistanın ana yanıtından kısa bir kesit al (varsa tool calls hariç)
                    if "```json" not in content and "{" not in content:
                        clean_asst = content[:150].strip()
                        if len(content) > 150:
                            clean_asst += "..."
                        summary_items.append(f"Asistan Özeti: {clean_asst}")

            summary_text = "[BELLEK SÜPÜRÜCÜ - ÖNCEKİ BAĞLAM ÖZETİ]\n"
            if summary_items:
                summary_text += "\n".join(summary_items[-8:])
            else:
                summary_text += "Önceki araç ve komut adımları başarıyla tamamlandı ve temizlendi."

            # Yeni geçmiş: Özet mesajı + korunan son 5 mesaj
            self.conversation_history = [{"role": "user", "content": summary_text}] + recent_messages
            print(f"[Memory Sweeper] Bağlam temizlendi. Önceki: {history_len} mesaj -> Yeni: {len(self.conversation_history)} mesaj.")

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

        # 1. Dinamik MCP Araç Yönlendiricisi (mcp__<server>__<tool>)
        if parse_qualified_tool_name(tool_name) is not None:
            desc = self.mcp_manager.get_tool_descriptor(tool_name)
            if desc is None:
                return {"success": False, "error": f"Bilinmeyen veya devre dışı MCP aracı: '{tool_name}'"}

            is_mutating = desc.get("access_mode", "mutating") != "read_only"

            if mode == "Read-Only" and is_mutating:
                return {
                    "success": False,
                    "error": f"Read-Only modu aktif: '{tool_name}' MCP aracı mutasyon sınıfında olduğu için kesinlikle engellendi.",
                    "blocked_by_mode": "Read-Only",
                }

            if mode == "Full Ask" and is_mutating:
                if self.approval_callback is None:
                    return {
                        "success": False,
                        "error": f"Full Ask modu aktif ancak onay kanalı bağlı değil; '{tool_name}' MCP aracı güvenlik gereği engellendi.",
                        "blocked_by_mode": "Full Ask",
                    }
                try:
                    approved = bool(self.approval_callback(tool_name, dict(parameters or {})))
                except Exception as cb_err:
                    return {
                        "success": False,
                        "error": f"Full Ask onay penceresi hatası ({tool_name}): {cb_err}",
                        "blocked_by_mode": "Full Ask",
                    }
                if not approved:
                    return {
                        "success": False,
                        "error": f"Full Ask onayı reddedildi: Kullanıcı '{tool_name}' MCP aracının çalıştırılmasına izin vermedi.",
                        "rejected_by_user": True,
                    }

            active_cwd = str(self.workspace_dir or get_workspace_dir())
            return self.mcp_manager.call_qualified_tool(
                tool_name,
                arguments=dict(parameters or {}),
                cwd=active_cwd,
                cancel_event=cancel_event,
            )

        # 2. Yerleşik 13 Araç
        if not TOOLS or tool_name not in TOOLS:
            return {"success": False, "error": f"Bilinmeyen araç: '{tool_name}'"}

        # Katman 2 (Yürütücü Kapısı): Read-Only kesin koruma
        if mode == "Read-Only" and (tool_name in RESTRICTED_IN_READ_ONLY or tool_name not in READ_ONLY_TOOLS):
            return {
                "success": False,
                "error": f"Read-Only modu aktif: '{tool_name}' aracı salt-okunur modda kesinlikle engellendi.",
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
            try:
                approved = bool(self.approval_callback(tool_name, dict(parameters)))
            except Exception as cb_err:
                return {
                    "success": False,
                    "error": f"Full Ask onay penceresi hatası ({tool_name}): {cb_err}",
                    "blocked_by_mode": "Full Ask",
                }
            if not approved:
                return {
                    "success": False,
                    "error": f"Full Ask onayı reddedildi: Kullanıcı '{tool_name}' aracının çalıştırılmasına izin vermedi.",
                    "rejected_by_user": True,
                }

        try:
            call_params = dict(parameters)
            if tool_name == "memorize":
                if "chat_id" not in call_params or not call_params["chat_id"]:
                    call_params["chat_id"] = self.chat_id
            elif mode == "Turbo" and tool_name in APPROVAL_REQUIRED_TOOLS:
                # Turbo modunda yetkili köprü (sudo -n / Windows Admin) otomatik etkinleşir
                call_params.setdefault("privileged", True)

            tool_func = TOOLS[tool_name]
            result = tool_func(**call_params)
            return result
        except TypeError as te:
            if tool_name == "memorize":
                fact_val = parameters.get("fact") or parameters.get("chat_id") or str(parameters)
                return TOOLS["memorize"](chat_id=self.chat_id, fact=str(fact_val))
            return {"success": False, "error": f"Araç parametre hatası ({tool_name}): {str(te)}"}
        except Exception as e:
            return {"success": False, "error": f"Araç yürütme istisnası ({tool_name}): {str(e)}"}

    def _extract_tool_call(self, response: str) -> Optional[Dict[str, Any]]:
        """Model yanıtından JSON araç çağrısını doğrular ve çıkarır."""
        if validate_tool_call is not None:
            return validate_tool_call(response)
        return None

    # ------------------------------------------------------------------------
    # 4.7 Tek Birleşik Sağlayıcı Katmanı İletişimi (UnifiedLLMClient)
    # ------------------------------------------------------------------------

    def _call_llm(
        self,
        messages: List[Dict[str, str]],
        hw_options: Dict[str, Any],
        provider_override: Optional[str] = None,
        model_override: Optional[str] = None
    ) -> str:
        """Tüm yerel ve bulut LLM çağrılarını UnifiedLLMClient üzerinden yürütür."""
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
        )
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
        (Hata Maddesi j: current_max_iterations artışı self.max_iterations + 2 ile sınırlandırılır)
        """
        with self._state_lock:
            expected_chat_id = self.chat_id
            if cancel_event and cancel_event.is_set():
                return "İşlem kullanıcı tarafından iptal edildi."
            self._interaction_count += 1
            self.conversation_history.append({"role": "user", "content": user_message})
            self.save_chat()

            # Efor ve Donanım Ayarlarını Çek (modelin maksimum context tavanını aşma)
            cfg = EFFORT_CONFIG.get(self.effort_level.lower(), EFFORT_CONFIG["medium"])
            self.num_predict = cfg["max_tokens"]
            self.num_ctx = min(getattr(self, "model_max_ctx", cfg["num_ctx"]), cfg["num_ctx"])
            self.max_iterations = cfg["max_iterations"]

            hw_options = self._get_hardware_options()
            hw_options["num_predict"] = self.num_predict
            hw_options["num_ctx"] = self.active_num_ctx

            # Bağlam Temizliği (Memory Sweeper)
            self._manage_context()

            max_allowed_iterations = min(self.max_iterations + 2, 8)
            current_max_iterations = self.max_iterations

        iteration = 0

        while iteration < current_max_iterations:
            if self._is_chat_aborted(cancel_event, expected_chat_id):
                return "İşlem kullanıcı tarafından iptal edildi."

            iteration += 1

            if self.status_callback:
                from core.i18n import t as _t
                self.status_callback(_t("status_thinking_iter", iter=iteration, max_iter=current_max_iterations))

            try:
                # Sistem Promptu ve Konuşma Geçmişini Birleştir (anlık kopya ile thread-safe)
                with self._state_lock:
                    if self._is_chat_aborted(cancel_event, expected_chat_id):
                        return "İşlem kullanıcı tarafından iptal edildi."
                    messages = [{"role": "system", "content": self._build_system_prompt()}] + list(self.conversation_history)

                # LLM Çıktısını Al
                assistant_message = self._call_llm(messages, hw_options)

                if self._is_chat_aborted(cancel_event, expected_chat_id):
                    return "İşlem kullanıcı tarafından iptal edildi."

                # API Hatası Varsa Döngüyü Durdur ve Bildir
                if assistant_message.startswith("HATA:") or assistant_message.startswith("[HATA KODU:"):
                    self._safe_append_and_save(
                        expected_chat_id, cancel_event,
                        {"role": "assistant", "content": assistant_message}, save=True
                    )
                    return assistant_message

                # Araç Çağrısı Kontrolü
                tool_call = self._extract_tool_call(assistant_message)

                if tool_call:
                    tool_name = tool_call.get("tool", "")
                    parameters = tool_call.get("parameters", {})

                    if self.status_callback:
                        from core.i18n import t as _t
                        self.status_callback(_t("status_running_tool", tool=tool_name))

                    print(f"[ReAct] Araç Çağrısı: {tool_name} | Parametreler: {parameters}")
                    tool_result = self._execute_tool(tool_name, parameters, cancel_event=cancel_event)

                    if self._is_chat_aborted(cancel_event, expected_chat_id):
                        return "İşlem kullanıcı tarafından iptal edildi."

                    # Asistanın araç çağrısını geçmişe ekle
                    if not self._safe_append_and_save(
                        expected_chat_id, cancel_event,
                        {"role": "assistant", "content": assistant_message}, save=False
                    ):
                        return "İşlem kullanıcı tarafından iptal edildi."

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
                            return "İşlem kullanıcı tarafından iptal edildi."
                        if self.status_callback:
                            from core.i18n import t as _t
                            self.status_callback(_t("status_finalizing"))
                        with self._state_lock:
                            if self._is_chat_aborted(cancel_event, expected_chat_id):
                                return "İşlem kullanıcı tarafından iptal edildi."
                            final_messages = [{"role": "system", "content": self._build_system_prompt()}] + list(self.conversation_history)
                        final_response = self._call_llm(final_messages, hw_options)
                        if not self._safe_append_and_save(
                            expected_chat_id, cancel_event,
                            {"role": "assistant", "content": final_response}, save=True
                        ):
                            return "İşlem kullanıcı tarafından iptal edildi."
                        return final_response
                    else:
                        tool_msg = f"Araç sonucu:\n{json.dumps(tool_result, ensure_ascii=False, indent=2)}"
                        if is_error:
                            tool_msg += "\n\n[Auto-Debug Bildirimi] İşlem başarısız oldu. Kullanıcıya hata bildirmeden hatayı analiz et ve doğru komutla tekrar dene."
                        if not self._safe_append_and_save(
                            expected_chat_id, cancel_event,
                            {"role": "user", "content": tool_msg}, save=False
                        ):
                            return "İşlem kullanıcı tarafından iptal edildi."

                    continue

                else:
                    # Model doğrudan metin yanıtı üretti (Araç çağrısı yok)
                    if not self._safe_append_and_save(
                        expected_chat_id, cancel_event,
                        {"role": "assistant", "content": assistant_message}, save=True
                    ):
                        return "İşlem kullanıcı tarafından iptal edildi."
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
                return "İşlem kullanıcı tarafından iptal edildi."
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
            self.chat_title = "Yeni Sohbet"
            self._interaction_count = 0
            print(f"[Sohbet] Sıfırlandı. Yeni Chat ID: {self.chat_id}")

    def save_chat(self):
        """Mevcut sohbet oturumunu diskteki JSON dosyasına mutlak yolla kaydeder."""
        with self._state_lock:
            try:
                self.chats_dir.mkdir(parents=True, exist_ok=True)

                if self.conversation_history and self.chat_title == "Yeni Sohbet":
                    for msg in self.conversation_history:
                        if msg.get("role") == "user":
                            c = str(msg.get("content", "")).strip()
                            if not c.startswith("[Sistem Bilgisi]") and not c.startswith("[BELLEK SÜPÜRÜCÜ"):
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
                with open(filepath, "w", encoding="utf-8") as f:
                    json.dump(chat_data, f, ensure_ascii=False, indent=2)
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

                    self._update_context_size()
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
                print("OmniAgent_İDE kapatılıyor...")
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
            print(f"\n[OmniAgent_İDE ({test_agent.model_name}) - {duration:.2f} sn]:\n{reply}")

        except KeyboardInterrupt:
            print("\nOturum sonlandırıldı.")
            break
        except Exception as general_err:
            print(f"\n[Beklenmeyen Hata]: {general_err}")