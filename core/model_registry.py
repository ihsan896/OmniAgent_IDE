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
import re
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from core.atomic_io import atomic_write_json
from core.paths import CACHE_DIR

MODELS_FILE = CACHE_DIR / "models.json"
KEYS_FILE = CACHE_DIR / "keys.json"

KEYRING_SERVICE_NAME = "OmniAgent_IDE"
KEYRING_INDEX_KEY = "__key_index__"
KEYRING_PROBE_KEY = "__omniagent_keyring_probe__"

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
        raise ValueError(f"Unsupported provider: '{provider}'")

    model_id = str(raw.get("model_id", "")).strip()
    if not model_id:
        raise ValueError("Model ID cannot be empty.")

    display_name = str(raw.get("display_name", "")).strip() or f"{provider.capitalize()} - {model_id}"
    base_url = str(raw.get("base_url", "")).strip()
    if provider == "openai_compatible" and not base_url:
        raise ValueError("Base URL is required for openai_compatible provider.")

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

    def __init__(
        self,
        models_path: Optional[Path] = None,
        keys_path: Optional[Path] = None,
        *,
        use_keyring: Optional[bool] = None,
        keyring_module: Any = None,
    ):
        self._lock = threading.RLock()
        self.models_path = Path(models_path) if models_path else MODELS_FILE
        self.keys_path = Path(keys_path) if keys_path else KEYS_FILE
        self.models_path.parent.mkdir(parents=True, exist_ok=True)
        self.keys_path.parent.mkdir(parents=True, exist_ok=True)
        self._keyring: Any = None
        self._keyring_backend: str = ""
        self._storage_mode: str = "file_0600"
        self._storage_reason: str = ""
        self._init_keyring(
            keys_path_explicit=(keys_path is not None),
            use_keyring=use_keyring,
            keyring_module=keyring_module,
        )
        self._models: List[Dict[str, Any]] = []
        self.reload()

    def _init_keyring(
        self,
        *,
        keys_path_explicit: bool,
        use_keyring: Optional[bool],
        keyring_module: Any,
    ) -> None:
        if use_keyring is False or os.environ.get("OMNIAGENT_DISABLE_KEYRING") == "1":
            self._storage_mode = "file_0600"
            self._storage_reason = "keyring_disabled"
            return
        if use_keyring is None and keys_path_explicit and keyring_module is None:
            self._storage_mode = "file_0600"
            self._storage_reason = "custom_keys_path"
            return

        try:
            kr = keyring_module
            if kr is None:
                import keyring as kr  # type: ignore[no-redef]
            backend_name = ""
            try:
                backend = kr.get_keyring()
                backend_name = type(backend).__name__
            except Exception:
                backend_name = type(kr).__name__
            low_name = backend_name.lower()
            if "fail" in low_name or "null" in low_name:
                self._storage_mode = "file_0600"
                self._storage_reason = f"unsupported_backend:{backend_name}"
                self._keyring_backend = backend_name
                return

            probe_val = f"probe-{uuid.uuid4().hex}"
            kr.set_password(KEYRING_SERVICE_NAME, KEYRING_PROBE_KEY, probe_val)
            read_back = kr.get_password(KEYRING_SERVICE_NAME, KEYRING_PROBE_KEY)
            try:
                kr.delete_password(KEYRING_SERVICE_NAME, KEYRING_PROBE_KEY)
            except Exception:
                pass
            if read_back != probe_val:
                self._storage_mode = "file_0600"
                self._storage_reason = "probe_mismatch"
                self._keyring_backend = backend_name
                return

            self._keyring = kr
            self._keyring_backend = backend_name
            self._storage_mode = "keyring"
            self._storage_reason = "verified"
        except ImportError:
            self._storage_mode = "file_0600"
            self._storage_reason = "keyring_not_installed"
        except Exception as exc:
            self._storage_mode = "file_0600"
            self._storage_reason = f"keyring_error:{type(exc).__name__}"

    def get_key_storage_mode(self) -> str:
        with self._lock:
            return self._storage_mode

    def get_key_storage_info(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "mode": self._storage_mode,
                "backend": self._keyring_backend or "none",
                "reason": self._storage_reason,
                "keys_file_exists": self.keys_path.exists(),
            }

    def _discover_initial_models_locked(self) -> List[Dict[str, Any]]:
        """
        First-run discovery when models.json does not exist yet.
        Only registers local Ollama models that are actually installed; never seeds
        unkeyed cloud models or uninstalled builtin-ollama-* ghost entries.
        """
        installed_tags, _source = self.list_installed_ollama_tags(timeout=1.5)
        if not installed_tags:
            return []

        lower_set = {str(tag).strip().lower() for tag in installed_tags if str(tag).strip()}
        deduped_tags = sorted(
            tag for tag in lower_set if ":" in tag or f"{tag}:latest" not in lower_set
        )

        preset_lookup: Dict[str, Dict[str, Any]] = {}
        for m in DEFAULT_MODELS:
            if str(m.get("provider", "")).lower() != "ollama":
                continue
            mid_low = str(m.get("model_id", "")).strip().lower()
            if not mid_low:
                continue
            preset_lookup[mid_low] = m
            if ":" not in mid_low:
                preset_lookup[f"{mid_low}:latest"] = m

        discovered: List[Dict[str, Any]] = []
        used_ids: Set[str] = set()
        for tag in deduped_tags:
            preset = preset_lookup.get(tag)
            if preset is None and tag.endswith(":latest"):
                preset = preset_lookup.get(tag[:-7])
            slug = re.sub(r"[^a-z0-9]+", "-", tag).strip("-") or "model"
            entry_id = f"local-ollama-{slug}"
            if entry_id in used_ids:
                suffix = 2
                while f"{entry_id}-{suffix}" in used_ids:
                    suffix += 1
                entry_id = f"{entry_id}-{suffix}"
            used_ids.add(entry_id)

            discovered.append(
                _normalize_entry({
                    "id": entry_id,
                    "display_name": f"Ollama - {tag}",
                    "provider": "ollama",
                    "model_id": tag,
                    "base_url": "",
                    "api_key_name": "",
                    "max_ctx": int(preset["max_ctx"]) if preset else 16384,
                    "temperature": float(preset["temperature"]) if preset else 0.2,
                    "custom_system_prompt": "",
                })
            )
        return discovered

    def reload(self) -> List[Dict[str, Any]]:
        """Loads models.json from disk; on first run discovers only installed Ollama models (or [])."""
        with self._lock:
            if not self.models_path.exists():
                self._models = self._discover_initial_models_locked()
                self._save_locked()
                return self.list_models()

            try:
                with open(self.models_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    normalized: List[Dict[str, Any]] = []
                    for item in data:
                        if isinstance(item, dict):
                            try:
                                normalized.append(_normalize_entry(item))
                            except ValueError:
                                continue
                    # Respect user-emptied models.json ([] stays empty; never force-inject DEFAULT_MODELS)
                    self._models = normalized
                    return self.list_models()
            except Exception as e:
                print(f"[ModelRegistry] models.json read warning: {e}")

            self._models = []
            return self.list_models()

    def _save_locked(self):
        atomic_write_json(self.models_path, self._models)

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

    def delete_models(self, entry_ids: Iterable[str]) -> int:
        """Atomically deletes multiple models by ID in a single disk write."""
        target_ids = {str(eid).strip() for eid in entry_ids if str(eid).strip()}
        if not target_ids:
            return 0
        with self._lock:
            before = len(self._models)
            self._models = [m for m in self._models if m["id"] not in target_ids]
            removed = before - len(self._models)
            if removed > 0:
                self._save_locked()
            return removed

    @staticmethod
    def list_installed_ollama_tags(
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 2.5,
    ) -> Tuple[Optional[Set[str]], str]:
        """
        Returns (installed_tags_lowercase, source).
        Returns (None, "offline") when Ollama daemon & CLI are both unreachable.
        """
        tags: Set[str] = set()
        # 1. Fast HTTP API probe
        try:
            import requests

            resp = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                for item in data.get("models") or []:
                    name = str(item.get("name") or "").strip().lower()
                    if not name:
                        continue
                    tags.add(name)
                    if ":" in name:
                        base_name, tag_part = name.split(":", 1)
                        if tag_part == "latest":
                            tags.add(base_name)
                return tags, "api"
        except Exception:
            pass

        # 2. CLI fallback (`ollama list`)
        try:
            res = subprocess.run(
                ["ollama", "list"],
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                encoding="utf-8",
                errors="ignore",
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines()[1:]:
                    parts = line.split()
                    if not parts:
                        continue
                    name = parts[0].strip().lower()
                    tags.add(name)
                    if ":" in name:
                        base_name, tag_part = name.split(":", 1)
                        if tag_part == "latest":
                            tags.add(base_name)
                return tags, "cli"
        except Exception:
            pass

        return None, "offline"

    def find_ghost_models(
        self,
        *,
        installed_ollama: Optional[Set[str]] = None,
        api_keys: Optional[Dict[str, str]] = None,
        ollama_mapping: Optional[Dict[str, str]] = None,
        include_unverified_local: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Identifies unavailable/ghost models:
        - Local Ollama models missing from `installed_ollama` (or all local if `include_unverified_local=True` and Ollama offline).
        - Cloud models whose required API key is absent (excluding local OpenAI-compatible endpoints).
        """
        keys = api_keys if api_keys is not None else self.load_api_keys()
        mapping = ollama_mapping or {}
        installed = {str(t).strip().lower() for t in installed_ollama} if installed_ollama is not None else None
        ghosts: List[Dict[str, Any]] = []

        with self._lock:
            for m in self._models:
                prov = str(m.get("provider", "")).strip().lower()
                mid = str(m.get("model_id", "")).strip()
                mid_low = mid.lower()

                if prov == "ollama":
                    if installed is None:
                        if include_unverified_local:
                            ghosts.append({**m, "ghost_reason": "ollama_offline_unverified"})
                        continue
                    mapped = str(mapping.get(mid, "")).strip().lower()
                    candidates = {mid_low}
                    if ":" not in mid_low:
                        candidates.add(f"{mid_low}:latest")
                    if mapped:
                        candidates.add(mapped)
                        if ":" not in mapped:
                            candidates.add(f"{mapped}:latest")
                    if not (candidates & installed):
                        ghosts.append({**m, "ghost_reason": "ollama_not_installed"})
                    continue

                base_url = str(m.get("base_url") or DEFAULT_PROVIDER_BASE_URLS.get(prov, "")).strip().lower()
                is_local_compat = prov == "openai_compatible" and any(
                    h in base_url for h in ("127.0.0.1", "localhost", "0.0.0.0")
                )
                if is_local_compat:
                    continue

                key_name = str(m.get("api_key_name") or DEFAULT_PROVIDER_KEY_NAMES.get(prov, "")).strip()
                if key_name and not str(keys.get(key_name, "") or "").strip():
                    ghosts.append({**m, "ghost_reason": "missing_api_key"})

        return ghosts

    def prune_ghost_models(
        self,
        *,
        installed_ollama: Optional[Set[str]] = None,
        api_keys: Optional[Dict[str, str]] = None,
        ollama_mapping: Optional[Dict[str, str]] = None,
        include_unverified_local: bool = False,
    ) -> Dict[str, Any]:
        """Removes all ghost/unavailable models atomically and returns a summary dict."""
        ghosts = self.find_ghost_models(
            installed_ollama=installed_ollama,
            api_keys=api_keys,
            ollama_mapping=ollama_mapping,
            include_unverified_local=include_unverified_local,
        )
        removed_count = self.delete_models(g["id"] for g in ghosts)
        with self._lock:
            remaining_count = len(self._models)
        return {
            "removed": ghosts,
            "removed_count": removed_count,
            "remaining_count": remaining_count,
        }

    def prune_unconfigured_builtins(
        self,
        *,
        installed_ollama: Optional[Set[str]] = None,
        ollama_checked: bool = False,
        api_keys: Optional[Dict[str, str]] = None,
        ollama_mapping: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Automatically removes legacy `builtin-*` ghost entries that are unconfigured:
        - `builtin-*` cloud models missing their required API key.
        - `builtin-*` Ollama models missing from `installed_ollama` (when Ollama is reachable).
        Preserves user-added (`custom-*`), auto-detected (`detected-*`), and discovered (`local-ollama-*`) entries.
        """
        keys = api_keys if api_keys is not None else self.load_api_keys()
        mapping = ollama_mapping or {}

        with self._lock:
            has_builtin_ollama = any(
                str(m.get("id", "")).startswith("builtin-")
                and str(m.get("provider", "")).strip().lower() == "ollama"
                for m in self._models
            )

        if installed_ollama is None and not ollama_checked and has_builtin_ollama:
            installed_ollama, _source = self.list_installed_ollama_tags(timeout=1.5)

        installed = (
            {str(t).strip().lower() for t in installed_ollama if str(t).strip()}
            if installed_ollama is not None
            else None
        )

        removed_entries: List[Dict[str, Any]] = []
        with self._lock:
            for m in self._models:
                entry_id = str(m.get("id", ""))
                if not entry_id.startswith("builtin-"):
                    continue
                prov = str(m.get("provider", "")).strip().lower()
                mid_low = str(m.get("model_id", "")).strip().lower()

                if prov == "ollama":
                    if installed is None:
                        continue
                    mapped = str(mapping.get(str(m.get("model_id", "")).strip(), "")).strip().lower()
                    candidates = {mid_low}
                    if ":" not in mid_low:
                        candidates.add(f"{mid_low}:latest")
                    if mapped:
                        candidates.add(mapped)
                        if ":" not in mapped:
                            candidates.add(f"{mapped}:latest")
                    if not (candidates & installed):
                        removed_entries.append({**m, "ghost_reason": "builtin_ollama_not_installed"})
                    continue

                base_url = str(m.get("base_url") or DEFAULT_PROVIDER_BASE_URLS.get(prov, "")).strip().lower()
                is_local_compat = prov == "openai_compatible" and any(
                    h in base_url for h in ("127.0.0.1", "localhost", "0.0.0.0")
                )
                if is_local_compat:
                    continue

                key_name = str(m.get("api_key_name") or DEFAULT_PROVIDER_KEY_NAMES.get(prov, "")).strip()
                if key_name and not str(keys.get(key_name, "") or "").strip():
                    removed_entries.append({**m, "ghost_reason": "builtin_missing_api_key"})

        removed_count = self.delete_models(e["id"] for e in removed_entries)
        with self._lock:
            remaining_count = len(self._models)
        return {
            "removed": removed_entries,
            "removed_count": removed_count,
            "remaining_count": remaining_count,
        }

    def reset_defaults(self) -> List[Dict[str, Any]]:
        with self._lock:
            self._models = [dict(m) for m in DEFAULT_MODELS]
            self._save_locked()
            return self.list_models()

    # ------------------------------------------------------------------
    # API Anahtarı Kalıcılığı (OS keyring + otomatik 0600 cache/keys.json fallback)
    # ------------------------------------------------------------------
    def _load_file_keys_locked(self) -> Dict[str, str]:
        file_keys: Dict[str, str] = {}
        if not self.keys_path.exists():
            return file_keys
        try:
            with open(self.keys_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    k_clean = str(k).strip()
                    if not k_clean or k_clean.startswith("__"):
                        continue
                    file_keys[k_clean] = str(v).strip() if v is not None else ""
        except Exception as e:
            print(f"[ModelRegistry] keys.json read warning: {e}")
        return file_keys

    def load_api_keys(self) -> Dict[str, str]:
        with self._lock:
            keys: Dict[str, str] = {k: "" for k in STANDARD_API_KEY_NAMES}
            file_keys = self._load_file_keys_locked()
            keys.update(file_keys)

            if self._storage_mode == "keyring" and self._keyring is not None:
                names: Set[str] = set(STANDARD_API_KEY_NAMES) | set(file_keys.keys())
                try:
                    raw_index = self._keyring.get_password(KEYRING_SERVICE_NAME, KEYRING_INDEX_KEY)
                    if raw_index:
                        parsed = json.loads(raw_index)
                        if isinstance(parsed, list):
                            for item in parsed:
                                item_clean = str(item).strip()
                                if item_clean and not item_clean.startswith("__"):
                                    names.add(item_clean)
                except Exception:
                    pass
                for name in names:
                    try:
                        val = self._keyring.get_password(KEYRING_SERVICE_NAME, name)
                        if val is not None and str(val).strip():
                            keys[name] = str(val).strip()
                    except Exception:
                        continue
            return keys

    def save_api_keys(self, keys: Dict[str, str]) -> Dict[str, str]:
        with self._lock:
            cleaned: Dict[str, str] = {}
            for k, v in keys.items():
                k_clean = str(k).strip()
                if not k_clean or k_clean.startswith("__"):
                    continue
                cleaned[k_clean] = str(v).strip() if v is not None else ""

            if self._storage_mode == "keyring" and self._keyring is not None:
                try:
                    stored_names: List[str] = []
                    for name, val in cleaned.items():
                        if val:
                            self._keyring.set_password(KEYRING_SERVICE_NAME, name, val)
                            verify = self._keyring.get_password(KEYRING_SERVICE_NAME, name)
                            if verify != val:
                                raise RuntimeError(f"keyring read-back mismatch for {name}")
                            stored_names.append(name)
                        else:
                            try:
                                self._keyring.delete_password(KEYRING_SERVICE_NAME, name)
                            except Exception:
                                pass
                    index_payload = json.dumps(sorted(stored_names))
                    self._keyring.set_password(KEYRING_SERVICE_NAME, KEYRING_INDEX_KEY, index_payload)
                    if self._keyring.get_password(KEYRING_SERVICE_NAME, KEYRING_INDEX_KEY) != index_payload:
                        raise RuntimeError("keyring index read-back mismatch")
                    # Scrub any plaintext secrets from keys.json while preserving marker
                    atomic_write_json(self.keys_path, {"__storage__": "keyring"}, mode=0o600)
                    return cleaned
                except Exception as exc:
                    self._storage_mode = "file_0600"
                    self._storage_reason = f"keyring_write_fallback:{type(exc).__name__}"

            atomic_write_json(self.keys_path, cleaned, mode=0o600)
            return cleaned
