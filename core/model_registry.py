"""
OmniAgent_İDE - Merkezi Model ve API Anahtar Kayıt Defteri (ModelRegistry)
Sürüm: 1.1
Tanım:
- cache/models.json üzerinde sınırsız sayıda yerel ve bulut model yapılandırmasını yönetir.
- cache/keys.json üzerinde API anahtarlarını güvenli izinlerle (POSIX 0600) okur ve yazar.
- Her zaman PROJECT_ROOT/cache dizininde kalır (Host PC workspace'e sızmaz).
"""

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.paths import CACHE_DIR, PROJECT_ROOT

MODELS_FILE = CACHE_DIR / "models.json"
KEYS_FILE = CACHE_DIR / "keys.json"

SUPPORTED_PROVIDERS = (
    "ollama",
    "openai_compatible",
    "gemini",
    "openai",
    "anthropic",
    "xai",
    "mistral",
    "openrouter",
    "groq",
    "deepseek",
)

PROVIDER_LABELS = {
    "ollama": "Ollama (Yerel)",
    "openai_compatible": "OpenAI-Uyumlu (Özel)",
    "gemini": "Google Gemini",
    "openai": "OpenAI",
    "anthropic": "Anthropic (Claude)",
    "xai": "xAI (Grok)",
    "mistral": "Mistral AI",
    "openrouter": "OpenRouter",
    "groq": "Groq",
    "deepseek": "DeepSeek",
}

DEFAULT_PROVIDER_BASE_URLS = {
    "ollama": "http://127.0.0.1:11434",
    "openai_compatible": "http://127.0.0.1:1234/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "xai": "https://api.x.ai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
    "deepseek": "https://api.deepseek.com",
}

DEFAULT_PROVIDER_KEY_NAMES = {
    "ollama": "",
    "openai_compatible": "CUSTOM_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "xai": "XAI_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "groq": "GROQ_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}

STANDARD_API_KEY_NAMES = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "XAI_API_KEY",
    "MISTRAL_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
    "CUSTOM_API_KEY",
)

DEFAULT_MODELS: List[Dict[str, Any]] = [
    {
        "id": "builtin-ollama-qwen35-4b",
        "display_name": "Ollama - qwen3.5:4b",
        "provider": "ollama",
        "model_id": "qwen3.5:4b",
        "base_url": "",
        "api_key_name": "",
        "max_ctx": 16384,
        "temperature": 0.15,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-ollama-qwen35-abliterated-2b",
        "display_name": "Ollama - huihui_ai/qwen3.5-abliterated:2B",
        "provider": "ollama",
        "model_id": "huihui_ai/qwen3.5-abliterated:2B",
        "base_url": "",
        "api_key_name": "",
        "max_ctx": 16384,
        "temperature": 0.2,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-ollama-llama32-uncensored",
        "display_name": "Ollama - Beelzebub4883/llama-3.2-3b-uncensored",
        "provider": "ollama",
        "model_id": "Beelzebub4883/llama-3.2-3b-uncensored",
        "base_url": "",
        "api_key_name": "",
        "max_ctx": 8192,
        "temperature": 0.4,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-ollama-phi4-mini",
        "display_name": "Ollama - phi4-mini",
        "provider": "ollama",
        "model_id": "phi4-mini",
        "base_url": "",
        "api_key_name": "",
        "max_ctx": 32768,
        "temperature": 0.2,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-ollama-granite-2b",
        "display_name": "Ollama - granite3.1-dense:2b",
        "provider": "ollama",
        "model_id": "granite3.1-dense:2b",
        "base_url": "",
        "api_key_name": "",
        "max_ctx": 32768,
        "temperature": 0.1,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-gemini-25-flash",
        "display_name": "Google - gemini-2.5-flash",
        "provider": "gemini",
        "model_id": "gemini-2.5-flash",
        "base_url": "",
        "api_key_name": "GEMINI_API_KEY",
        "max_ctx": 32768,
        "temperature": 0.3,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-groq-gpt-oss-120b",
        "display_name": "Groq - openai/gpt-oss-120b",
        "provider": "groq",
        "model_id": "openai/gpt-oss-120b",
        "base_url": "",
        "api_key_name": "GROQ_API_KEY",
        "max_ctx": 32768,
        "temperature": 0.3,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-deepseek-chat",
        "display_name": "DeepSeek - deepseek-chat",
        "provider": "deepseek",
        "model_id": "deepseek-chat",
        "base_url": "",
        "api_key_name": "DEEPSEEK_API_KEY",
        "max_ctx": 32768,
        "temperature": 0.3,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-deepseek-reasoner",
        "display_name": "DeepSeek - deepseek-reasoner",
        "provider": "deepseek",
        "model_id": "deepseek-reasoner",
        "base_url": "",
        "api_key_name": "DEEPSEEK_API_KEY",
        "max_ctx": 32768,
        "temperature": 0.6,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-openrouter-deepseek-r1",
        "display_name": "OpenRouter - deepseek/deepseek-r1",
        "provider": "openrouter",
        "model_id": "deepseek/deepseek-r1",
        "base_url": "",
        "api_key_name": "OPENROUTER_API_KEY",
        "max_ctx": 32768,
        "temperature": 0.6,
        "custom_system_prompt": "",
    },
    {
        "id": "builtin-openrouter-qwen-coder-32b",
        "display_name": "OpenRouter - qwen/qwen-2.5-coder-32b-instruct",
        "provider": "openrouter",
        "model_id": "qwen/qwen-2.5-coder-32b-instruct",
        "base_url": "",
        "api_key_name": "OPENROUTER_API_KEY",
        "max_ctx": 32768,
        "temperature": 0.15,
        "custom_system_prompt": "",
    },
]


