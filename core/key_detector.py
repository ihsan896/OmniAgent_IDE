"""
OmniAgent_İDE - Otomatik API Anahtarı Sağlayıcı & Model Algılayıcı (core/key_detector.py)
Sürüm: 1.0
Tanım:
- Kullanıcının yapıştırdığı API anahtarını önek analizinden (`sk-or-v1-`, `gsk_`, `AIza`,
  `sk-ant-`, `xai-`, `sk-proj-`, `sk-` vb.) ve kısa zaman aşımıyla (`6 sn`) canlı `/models`
  doğrulamasından geçirerek hangi sağlayıcıya ait olduğunu otomatik algılar.
- Algılanan sağlayıcının canlı uç noktasından güncel (2025–2026+) sohbet/ajan modellerini çeker.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import re
from typing import Any, Dict, List, Optional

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


_INVISIBLE_KEY_RE = re.compile(r"[\ufeff\u200b\u200c\u200d\r\n\t]+")


def sanitize_api_key(api_key: str) -> str:
    """Strips invisible Unicode chars, whitespace, surrounding quotes, and optional 'Bearer ' prefix."""
    cleaned = _INVISIBLE_KEY_RE.sub("", str(api_key or "")).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    if cleaned.lower().startswith("bearer "):
        cleaned = cleaned[7:].strip()
    return cleaned


def classify_key_prefix(api_key: str) -> List[str]:
    """
    API anahtarı önekinden aday sağlayıcı listesini öncelik sırasıyla döndürür.
    Belirsiz öneklerde (örn. `sk-`) canlı doğrulama için sıralı adaylar verilir.
    """
    key = sanitize_api_key(api_key)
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


def _is_free_model_item(item: Dict[str, Any], model_id: str) -> bool:
    """Returns True if an OpenRouter/provider model entry is explicitly free (`:free` or 0 pricing)."""
    if str(model_id or "").strip().lower().endswith(":free"):
        return True
    pricing = item.get("pricing")
    if isinstance(pricing, dict):
        raw_p = pricing.get("prompt")
        raw_c = pricing.get("completion")
        if raw_p is not None and raw_c is not None:
            try:
                return float(raw_p) == 0.0 and float(raw_c) == 0.0
            except (TypeError, ValueError):
                return False
    return False


def _infer_provider_tier(provider: str, base_url: str = "") -> str:
    """Best-effort tier classification ('free' | 'paid' | 'local') for non-OpenRouter providers."""
    prov = str(provider or "").strip().lower()
    if prov == "ollama":
        return "local"
    if prov == "openai_compatible":
        low_url = str(base_url or "").strip().lower()
        if any(h in low_url for h in ("127.0.0.1", "localhost", "0.0.0.0")):
            return "local"
        return "paid"
    if prov in ("gemini", "groq"):
        return "free"
    return "paid"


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
            "supports_system_instruction": not mid.lower().startswith("gemma"),
            "created": 0,
        })
    out.sort(
        key=lambda x: (
            1 if x["model_id"].lower().startswith("gemma") else 0,
            0 if ("2.5" in x["model_id"] or "3." in x["model_id"]) else 1,
            x["model_id"],
        )
    )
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
            is_free = (
                _is_free_model_item(item, mid)
                if provider == "openrouter"
                else (provider == "groq")
            )
            try:
                created = int(float(item.get("created") or 0))
            except (TypeError, ValueError):
                created = 0
            if filter_2025_plus and not is_free and created > 0 and created < MIN_RELEASE_TS:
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
                "is_free": bool(is_free),
                "tier": "free" if is_free else "paid",
            })
        except Exception:
            continue

    out.sort(key=lambda x: (x.get("created", 0), x["model_id"]), reverse=True)
    return out


def _ensure_openrouter_free_router(models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Prepends canonical `openrouter/free` (Auto Free Router) at index 0 without duplicates."""
    existing_ctx = 131072
    filtered: List[Dict[str, Any]] = []
    for item in models:
        if str(item.get("model_id", "")).strip().lower() == "openrouter/free":
            try:
                existing_ctx = max(4096, int(item.get("max_ctx") or 131072))
            except (TypeError, ValueError):
                existing_ctx = 131072
            continue
        filtered.append(item)

    auto_free_entry: Dict[str, Any] = {
        "provider": "openrouter",
        "model_id": "openrouter/free",
        "display_name": "OpenRouter - Auto Free Router (openrouter/free)",
        "max_ctx": existing_ctx,
        "temperature": 0.3,
        "created": 0,
        "is_free": True,
        "tier": "free",
        "default_selected": True,
    }
    return [auto_free_entry, *filtered]


