"""
OmniAgent_IDE - 2025-2026+ Otomatik Model Katalog Motoru (core/catalog.py)
Sürüm: 1.0
Tanım:
- ~500+ modeli doğrudan cache/models.json içine yığmak yerine ayrı cache/catalog.json
  dosyasında yönetir; ModelRegistry yalnızca kullanıcının seçtiği aktif modelleri tutar.
- OpenRouter (/api/v1/models, created >= 1735689600 -> 2025-01-01+ filtresi),
  Ollama kütüphanesi (:cloud ve *-cloud etiketlerini yerel listeden kesin ayıklayarak)
  ve güncel 2025-2026 doğrudan sağlayıcı modellerini otomatik senkronize eder.
- İnternet yokken yerleşik 2025-2026 çevrimdışı katalogla sorunsuz çalışır.
- Süresi dolan / eski modeller için replacement_id önerir.
"""

import datetime
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.paths import CACHE_DIR

CATALOG_FILE = CACHE_DIR / "catalog.json"

# 2025-01-01T00:00:00Z — 2025 öncesi tüm eski modeller dışlanır
MIN_RELEASE_TS = 1735689600
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OLLAMA_LIBRARY_URL = "https://ollama.com/library"

_CLOUD_TAG_RE = re.compile(r"(?:^|:|-)cloud$", re.IGNORECASE)
_SIZE_TOKEN_RE = re.compile(r"^e?(\d+(?:\.\d+)?)([bm])$", re.IGNORECASE)

# Süresi dolmuş veya eski modeller için güncel 2025-2026 replacement_id önerileri
DEPRECATED_REPLACEMENTS: Dict[str, str] = {
    "gemini-1.5-pro": "gemini-2.5-pro",
    "gemini-1.5-flash": "gemini-2.5-flash",
    "gemini-2.0-flash-exp": "gemini-2.5-flash",
    "gemini-3.8-flash": "gemini-2.5-flash",
    "deepseek-v4.1-flash": "deepseek-chat",
    "deepseek-v4-pro": "deepseek-reasoner",
    "llama3.2:3b": "Beelzebub4883/llama-3.2-3b-uncensored",
    "qwen2.5-coder:3b": "qwen3.5:4b",
    "google/gemini-pro-1.5": "google/gemini-2.5-pro",
    "google/gemini-flash-1.5": "google/gemini-2.5-flash",
    "anthropic/claude-3-opus": "anthropic/claude-sonnet-4",
    "anthropic/claude-3.5-sonnet": "anthropic/claude-sonnet-4",
    "openai/gpt-4-0314": "openai/gpt-4.1",
}