def _normalize_entry(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Tek bir model kaydını doğrular ve standart şemaya normalize eder."""
    provider = str(raw.get("provider", "ollama")).strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Desteklenmeyen sağlayıcı türü: '{provider}'")

    model_id = str(raw.get("model_id", "")).strip()
    if not model_id:
        raise ValueError("Model ID boş olamaz.")

    display_name = str(raw.get("display_name", "")).strip() or f"{provider.capitalize()} - {model_id}"
    base_url = str(raw.get("base_url", "")).strip()
    if provider == "openai_compatible" and not base_url:
        raise ValueError("OpenAI-Uyumlu sağlayıcı için Base URL zorunludur.")

    api_key_name = str(raw.get("api_key_name", "")).strip()
    if not api_key_name and provider in DEFAULT_PROVIDER_KEY_NAMES:
        api_key_name = DEFAULT_PROVIDER_KEY_NAMES[provider]

    try:
        max_ctx = int(raw.get("max_ctx", 16384))
    except (TypeError, ValueError):
        max_ctx = 16384
    max_ctx = max(1024, min(max_ctx, 2_000_000))

    try:
        temperature = float(raw.get("temperature", 0.3))
    except (TypeError, ValueError):
        temperature = 0.3
    temperature = round(max(0.0, min(temperature, 2.0)), 3)

    entry_id = str(raw.get("id", "")).strip() or f"custom-{uuid.uuid4().hex[:12]}"
    custom_system_prompt = str(raw.get("custom_system_prompt", "")).strip()
    model_memory = str(raw.get("model_memory", "") or "").strip()

    return {
        "id": entry_id,
        "display_name": display_name,
        "provider": provider,
        "model_id": model_id,
        "base_url": base_url,
        "api_key_name": api_key_name,
        "max_ctx": max_ctx,
        "temperature": temperature,
        "custom_system_prompt": custom_system_prompt,
        "model_memory": model_memory,
    }


class ModelRegistry:
    """Merkezi dinamik model ve API anahtar deposu."""

    def __init__(self, models_path: Optional[Path] = None, keys_path: Optional[Path] = None):
        self._lock = threading.RLock()
        self.models_path = Path(models_path) if models_path else MODELS_FILE
        self.keys_path = Path(keys_path) if keys_path else KEYS_FILE
        self.models_path.parent.mkdir(parents=True, exist_ok=True)
        self.keys_path.parent.mkdir(parents=True, exist_ok=True)
        self._models: List[Dict[str, Any]] = []
        self.reload()

    def reload(self) -> List[Dict[str, Any]]:
        """cache/models.json dosyasını diskten yükler; yoksa varsayılanlarla başlatır."""
        with self._lock:
            if not self.models_path.exists():
                self._models = [dict(m) for m in DEFAULT_MODELS]
                self._save_locked()
                return self.list_models()

            try:
                with open(self.models_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list) and data:
                    normalized: List[Dict[str, Any]] = []
                    for item in data:
                        if isinstance(item, dict):
                            try:
                                normalized.append(_normalize_entry(item))
                            except ValueError:
                                continue
                    if normalized:
                        self._models = normalized
                        return self.list_models()
            except Exception as e:
                print(f"[ModelRegistry] models.json okuma uyarısı: {e}")

            self._models = [dict(m) for m in DEFAULT_MODELS]
            self._save_locked()
            return self.list_models()

    def _save_locked(self):
        self.models_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.models_path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self._models, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, self.models_path)

    def list_models(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(m) for m in self._models]

    def get_model(self, entry_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for m in self._models:
                if m["id"] == entry_id:
                    return dict(m)
            return None

    def find_by_provider_and_model(
        self,
        provider: str,
        model_id: str,
        ollama_mapping: Optional[Dict[str, str]] = None,
    ) -> Optional[Dict[str, Any]]:
        prov = str(provider or "").strip().lower()
        target = str(model_id or "").strip().lower()
        mapping = ollama_mapping or {}
        with self._lock:
            for m in self._models:
                if m["provider"].lower() != prov:
                    continue
                raw_mid = m["model_id"].strip().lower()
                mapped_mid = mapping.get(m["model_id"], m["model_id"]).strip().lower() if prov == "ollama" else raw_mid
                if target in (raw_mid, mapped_mid):
                    return dict(m)
            return None

    def add_model(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            clean = _normalize_entry(entry)
            existing_ids = {m["id"] for m in self._models}
            if clean["id"] in existing_ids:
                clean["id"] = f"custom-{uuid.uuid4().hex[:12]}"
            self._models.append(clean)
            self._save_locked()
            return dict(clean)

    def update_model(self, entry_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for idx, m in enumerate(self._models):
                if m["id"] == entry_id:
                    merged = dict(m)
                    merged.update(updates)
                    merged["id"] = entry_id
                    clean = _normalize_entry(merged)
                    self._models[idx] = clean
                    self._save_locked()
                    return dict(clean)
            raise KeyError(f"Model kaydı bulunamadı: {entry_id}")

    def delete_model(self, entry_id: str) -> bool:
        with self._lock:
            for idx, m in enumerate(self._models):
                if m["id"] == entry_id:
                    self._models.pop(idx)
                    self._save_locked()
                    return True
            return False

    def reset_defaults(self) -> List[Dict[str, Any]]:
        with self._lock:
            self._models = [dict(m) for m in DEFAULT_MODELS]
            self._save_locked()
            return self.list_models()

    # ------------------------------------------------------------------
    # API Anahtarı Kalıcılığı (cache/keys.json)
    # ------------------------------------------------------------------
    def load_api_keys(self) -> Dict[str, str]:
        with self._lock:
            keys: Dict[str, str] = {k: "" for k in STANDARD_API_KEY_NAMES}
            if not self.keys_path.exists():
                return keys
            try:
                with open(self.keys_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for k, v in data.items():
                        k_clean = str(k).strip()
                        if k_clean:
                            keys[k_clean] = str(v).strip() if v is not None else ""
            except Exception as e:
                print(f"[ModelRegistry] keys.json okuma uyarısı: {e}")
            return keys

    def save_api_keys(self, keys: Dict[str, str]) -> Dict[str, str]:
        with self._lock:
            cleaned: Dict[str, str] = {}
            for k, v in keys.items():
                k_clean = str(k).strip()
                if k_clean:
                    cleaned[k_clean] = str(v).strip() if v is not None else ""

            self.keys_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.keys_path.with_suffix(".json.tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(cleaned, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.keys_path)
            try:
                os.chmod(self.keys_path, 0o600)
            except OSError:
                pass
            return cleaned
