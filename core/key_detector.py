"""
OmniAgent_İDE - Otomatik API Anahtarı Sağlayıcı & Model Algılayıcı (core/key_detector.py)
Sürüm: 1.0
Tanım:
- Kullanıcının yapıştırdığı API anahtarını önek analizinden (`sk-or-v1-`, `gsk_`, `AIza`,
  `sk-ant-`, `xai-`, `sk-proj-`, `sk-` vb.) ve kısa zaman aşımıyla (`6 sn`) canlı `/models`
  doğrulamasından geçirerek hangi sağlayıcıya ait olduğunu otomatik algılar.
- Algılanan sağlayıcının canlı uç noktasından güncel (2025–2026+) sohbet/ajan modellerini çeker.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.catalog import MIN_RELEASE_TS
from core.model_registry import (
    DEFAULT_PROVIDER_BASE_URLS,
    DEFAULT_PROVIDER_KEY_NAMES,
    PROVIDER_LABELS,
)

# Sohbet dışı (embedding, ses, görsel üretim, moderasyon) modelleri ayıklama filtresi
_NON_CHAT_MODEL_RE = re.compile(
    r"(embed|embedding|whisper|tts|dall-e|moderation|rerank|babbage|davinci|audio-preview|transcribe|imagen|veo|aqa|text-bison)",
    re.IGNORECASE,
)

# Sağlayıcı bazlı varsayılan context pencereleri (API dönmezse kullanılır)
PROVIDER_DEFAULT_CTX: Dict[str, int] = {
    "gemini": 1048576,
    "anthropic": 200000,
    "openai": 128000,
    "xai": 131072,
    "mistral": 128000,
    "openrouter": 128000,
    "groq": 131072,
    "deepseek": 128000,
    "openai_compatible": 32768,
}


def classify_key_prefix(api_key: str) -> List[str]:
    """
    API anahtarı önekinden aday sağlayıcı listesini öncelik sırasıyla döndürür.
    Belirsiz öneklerde (örn. `sk-`) canlı doğrulama için sıralı adaylar verilir.
    """
    key = str(api_key or "").strip()
    if not key:
        return []
    if key.startswith("sk-or-v1-") or key.startswith("sk-or-"):
        return ["openrouter"]
    if key.startswith("gsk_"):
        return ["groq"]
    if key.startswith("AIza"):
        return ["gemini"]
    if key.startswith("sk-ant-"):
        return ["anthropic"]
    if key.startswith("xai-"):
        return ["xai"]
    if key.startswith("sk-proj-") or key.startswith("sk-svcacct-"):
        return ["openai"]
    if key.startswith("sk-"):
        # `sk-` hem OpenAI hem DeepSeek tarafından kullanılır -> canlı probe kesinleştirir
        return ["openai", "deepseek"]
    # Öneksiz anahtarlar (örn. Mistral veya özel OpenAI-uyumlu uç nokta)
    return ["mistral", "deepseek", "openai", "openrouter", "groq", "xai"]


def _is_chat_capable_id(model_id: str) -> bool:
    mid = str(model_id or "").strip()
    if not mid:
        return False
    return _NON_CHAT_MODEL_RE.search(mid) is None


def _parse_gemini_models(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw_list = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_list, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        raw_name = str(item.get("name", "")).strip()
        mid = raw_name.removeprefix("models/")
        if not _is_chat_capable_id(mid):
            continue
        # 2025-2026+ güncel modeller öncelikli (eski gemini-1.0 / pro-vision hariç)
        low = mid.lower()
        if any(old in low for old in ("gemini-1.0", "gemini-pro-vision", "text-bison")):
            continue
        disp = str(item.get("displayName") or mid).strip()
        try:
            ctx = int(item.get("inputTokenLimit") or 1048576)
        except (TypeError, ValueError):
            ctx = 1048576
        out.append({
            "provider": "gemini",
            "model_id": mid,
            "display_name": f"Google - {disp} ({mid})" if disp.lower() != mid.lower() else f"Google - {mid}",
            "max_ctx": max(4096, min(ctx, 2_000_000)),
            "temperature": 0.3,
            "created": 0,
        })
    out.sort(key=lambda x: ("2.5" not in x["model_id"] and "3." not in x["model_id"], x["model_id"]))
    return out


def _parse_anthropic_models(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw_list = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_list, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id", "")).strip()
        if not mid or not _is_chat_capable_id(mid):
            continue
        disp = str(item.get("display_name") or mid).strip()
        out.append({
            "provider": "anthropic",
            "model_id": mid,
            "display_name": f"Anthropic - {disp}",
            "max_ctx": 200000,
            "temperature": 0.3,
            "created": 0,
        })
    return out


def _parse_openai_style_models(
    provider: str,
    payload: Dict[str, Any],
    *,
    filter_2025_plus: bool = False,
) -> List[Dict[str, Any]]:
    raw_list = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_list, list):
        return []
    label_prefix = PROVIDER_LABELS.get(provider, provider.capitalize()).split(" (")[0]
    default_ctx = PROVIDER_DEFAULT_CTX.get(provider, 32768)
    out: List[Dict[str, Any]] = []

    for item in raw_list:
        if not isinstance(item, dict):
            continue
        try:
            mid = str(item.get("id", "")).strip()
            if not mid or not _is_chat_capable_id(mid):
                continue
            try:
                created = int(float(item.get("created") or 0))
            except (TypeError, ValueError):
                created = 0
            if filter_2025_plus and created > 0 and created < MIN_RELEASE_TS:
                continue

            raw_ctx = item.get("context_length") or item.get("context_window") or item.get("max_context_length")
            try:
                ctx = int(float(raw_ctx)) if raw_ctx else default_ctx
            except (TypeError, ValueError):
                ctx = default_ctx

            name = str(item.get("name") or mid).strip()
            disp = f"{label_prefix} - {name}" if not name.lower().startswith(label_prefix.lower()) else name
            out.append({
                "provider": provider,
                "model_id": mid,
                "display_name": disp,
                "max_ctx": max(4096, min(ctx, 2_000_000)),
                "temperature": 0.6 if any(k in mid.lower() for k in ("r1", "reasoner", "o3", "o4")) else 0.3,
                "created": created,
            })
        except Exception:
            continue

    out.sort(key=lambda x: (x.get("created", 0), x["model_id"]), reverse=True)
    return out


def fetch_provider_models(
    provider: str,
    api_key: str,
    *,
    base_url: str = "",
    timeout: float = 6.0,
) -> Dict[str, Any]:
    """Tek bir aday sağlayıcıda API anahtarını doğrular ve güncel model listesini çeker."""
    prov = str(provider or "").strip().lower()
    key = str(api_key or "").strip()
    resolved_base = (base_url.strip() or DEFAULT_PROVIDER_BASE_URLS.get(prov, "")).rstrip("/")
    key_name = DEFAULT_PROVIDER_KEY_NAMES.get(prov, "CUSTOM_API_KEY")

    try:
        if prov == "gemini":
            url = f"{resolved_base}/models"
            resp = requests.get(url, headers={"x-goog-api-key": key}, timeout=timeout)
            if resp.status_code != 200:
                return {"success": False, "provider": prov, "status_code": resp.status_code, "error": resp.text[:200]}
            models = _parse_gemini_models(resp.json())
            return {
                "success": True,
                "provider": prov,
                "provider_label": PROVIDER_LABELS.get(prov, prov),
                "base_url": "",
                "api_key_name": key_name,
                "models": models,
            }

        if prov == "anthropic":
            url = f"{resolved_base}/models"
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
            resp = requests.get(url, headers=headers, timeout=timeout)
            if resp.status_code != 200:
                return {"success": False, "provider": prov, "status_code": resp.status_code, "error": resp.text[:200]}
            models = _parse_anthropic_models(resp.json())
            return {
                "success": True,
                "provider": prov,
                "provider_label": PROVIDER_LABELS.get(prov, prov),
                "base_url": resolved_base,
                "api_key_name": key_name,
                "models": models,
            }

        if prov == "openrouter":
            # OpenRouter /models herkese açık olduğundan önce /auth/key ile anahtarı doğrula
            auth_resp = requests.get(
                f"{resolved_base}/auth/key",
                headers={"Authorization": f"Bearer {key}"},
                timeout=timeout,
            )
            if auth_resp.status_code != 200:
                return {"success": False, "provider": prov, "status_code": auth_resp.status_code, "error": auth_resp.text[:200]}
            m_resp = requests.get(
                f"{resolved_base}/models",
                headers={"Authorization": f"Bearer {key}"},
                timeout=timeout,
            )
            if m_resp.status_code != 200:
                return {"success": False, "provider": prov, "status_code": m_resp.status_code, "error": m_resp.text[:200]}
            models = _parse_openai_style_models(prov, m_resp.json(), filter_2025_plus=True)
            return {
                "success": True,
                "provider": prov,
                "provider_label": PROVIDER_LABELS.get(prov, prov),
                "base_url": resolved_base,
                "api_key_name": key_name,
                "models": models,
            }

        # OpenAI, Groq, DeepSeek, xAI, Mistral ve özel OpenAI-Uyumlu uç noktalar
        if not resolved_base:
            return {"success": False, "provider": prov, "error": "Base URL tanımlı değil."}
        url = resolved_base if resolved_base.endswith("/models") else f"{resolved_base}/models"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        resp = requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code != 200:
            return {"success": False, "provider": prov, "status_code": resp.status_code, "error": resp.text[:200]}
        models = _parse_openai_style_models(prov, resp.json(), filter_2025_plus=False)
        return {
            "success": True,
            "provider": prov,
            "provider_label": PROVIDER_LABELS.get(prov, prov),
            "base_url": resolved_base if prov == "openai_compatible" else "",
            "api_key_name": key_name,
            "models": models,
        }
    except requests.Timeout:
        return {"success": False, "provider": prov, "error": f"{prov} zaman aşımı ({timeout:.0f} sn)"}
    except Exception as exc:
        return {"success": False, "provider": prov, "error": str(exc)}


def detect_and_fetch_models(
    api_key: str,
    *,
    custom_base_url: str = "",
    timeout: float = 6.0,
) -> Dict[str, Any]:
    """
    Verilen API anahtarından sağlayıcıyı otomatik algılar (önek + canlı `/models` doğrulaması)
    ve o anahtarla erişilebilen güncel modelleri döndürür.
    """
    key = str(api_key or "").strip()
    c_url = str(custom_base_url or "").strip()

    if not key and not c_url:
        return {"success": False, "error": "Lütfen bir API anahtarı (veya yerel Base URL) girin."}

    # Özel Base URL girildiyse doğrudan o uç noktayı sorgula
    if c_url:
        target_prov = "anthropic" if "anthropic.com" in c_url.lower() else "openai_compatible"
        res = fetch_provider_models(target_prov, key, base_url=c_url, timeout=timeout)
        if res.get("success"):
            res["detection_method"] = "custom_base_url"
            return res
        return {
            "success": False,
            "error": f"Özel uç nokta doğrulanamadı ({c_url}): {res.get('error', '')}",
        }

    candidates = classify_key_prefix(key)
    errors: List[str] = []
    for prov in candidates:
        res = fetch_provider_models(prov, key, timeout=timeout)
        if res.get("success"):
            res["detection_method"] = "prefix_and_live_probe" if len(candidates) == 1 else "live_probe"
            return res
        errors.append(f"{prov}: {res.get('status_code') or res.get('error')}")

    return {
        "success": False,
        "candidates_tried": candidates,
        "error": "API anahtarı hiçbir desteklenen sağlayıcıda doğrulanamadı (" + "; ".join(errors[:4]) + ").",
    }