# İnternet yokken de eksiksiz çalışan 2025-2026 çevrimdışı katalog şablonu
OFFLINE_SEED_CATALOG: List[Dict[str, Any]] = [
    # --- Yerel Ollama (2025-2026, abliterated / düşük-sansürlü & açık ağırlıklı) ---
    {
        "provider": "ollama",
        "model_id": "qwen2.5-coder:3b",
        "display_name": "Ollama - Qwen 2.5 Coder 3B (Fast Coding)",
        "max_ctx": 32768,
        "temperature": 0.2,
        "params_total_b": 1.7,
        "params_active_b": 1.7,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 1.2,
        "uncensored": False,
        "capabilities": ["tools", "fast", "coding"],
        "release_ts": 1775000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "huihui_ai/qwen3.5-abliterated:2B",
        "display_name": "Ollama - Qwen 3.5 Abliterated 2B",
        "max_ctx": 16384,
        "temperature": 0.25,
        "params_total_b": 2.0,
        "params_active_b": 2.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 1.9,
        "uncensored": True,
        "capabilities": ["tools", "coding", "security", "abliterated"],
        "release_ts": 1768000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "gemma3:4b",
        "display_name": "Ollama - Gemma 3 4B",
        "max_ctx": 32768,
        "temperature": 0.15,
        "params_total_b": 3.0,
        "params_active_b": 3.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 2.1,
        "uncensored": False,
        "capabilities": ["tools", "coding", "thinking"],
        "release_ts": 1785000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "Beelzebub4883/llama-3.2-3b-uncensored",
        "display_name": "Ollama - Llama 3.2 3B Uncensored",
        "max_ctx": 8192,
        "temperature": 0.4,
        "params_total_b": 3.2,
        "params_active_b": 3.2,
        "is_moe": False,
        "quant": "Q8_0",
        "disk_gb": 3.8,
        "uncensored": True,
        "capabilities": ["security", "red-team", "uncensored"],
        "release_ts": 1742000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "phi4-mini",
        "display_name": "Ollama - Phi-4 Mini 3.8B",
        "max_ctx": 32768,
        "temperature": 0.2,
        "params_total_b": 3.8,
        "params_active_b": 3.8,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 2.5,
        "uncensored": False,
        "capabilities": ["math", "coding", "tools"],
        "release_ts": 1740800000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen3.5:4b",
        "display_name": "Ollama - Qwen 3.5 4B (Dengeli)",
        "max_ctx": 16384,
        "temperature": 0.15,
        "params_total_b": 4.0,
        "params_active_b": 4.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 3.4,
        "uncensored": False,
        "capabilities": ["coding", "tools", "thinking"],
        "release_ts": 1767500000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen2.5-coder:7b",
        "display_name": "Ollama - Qwen 2.5 Coder 7B",
        "max_ctx": 32768,
        "temperature": 0.2,
        "params_total_b": 4.0,
        "params_active_b": 4.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 2.8,
        "uncensored": False,
        "capabilities": ["vision", "tools", "thinking"],
        "release_ts": 1788000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen3:8b",
        "display_name": "Ollama - Qwen 3 8B",
        "max_ctx": 128000,
        "temperature": 0.25,
        "params_total_b": 5.1,
        "params_active_b": 2.3,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 4.6,
        "uncensored": False,
        "capabilities": ["vision", "tools", "thinking"],
        "release_ts": 1791000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "gemma3:12b",
        "display_name": "Ollama - Gemma 3 12B",
        "max_ctx": 32768,
        "temperature": 0.15,
        "params_total_b": 8.0,
        "params_active_b": 8.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 5.2,
        "uncensored": False,
        "capabilities": ["coding", "tools", "thinking"],
        "release_ts": 1785000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "huihui_ai/deepseek-r1-abliterated:8b",
        "display_name": "Ollama - DeepSeek-R1 Abliterated 8B",
        "max_ctx": 32768,
        "temperature": 0.55,
        "params_total_b": 8.0,
        "params_active_b": 8.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 5.0,
        "uncensored": True,
        "capabilities": ["reasoning", "security", "abliterated", "thinking"],
        "release_ts": 1743000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen2.5-coder:14b",
        "display_name": "Ollama - Qwen 2.5 Coder 14B",
        "max_ctx": 32768,
        "temperature": 0.25,
        "params_total_b": 9.0,
        "params_active_b": 9.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 5.8,
        "uncensored": False,
        "capabilities": ["vision", "tools", "thinking", "coding"],
        "release_ts": 1790000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "huihui_ai/qwen3-abliterated:14b",
        "display_name": "Ollama - Qwen 3 Abliterated 14B",
        "max_ctx": 32768,
        "temperature": 0.2,
        "params_total_b": 14.8,
        "params_active_b": 14.8,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 9.0,
        "uncensored": True,
        "capabilities": ["coding", "security", "abliterated", "tools", "thinking"],
        "release_ts": 1748000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen3:14b",
        "display_name": "Ollama - Qwen 3 14B",
        "max_ctx": 65536,
        "temperature": 0.25,
        "params_total_b": 26.0,
        "params_active_b": 5.4,
        "is_moe": True,
        "quant": "Q4_K_M",
        "disk_gb": 16.2,
        "uncensored": False,
        "capabilities": ["vision", "tools", "thinking"],
        "release_ts": 1791500000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen3:30b-a3b",
        "display_name": "Ollama - Qwen 3 30B-A3B (MoE 3B Active)",
        "max_ctx": 65536,
        "temperature": 0.2,
        "params_total_b": 27.0,
        "params_active_b": 27.0,
        "is_moe": False,
        "quant": "Q4_K_M",
        "disk_gb": 17.0,
        "uncensored": False,
        "capabilities": ["vision", "tools", "thinking", "coding"],
        "release_ts": 1794000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen3:32b",
        "display_name": "Ollama - Qwen 3 32B",
        "max_ctx": 65536,
        "temperature": 0.25,
        "params_total_b": 30.0,
        "params_active_b": 3.0,
        "is_moe": True,
        "quant": "Q4_K_M",
        "disk_gb": 18.6,
        "uncensored": False,
        "capabilities": ["tools", "thinking", "fast-moe"],
        "release_ts": 1793000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    {
        "provider": "ollama",
        "model_id": "qwen2.5-coder:32b",
        "display_name": "Ollama - Qwen 2.5 Coder 32B",
        "max_ctx": 131072,
        "temperature": 0.2,
        "params_total_b": 39.8,
        "params_active_b": 2.5,
        "is_moe": True,
        "quant": "Q4_K_M",
        "disk_gb": 24.5,
        "uncensored": False,
        "capabilities": ["coding", "tools", "thinking", "fast-moe"],
        "release_ts": 1792000000,
        "is_local": True,
        "is_free": True,
        "verified_tag": True,
    },
    # --- Güncel 2025-2026 Bulut Sağlayıcı Şablonları ---
    {
        "provider": "gemini",
        "model_id": "gemini-2.5-flash",
        "display_name": "Google - gemini-2.5-flash",
        "max_ctx": 1048576,
        "temperature": 0.3,
        "capabilities": ["vision", "tools", "thinking"],
        "release_ts": 1745000000,
        "is_local": False,
        "is_free": False,
    },
    {
        "provider": "gemini",
        "model_id": "gemini-2.5-pro",
        "display_name": "Google - gemini-2.5-pro",
        "max_ctx": 1048576,
        "temperature": 0.25,
        "capabilities": ["vision", "tools", "thinking", "coding"],
        "release_ts": 1745000000,
        "is_local": False,
        "is_free": False,
    },
    {
        "provider": "groq",
        "model_id": "openai/gpt-oss-120b",
        "display_name": "Groq - openai/gpt-oss-120b",
        "max_ctx": 131072,
        "temperature": 0.3,
        "capabilities": ["tools", "reasoning", "fast"],
        "release_ts": 1754000000,
        "is_local": False,
        "is_free": False,
    },
    {
        "provider": "groq",
        "model_id": "qwen/qwen3-32b",
        "display_name": "Groq - qwen/qwen3-32b",
        "max_ctx": 131072,
        "temperature": 0.2,
        "capabilities": ["coding", "tools", "thinking"],
        "release_ts": 1746000000,
        "is_local": False,
        "is_free": False,
    },
    {
        "provider": "deepseek",
        "model_id": "deepseek-chat",
        "display_name": "DeepSeek - deepseek-chat",
        "max_ctx": 128000,
        "temperature": 0.3,
        "capabilities": ["coding", "tools"],
        "release_ts": 1742000000,
        "is_local": False,
        "is_free": False,
    },
    {
        "provider": "deepseek",
        "model_id": "deepseek-reasoner",
        "display_name": "DeepSeek - deepseek-reasoner",
        "max_ctx": 128000,
        "temperature": 0.6,
        "capabilities": ["reasoning", "thinking", "coding"],
        "release_ts": 1742000000,
        "is_local": False,
        "is_free": False,
    },
    {
        "provider": "openrouter",
        "model_id": "deepseek/deepseek-r1",
        "display_name": "OpenRouter - deepseek/deepseek-r1",
        "max_ctx": 128000,
        "temperature": 0.6,
        "capabilities": ["reasoning", "thinking"],
        "release_ts": 1737331200,
        "is_local": False,
        "is_free": False,
    },
    {
        "provider": "openrouter",
        "model_id": "qwen/qwen-2.5-coder-32b-instruct",
        "display_name": "OpenRouter - qwen/qwen-2.5-coder-32b-instruct",
        "max_ctx": 32768,
        "temperature": 0.15,
        "capabilities": ["coding"],
        "release_ts": 1736000000,
        "is_local": False,
        "is_free": False,
    },
]


def is_cloud_only_ollama_tag(model_id: str, badges: Optional[List[str]] = None, size_badges: Optional[List[str]] = None) -> bool:
    """
    Ollama modelinin/etiketinin yalnızca bulut (:cloud / *-cloud veya yerel boyut etiketi olmayan
    cloud-only kart) olup olmadığını kesin olarak saptar.
    """
    mid = str(model_id or "").strip().lower()
    if _CLOUD_TAG_RE.search(mid) or ":cloud" in mid or "-cloud" in mid:
        return True
    badge_set = {str(b).strip().lower() for b in (badges or [])}
    if "cloud" in badge_set and not (size_badges or []):
        return True
    return False


def suggest_replacement(model_id: str) -> Optional[str]:
    """Süresi dolmuş veya eski bir model kimliği için 2025-2026 replacement_id döndürür."""
    mid = str(model_id or "").strip()
    if mid in DEPRECATED_REPLACEMENTS:
        return DEPRECATED_REPLACEMENTS[mid]
    low = mid.lower()
    for old_k, new_v in DEPRECATED_REPLACEMENTS.items():
        if low == old_k.lower():
            return new_v
    return None


def has_any_cloud_api_key(keys: Optional[Dict[str, str]]) -> bool:
    """cache/keys.json içinde en az bir geçerli (boş olmayan) bulut API anahtarı var mı kontrol eder."""
    if not isinstance(keys, dict):
        return False
    for k, v in keys.items():
        if str(k).strip() and str(v or "").strip():
            return True
    return False


def _parse_size_badge_to_b(size_token: str) -> Optional[float]:
    m = _SIZE_TOKEN_RE.match(str(size_token or "").strip())
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    return round(val / 1000.0, 3) if unit == "m" else val


def _parse_utc_title_ts(title_text: str) -> Optional[int]:
    """Ollama HTML 'Oct 12, 2026 10:18 PM UTC' veya 'Updated Oct 12, 2026' metnini Unix timestamp'e çevirir."""
    cleaned = str(title_text or "").replace("Updated", "").strip()
    for fmt in ("%b %d, %Y %I:%M %p %Z", "%b %d, %Y", "%B %d, %Y"):
        try:
            dt = datetime.datetime.strptime(cleaned, fmt)
            return int(dt.replace(tzinfo=datetime.timezone.utc).timestamp())
        except ValueError:
            continue
    year_m = re.search(r"\b(202[0-9])\b", cleaned)
    if year_m:
        y = int(year_m.group(1))
        return int(datetime.datetime(y, 1, 1, tzinfo=datetime.timezone.utc).timestamp())
    return None


def parse_openrouter_models(payload: Dict[str, Any], min_ts: int = MIN_RELEASE_TS) -> List[Dict[str, Any]]:
    """OpenRouter /api/v1/models JSON yanıtından 2025+ modelleri ayrıştırır."""
    items = payload.get("data", []) if isinstance(payload, dict) else []
    results: List[Dict[str, Any]] = []
    now_iso = datetime.datetime.now(datetime.timezone.utc).date().isoformat()

    for raw in items:
        if not isinstance(raw, dict):
            continue
        try:
            mid = str(raw.get("id", "")).strip()
            if not mid:
                continue
            try:
                created = int(float(raw.get("created") or 0))
            except (TypeError, ValueError):
                created = 0
            if created < min_ts:
                continue

            pricing = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
            p_prompt = str(pricing.get("prompt", "") or "")
            p_comp = str(pricing.get("completion", "") or "")
            is_free = mid.endswith(":free") or (p_prompt == "0" and p_comp == "0")

            exp_date = str(raw.get("expiration_date") or "").strip()
            is_expired = bool(exp_date and exp_date < now_iso)
            replacement = suggest_replacement(mid)

            arch = raw.get("architecture") if isinstance(raw.get("architecture"), dict) else {}
            input_mods = arch.get("input_modalities") if isinstance(arch.get("input_modalities"), list) else []
            sup_params = raw.get("supported_parameters") if isinstance(raw.get("supported_parameters"), list) else []
            caps: List[str] = []
            if "image" in input_mods:
                caps.append("vision")
            if raw.get("reasoning") or "reasoning" in sup_params:
                caps.append("thinking")
            if "tools" in sup_params:
                caps.append("tools")
            if is_free:
                caps.append("free")

            try:
                ctx = int(float(raw.get("context_length") or 32768))
            except (TypeError, ValueError):
                ctx = 32768
            name = str(raw.get("name") or mid).strip()
            results.append({
                "provider": "openrouter",
                "model_id": mid,
                "display_name": f"OpenRouter - {name}",
                "max_ctx": max(1024, min(ctx, 2_000_000)),
                "temperature": 0.6 if "thinking" in caps else 0.3,
                "capabilities": caps,
                "release_ts": created,
                "is_local": False,
                "is_free": is_free,
                "is_open_weight": bool(raw.get("is_open_weight", False)),
                "expired": is_expired,
                "replacement_id": replacement or "",
                "source": "openrouter_api",
            })
        except Exception:
            continue
    return results


def parse_ollama_library_html(html_text: str, min_ts: int = MIN_RELEASE_TS) -> List[Dict[str, Any]]:
    """
    https://ollama.com/library HTML çıktısından 2025+ yerel modelleri ayrıştırır;
    :cloud ve cloud-only kayıtları kesin olarak dışlar.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "html.parser")
    results: List[Dict[str, Any]] = []

    for link in soup.select('a[href^="/library/"]'):
        href = str(link.get("href") or "")
        slug = href.removeprefix("/library/").strip("/")
        if not slug or "/" in slug:
            continue

        spans = [s.get_text(" ", strip=True) for s in link.find_all("span")]
        badges: List[str] = []
        size_badges: List[str] = []
        for sp in spans:
            low = sp.lower()
            if low in ("vision", "tools", "thinking", "audio", "embedding", "cloud"):
                badges.append(low)
            elif _SIZE_TOKEN_RE.match(low):
                size_badges.append(low)

        if is_cloud_only_ollama_tag(slug, badges=badges, size_badges=size_badges):
            continue

        # Yayın/güncelleme tarihi filtresi (2025+)
        ts: Optional[int] = None
        for el in link.find_all(attrs={"title": True}):
            parsed = _parse_utc_title_ts(str(el.get("title", "")))
            if parsed:
                ts = parsed
                break
        if ts is not None and ts < min_ts:
            continue

        # Embedding-only modelleri ajan sohbet kataloğundan ayır
        if "embedding" in badges and "tools" not in badges and "thinking" not in badges:
            continue

        if not size_badges:
            size_badges = ["latest"]

        for sz in size_badges[:3]:
            model_tag = f"{slug}:{sz}" if sz != "latest" else slug
            if is_cloud_only_ollama_tag(model_tag, badges=badges, size_badges=size_badges):
                continue
            params_b = _parse_size_badge_to_b(sz) or 4.0
            est_disk_gb = round(max(0.8, params_b * 0.62), 1)
            results.append({
                "provider": "ollama",
                "model_id": model_tag,
                "display_name": f"Ollama - {model_tag}",
                "max_ctx": 32768 if params_b >= 7 else 16384,
                "temperature": 0.25,
                "params_total_b": params_b,
                "params_active_b": params_b,
                "is_moe": False,
                "quant": "Q4_K_M",
                "disk_gb": est_disk_gb,
                "uncensored": any(k in slug.lower() for k in ("uncensored", "abliterated", "dolphin", "heretic")),
                "capabilities": [b for b in badges if b != "cloud"],
                "release_ts": ts or MIN_RELEASE_TS,
                "is_local": True,
                "is_free": True,
                "expired": False,
                "replacement_id": suggest_replacement(model_tag) or "",
                "source": "ollama_library",
            })

    return results


class CatalogManager:
    """cache/catalog.json üzerinde 500+ güncel 2025-2026 model kataloğu yöneticisi."""

    def __init__(self, catalog_path: Optional[Path] = None):
        self._lock = threading.RLock()
        self.catalog_path = Path(catalog_path) if catalog_path else CATALOG_FILE
        self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
        self._models: List[Dict[str, Any]] = []
        self._synced_at: str = ""
        self.load()

    def load(self) -> List[Dict[str, Any]]:
        with self._lock:
            if self.catalog_path.exists():
                try:
                    with open(self.catalog_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict) and isinstance(data.get("models"), list) and data["models"]:
                        self._models = data["models"]
                        self._synced_at = str(data.get("synced_at", ""))
                        return list(self._models)
                except Exception as e:
                    print(f"[Catalog] catalog.json okuma uyarısı: {e}")

            self._models = [dict(m) for m in OFFLINE_SEED_CATALOG]
            self._synced_at = "offline-seed"
            self._save_locked()
            return list(self._models)

    def _save_locked(self) -> None:
        self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "synced_at": self._synced_at,
            "min_release_ts": MIN_RELEASE_TS,
            "total_count": len(self._models),
            "models": self._models,
        }
        tmp = self.catalog_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.catalog_path)

    def list_models(
        self,
        *,
        provider: Optional[str] = None,
        local_only: bool = False,
        cloud_only: bool = False,
        free_only: bool = False,
        uncensored_only: bool = False,
        query: str = "",
    ) -> List[Dict[str, Any]]:
        q = str(query or "").strip().lower()
        prov = str(provider or "").strip().lower()
        with self._lock:
            out: List[Dict[str, Any]] = []
            for m in self._models:
                if prov and m.get("provider", "").lower() != prov:
                    continue
                if local_only and not m.get("is_local"):
                    continue
                if cloud_only and m.get("is_local"):
                    continue
                if free_only and not m.get("is_free"):
                    continue
                if uncensored_only and not m.get("uncensored"):
                    continue
                if q:
                    hay = f"{m.get('display_name', '')} {m.get('model_id', '')} {' '.join(m.get('capabilities', []))}".lower()
                    if q not in hay:
                        continue
                out.append(dict(m))
            return out

    def get_meta(self) -> Dict[str, Any]:
        with self._lock:
            local_cnt = sum(1 for m in self._models if m.get("is_local"))
            return {
                "synced_at": self._synced_at,
                "total_count": len(self._models),
                "local_count": local_cnt,
                "cloud_count": len(self._models) - local_cnt,
            }

    def sync_online(self, timeout: int = 15) -> Dict[str, Any]:
        """OpenRouter + Ollama kütüphanesinden 2025-2026+ modelleri canlı senkronize eder."""
        import requests

        merged: Dict[tuple[str, str], Dict[str, Any]] = {}
        # Önce yerleşik 2025-2026 seed (zengin MoE/disk/uncensored metadatası korunur)
        for seed in OFFLINE_SEED_CATALOG:
            key = (seed["provider"].lower(), seed["model_id"].lower())
            merged[key] = dict(seed)

        openrouter_added = 0
        ollama_added = 0
        warnings: List[str] = []
        headers = {"User-Agent": "OmniAgent-IDE-Catalog/1.0"}

        # 1. OpenRouter API (2025+ filtresi)
        try:
            r = requests.get(OPENROUTER_MODELS_URL, headers=headers, timeout=timeout)
            r.raise_for_status()
            or_models = parse_openrouter_models(r.json(), min_ts=MIN_RELEASE_TS)
            for item in or_models:
                key = (item["provider"].lower(), item["model_id"].lower())
                merged.setdefault(key, item)
                openrouter_added += 1
        except Exception as e:
            warnings.append(f"OpenRouter senkronizasyonu başarısız: {e}")

        # 2. Ollama Library (2025+, :cloud hariç)
        try:
            r2 = requests.get(OLLAMA_LIBRARY_URL, headers=headers, timeout=timeout)
            r2.raise_for_status()
            ol_models = parse_ollama_library_html(r2.text, min_ts=MIN_RELEASE_TS)
            for item in ol_models:
                key = (item["provider"].lower(), item["model_id"].lower())
                if key not in merged:
                    merged[key] = item
                    ollama_added += 1
        except Exception as e:
            warnings.append(f"Ollama kütüphane senkronizasyonu başarısız: {e}")

        with self._lock:
            self._models = list(merged.values())
            self._synced_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._save_locked()

        return {
            "success": openrouter_added > 0 or ollama_added > 0,
            "total_count": len(self._models),
            "openrouter_count": openrouter_added,
            "ollama_added": ollama_added,
            "warnings": warnings,
            "synced_at": self._synced_at,
        }