def _gemini_fallback_models() -> List[Dict[str, Any]]:
    return [
        {
            "provider": "gemini",
            "model_id": "gemini-2.5-flash",
            "display_name": "Google - gemini-2.5-flash",
            "max_ctx": 1048576,
            "temperature": 0.3,
            "supports_system_instruction": True,
            "created": 0,
        },
        {
            "provider": "gemini",
            "model_id": "gemini-2.5-pro",
            "display_name": "Google - gemini-2.5-pro",
            "max_ctx": 1048576,
            "temperature": 0.3,
            "supports_system_instruction": True,
            "created": 0,
        },
        {
            "provider": "gemini",
            "model_id": "gemini-2.0-flash",
            "display_name": "Google - gemini-2.0-flash",
            "max_ctx": 1048576,
            "temperature": 0.3,
            "supports_system_instruction": True,
            "created": 0,
        },
    ]


def fetch_provider_models(
    provider: str,
    api_key: str,
    *,
    base_url: str = "",
    timeout: float = 6.0,
) -> Dict[str, Any]:
    """Tek bir aday sağlayıcıda API anahtarını doğrular ve güncel model listesini çeker."""
    prov = str(provider or "").strip().lower()
    key = sanitize_api_key(api_key)
    resolved_base = (base_url.strip() or DEFAULT_PROVIDER_BASE_URLS.get(prov, "")).rstrip("/")
    key_name = DEFAULT_PROVIDER_KEY_NAMES.get(prov, "CUSTOM_API_KEY")

    try:
        if prov == "gemini":
            url = f"{resolved_base}/models"
            all_models: List[Dict[str, Any]] = []
            page_token: Optional[str] = None
            for _ in range(10):
                params: Dict[str, Any] = {"pageSize": 100}
                if page_token:
                    params["pageToken"] = page_token
                resp = requests.get(
                    url,
                    headers={"x-goog-api-key": key},
                    params=params,
                    timeout=timeout,
                )
                if resp.status_code == 403 and not all_models:
                    # Restricted AI Studio key: /models may return 403 while generateContent works
                    probe_url = f"{resolved_base}/models/gemini-2.5-flash:generateContent"
                    probe_resp = requests.post(
                        probe_url,
                        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                        json={
                            "contents": [{"role": "user", "parts": [{"text": "ping"}]}],
                            "generationConfig": {"maxOutputTokens": 4},
                        },
                        timeout=min(timeout, 4.0),
                    )
                    if probe_resp.status_code in (200, 429):
                        fb_models = _gemini_fallback_models()
                        for m in fb_models:
                            m["is_free"] = True
                            m["tier"] = "free"
                        return {
                            "success": True,
                            "provider": prov,
                            "provider_label": PROVIDER_LABELS.get(prov, prov),
                            "base_url": "",
                            "api_key_name": key_name,
                            "tier": "free",
                            "detection_method": "generate_content_fallback",
                            "models": fb_models,
                            "all_models": list(fb_models),
                        }
                    return {"success": False, "provider": prov, "status_code": resp.status_code, "error": resp.text[:200]}
                if resp.status_code != 200:
                    return {"success": False, "provider": prov, "status_code": resp.status_code, "error": resp.text[:200]}
                payload = resp.json()
                batch = payload.get("models") if isinstance(payload, dict) else None
                if isinstance(batch, list):
                    all_models.extend(batch)
                page_token = str(payload.get("nextPageToken") or "").strip() if isinstance(payload, dict) else ""
                if not page_token:
                    break
            models = _parse_gemini_models({"models": all_models})
            for m in models:
                m["is_free"] = True
                m["tier"] = "free"
            return {
                "success": True,
                "provider": prov,
                "provider_label": PROVIDER_LABELS.get(prov, prov),
                "base_url": "",
                "api_key_name": key_name,
                "tier": "free",
                "models": models,
                "all_models": list(models),
            }

        if prov == "anthropic":
            url = f"{resolved_base}/models"
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
            resp = requests.get(url, headers=headers, timeout=timeout)
            if resp.status_code != 200:
                return {"success": False, "provider": prov, "status_code": resp.status_code, "error": resp.text[:200]}
            models = _parse_anthropic_models(resp.json())
            tier = _infer_provider_tier(prov, resolved_base)
            for m in models:
                m["is_free"] = False
                m["tier"] = tier
            return {
                "success": True,
                "provider": prov,
                "provider_label": PROVIDER_LABELS.get(prov, prov),
                "base_url": resolved_base,
                "api_key_name": key_name,
                "tier": tier,
                "models": models,
                "all_models": list(models),
            }

        if prov == "openrouter":
            # OpenRouter /models is public; validate key & inspect tier/credit via /auth/key first
            auth_resp = requests.get(
                f"{resolved_base}/auth/key",
                headers={"Authorization": f"Bearer {key}"},
                timeout=timeout,
            )
            if auth_resp.status_code != 200:
                return {"success": False, "provider": prov, "status_code": auth_resp.status_code, "error": auth_resp.text[:200]}
            auth_payload = auth_resp.json() if hasattr(auth_resp, "json") else {}
            auth_data = auth_payload.get("data") if isinstance(auth_payload, dict) and isinstance(auth_payload.get("data"), dict) else {}
            is_free_tier = auth_data.get("is_free_tier")
            limit = auth_data.get("limit")
            limit_remaining = auth_data.get("limit_remaining")
            usage = auth_data.get("usage")

            def _to_float(val: Any) -> Optional[float]:
                if val is None or isinstance(val, bool):
                    return None
                try:
                    return float(val)
                except (TypeError, ValueError):
                    return None

            rem_f = _to_float(limit_remaining)
            lim_f = _to_float(limit)
            use_f = _to_float(usage)
            if (
                is_free_tier is True
                or (rem_f is not None and rem_f <= 0.0)
                or (lim_f is not None and use_f is not None and lim_f <= use_f)
            ):
                or_tier = "free"
            else:
                or_tier = "paid"

            m_resp = requests.get(
                f"{resolved_base}/models",
                headers={"Authorization": f"Bearer {key}"},
                timeout=timeout,
            )
            if m_resp.status_code != 200:
                return {"success": False, "provider": prov, "status_code": m_resp.status_code, "error": m_resp.text[:200]}
            all_or_models = _ensure_openrouter_free_router(
                _parse_openai_style_models(prov, m_resp.json(), filter_2025_plus=True)
            )
            free_or_models = [m for m in all_or_models if m.get("is_free")]
            return {
                "success": True,
                "provider": prov,
                "provider_label": PROVIDER_LABELS.get(prov, prov),
                "base_url": resolved_base,
                "api_key_name": key_name,
                "tier": or_tier,
                "tier_info": {
                    "is_free_tier": is_free_tier,
                    "limit": limit,
                    "limit_remaining": limit_remaining,
                    "usage": usage,
                },
                "models": free_or_models if or_tier == "free" else all_or_models,
                "all_models": all_or_models,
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
        tier = _infer_provider_tier(prov, resolved_base)
        for m in models:
            m["is_free"] = (tier == "free")
            m["tier"] = tier
        return {
            "success": True,
            "provider": prov,
            "provider_label": PROVIDER_LABELS.get(prov, prov),
            "base_url": resolved_base if prov == "openai_compatible" else "",
            "api_key_name": key_name,
            "tier": tier,
            "models": models,
            "all_models": list(models),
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
    key = sanitize_api_key(api_key)
    c_url = str(custom_base_url or "").strip()

    if not key and not c_url:
        return {"success": False, "error": "Please enter an API key (or custom Base URL)."}

    # Özel Base URL girildiyse doğrudan o uç noktayı sorgula
    if c_url:
        target_prov = "anthropic" if "anthropic.com" in c_url.lower() else "openai_compatible"
        res = fetch_provider_models(target_prov, key, base_url=c_url, timeout=timeout)
        if res.get("success"):
            res["detection_method"] = "custom_base_url"
            return res
        return {
            "success": False,
            "error": f"Custom endpoint could not be verified ({c_url}): {res.get('error', '')}",
        }

    candidates = classify_key_prefix(key)
    if len(candidates) == 1:
        prov = candidates[0]
        res = fetch_provider_models(prov, key, timeout=timeout)
        if res.get("success"):
            res.setdefault("detection_method", "prefix_and_live_probe")
            return res
        return {
            "success": False,
            "candidates_tried": candidates,
            "error": f"API key verification failed ({prov}: {res.get('status_code') or res.get('error')}).",
        }

    # Ambiguous/unknown prefixes: probe all candidates concurrently with short timeout
    probe_timeout = min(float(timeout), 3.5)
    results_by_prov: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max(1, len(candidates))) as pool:
        future_map = {
            pool.submit(fetch_provider_models, prov, key, timeout=probe_timeout): prov
            for prov in candidates
        }
        for fut in as_completed(future_map):
            prov = future_map[fut]
            try:
                results_by_prov[prov] = fut.result()
            except Exception as exc:
                results_by_prov[prov] = {"success": False, "provider": prov, "error": str(exc)}

    errors: List[str] = []
    for prov in candidates:
        res = results_by_prov.get(prov) or {"success": False, "error": "no response"}
        if res.get("success"):
            res.setdefault("detection_method", "parallel_live_probe")
            return res
        errors.append(f"{prov}: {res.get('status_code') or res.get('error')}")

    return {
        "success": False,
        "candidates_tried": candidates,
        "error": "API key could not be verified on any supported provider (" + "; ".join(errors[:6]) + ").",
    }
