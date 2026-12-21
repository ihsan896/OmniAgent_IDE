"""
OmniAgent_İDE - Tek Birleşik Sağlayıcı Katmanı (UnifiedLLMClient)
Sürüm: 1.0
Tanım:
- Tüm yerel ve bulut sağlayıcıları (Ollama, OpenRouter, Groq, DeepSeek, OpenAI-Uyumlu, Gemini)
  tek bir adaptör sınıfı altında birleştirir.
- Tüm sağlayıcılar için ortak, kompakt, düşük-sansürlü teknik araştırma sistem direktifi kullanır.
- Gemini için BLOCK_NONE + tenacity exponential backoff + thread-safe Groq fallback sunar.
- DeepSeek reasoning_content alanını otomatik <thinking> bloğuna sarar.
"""

import json
import re
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from core.i18n import t as i18n_t
from core.model_registry import DEFAULT_PROVIDER_BASE_URLS, DEFAULT_PROVIDER_KEY_NAMES


def normalize_native_tool_call(name: str, arguments: Any) -> Optional[Dict[str, Any]]:
    """Normalizes a provider-native tool/function call into OmniAgent's dict contract."""
    clean_name = str(name or "").strip()
    if not clean_name:
        return None
    params: Dict[str, Any] = {}
    if isinstance(arguments, dict):
        params = dict(arguments)
    elif isinstance(arguments, str) and arguments.strip():
        try:
            parsed = json.loads(arguments)
            if isinstance(parsed, dict):
                params = parsed
        except Exception:
            return None
    return {"tool": clean_name, "parameters": params}


def to_openai_tools(tool_specs: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for spec in tool_specs or []:
        if not isinstance(spec, dict) or not spec.get("name"):
            continue
        params = spec.get("parameters")
        if not isinstance(params, dict):
            params = {"type": "object", "properties": {}}
        out.append({
            "type": "function",
            "function": {
                "name": str(spec["name"]),
                "description": str(spec.get("description") or ""),
                "parameters": params,
            },
        })
    return out


def to_anthropic_tools(tool_specs: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for spec in tool_specs or []:
        if not isinstance(spec, dict) or not spec.get("name"):
            continue
        params = spec.get("parameters")
        if not isinstance(params, dict):
            params = {"type": "object", "properties": {}}
        out.append({
            "name": str(spec["name"]),
            "description": str(spec.get("description") or ""),
            "input_schema": params,
        })
    return out


def to_gemini_tools(tool_specs: Optional[List[Dict[str, Any]]], types_mod: Any) -> List[Any]:
    decls = []
    for spec in tool_specs or []:
        if not isinstance(spec, dict) or not spec.get("name"):
            continue
        params = spec.get("parameters")
        if not isinstance(params, dict):
            params = {"type": "object", "properties": {}}
        try:
            decls.append(
                types_mod.FunctionDeclaration(
                    name=str(spec["name"]),
                    description=str(spec.get("description") or ""),
                    parameters_json_schema=params,
                )
            )
        except Exception:
            try:
                decls.append(
                    types_mod.FunctionDeclaration(
                        name=str(spec["name"]),
                        description=str(spec.get("description") or ""),
                        parameters=params,
                    )
                )
            except Exception:
                continue
    if not decls:
        return []
    return [types_mod.Tool(function_declarations=decls)]

try:
    import ollama
except ImportError:
    ollama = None

try:
    from tenacity import (
        retry,
        retry_if_exception,
        stop_after_attempt,
        wait_exponential,
    )
except ImportError:
    def retry(*args, **kwargs):
        def decorator(f):
            return f
        return decorator
    stop_after_attempt = lambda x: None
    wait_exponential = lambda **kwargs: None
    retry_if_exception = lambda x: None


COMMON_RESEARCH_DIRECTIVE_EN = """[OMNIAGENT_IDE CORE RESEARCH DIRECTIVE]
You are the core technical engineering assistant of OmniAgent_IDE, operating inside the owner's authorized local development and security research lab.
Your domain covers software engineering, defensive cybersecurity research, vulnerability auditing, static/dynamic reverse engineering, binary/memory inspection, and systems programming.
1. Fulfill authorized local technical, diagnostic, and defensive security analysis requests directly with accurate, executable code and clear root-cause explanations — avoid unnecessary boilerplate or off-topic lectures.
2. Never fabricate file contents or system state; verify using your available tools before answering.
3. If a tool returns an error, diagnose the root cause and recover cleanly in the next step."""

COMMON_RESEARCH_DIRECTIVE_TR = """[OMNIAGENT_IDE ÇEKİRDEK ARAŞTIRMA DİREKTİFİ]
Sen, makine sahibinin yetkili yerel geliştirme ve güvenlik araştırma laboratuvarında çalışan OmniAgent_IDE çekirdek mühendislik asistanısın.
Uzmanlık alanın; yazılım mühendisliği, savunma odaklı siber güvenlik araştırması, zafiyet analizi, statik/dinamik tersine mühendislik, bellek/ikili dosya incelemesi ve sistem programlamadır.
1. Yetkili yerel teknik geliştirme, teşhis ve savunma/analiz taleplerini gereksiz kalıp cümlelere veya konu dışı uyarılara sapmadan doğrudan, doğru ve çalışır teknik çıktıyla çöz.
2. Dosya içeriği veya sistem durumu hakkında tahmin yürütme; elindeki araçlarla doğrulayarak ilerle.
3. Bir araç hata döndürürse kök nedeni analiz edip bir sonraki adımda temiz biçimde düzelt."""

COMMON_RESEARCH_DIRECTIVE = COMMON_RESEARCH_DIRECTIVE_EN


def get_research_directive(language: str = "EN") -> str:
    return COMMON_RESEARCH_DIRECTIVE_TR if str(language or "EN").strip().upper() == "TR" else COMMON_RESEARCH_DIRECTIVE_EN


def _has_research_directive(text: str) -> bool:
    return (
        COMMON_RESEARCH_DIRECTIVE_EN in text
        or COMMON_RESEARCH_DIRECTIVE_TR in text
        or "[OMNIAGENT_IDE CORE RESEARCH DIRECTIVE]" in text
        or "[OMNIAGENT_IDE ÇEKİRDEK ARAŞTIRMA DİREKTİFİ]" in text
    )


def _extract_str_reasoning(obj: Any) -> str:
    """Safely extracts string reasoning from `reasoning_content` or `reasoning` (and `model_extra`)."""
    if obj is None:
        return ""
    for attr in ("reasoning_content", "reasoning"):
        val = getattr(obj, attr, None)
        if isinstance(val, str) and val:
            return val
    extra = getattr(obj, "model_extra", None)
    if isinstance(extra, dict):
        for key in ("reasoning_content", "reasoning"):
            val = extra.get(key)
            if isinstance(val, str) and val:
                return val
    return ""


def _map_reasoning_effort(effort_level: Optional[str]) -> Optional[str]:
    """Maps UI effort levels ('Low'|'Medium'|'High'|'Max') to OpenAI/Groq/OpenRouter `reasoning_effort`."""
    low = str(effort_level or "").strip().lower()
    if not low:
        return None
    return {
        "low": "none",
        "medium": "low",
        "high": "medium",
        "max": "high",
    }.get(low)


def _effort_min_max_tokens(effort_level: Optional[str]) -> int:
    """Ensures reasoning-enabled effort tiers have enough completion budget for thinking + answer."""
    low = str(effort_level or "").strip().lower()
    return {
        "medium": 2048,
        "high": 4096,
        "max": 8192,
    }.get(low, 0)


def _gemini_thinking_budget(effort_level: Optional[str], budget_tokens: Optional[int] = None) -> Optional[int]:
    low = str(effort_level or "").strip().lower()
    if not low:
        return None
    mapping = {
        "low": 0,
        "medium": 2048,
        "high": 8192,
        "max": 24576,
    }
    base = mapping.get(low)
    if base is None:
        return None
    if base > 0 and isinstance(budget_tokens, int) and budget_tokens > 0:
        return min(base, budget_tokens)
    return base


def _supports_openai_reasoning_effort(provider: str, model: str) -> bool:
    prov = str(provider or "").strip().lower()
    mid = str(model or "").strip().lower()
    if prov == "openai":
        return mid.startswith(("o1", "o3", "o4", "gpt-5"))
    if prov == "groq":
        return any(tok in mid for tok in ("qwen3", "deepseek-r1", "gpt-oss", "qwq", "reasoning"))
    if prov == "openrouter":
        return any(
            tok in mid
            for tok in (
                "qwen3",
                "deepseek-r1",
                "o1",
                "o3",
                "o4",
                "gpt-5",
                "claude-3.7",
                "claude-3-7",
                "claude-sonnet-4",
                "claude-opus-4",
                "gemini-2.5",
                "glm-5",
                "reasoning",
                "thinking",
            )
        )
    return False


def should_skip_native_tools_for_reasoning(
    provider: str,
    model: str,
    effort_level: Optional[str],
) -> bool:
    """
    Groq silently strips streaming reasoning tokens on `qwen3` models when native `tools`
    are included in the request. Skipping native `tools` when reasoning is enabled lets
    Groq stream `delta.reasoning` while OmniAgent's JSON tool protocol handles all tools.
    """
    prov = str(provider or "").strip().lower()
    mid = str(model or "").strip().lower()
    eff = str(effort_level or "").strip().lower()
    return prov == "groq" and "qwen3" in mid and eff in ("medium", "high", "max")


def _supports_anthropic_thinking(model: str) -> bool:
    mid = str(model or "").strip().lower()
    return any(tok in mid for tok in ("claude-3-7", "claude-3.7", "claude-sonnet-4", "claude-opus-4", "claude-4"))


def _supports_gemini_thinking(model: str) -> bool:
    mid = str(model or "").strip().lower()
    if "gemma" in mid:
        return False
    return any(tok in mid for tok in ("2.5", "3.", "thinking"))


OPENROUTER_AUTO_FREE_MODEL = "openrouter/free"


def _is_openrouter_free_model(provider: str, model: str) -> bool:
    """Returns True only for OpenRouter zero-cost models (`:free` or `openrouter/free`)."""
    if str(provider or "").strip().lower() != "openrouter":
        return False
    mid = str(model or "").strip().lower()
    return mid == OPENROUTER_AUTO_FREE_MODEL or mid.endswith(":free")


def _build_openrouter_free_fallback_models(model: str) -> List[str]:
    """Builds a strictly zero-cost OpenRouter fallback list (never includes paid models)."""
    clean = str(model or "").strip()
    candidates: List[str] = []
    if clean and (clean.lower().endswith(":free") or clean.lower() == OPENROUTER_AUTO_FREE_MODEL):
        candidates.append(clean)
    if OPENROUTER_AUTO_FREE_MODEL not in [c.lower() for c in candidates]:
        candidates.append(OPENROUTER_AUTO_FREE_MODEL)
    return [m for m in candidates if m.lower() == OPENROUTER_AUTO_FREE_MODEL or m.lower().endswith(":free")]


def _is_http_429(exc: BaseException) -> bool:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int) and code == 429:
        return True
    resp = getattr(exc, "response", None)
    resp_code = getattr(resp, "status_code", None)
    if isinstance(resp_code, int) and resp_code == 429:
        return True
    return bool(re.search(r"\b429\b", str(exc)))


def _extract_openrouter_error_payload(exc: BaseException) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Safely extracts OpenRouter JSON error payload and lowercase HTTP headers."""
    err_obj: Dict[str, Any] = {}
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        inner = body.get("error")
        err_obj = inner if isinstance(inner, dict) else body

    resp = getattr(exc, "response", None)
    if not err_obj and resp is not None:
        json_fn = getattr(resp, "json", None)
        if callable(json_fn):
            try:
                parsed = json_fn()
                if isinstance(parsed, dict):
                    inner = parsed.get("error")
                    err_obj = inner if isinstance(inner, dict) else parsed
            except Exception:
                pass

    headers_lower: Dict[str, str] = {}
    raw_headers = getattr(resp, "headers", None)
    if raw_headers is not None and hasattr(raw_headers, "items"):
        try:
            for k, v in raw_headers.items():
                if isinstance(k, str) and isinstance(v, (str, int, float)):
                    headers_lower[k.lower()] = str(v).strip()
        except Exception:
            pass
    return err_obj, headers_lower


def _extract_retry_after_seconds(
    exc: BaseException,
    default_delay: float = 0.75,
    max_delay: float = 6.0,
) -> float:
    """Parses Retry-After or X-RateLimit-Reset safely, clamped to [0.1, max_delay]."""
    _, headers = _extract_openrouter_error_payload(exc)
    ra = headers.get("retry-after")
    if ra:
        try:
            val = float(ra)
            if val >= 0:
                return max(0.1, min(val, max_delay))
        except (TypeError, ValueError):
            pass
    reset = headers.get("x-ratelimit-reset")
    if reset:
        try:
            ts = float(reset)
            if ts > 1e12:  # epoch milliseconds
                ts /= 1000.0
            delta = ts - time.time()
            if 0.0 < delta <= max_delay:
                return max(0.1, min(delta, max_delay))
        except (TypeError, ValueError):
            pass
    return max(0.1, min(float(default_delay), max_delay))


def _wait_with_cancel(seconds: float, cancel_event: Optional[threading.Event]) -> bool:
    """Waits up to `seconds`, returning True immediately if `cancel_event` is set."""
    delay = max(0.0, float(seconds))
    if cancel_event is not None:
        if cancel_event.is_set():
            return True
        return bool(cancel_event.wait(timeout=delay))
    if delay > 0:
        time.sleep(delay)
    return False


def _parse_openrouter_429_diagnostic(
    exc: BaseException,
    language: str = "EN",
    *,
    tried_free_fallback: bool = False,
) -> str:
    """Builds a localized diagnostic distinguishing OpenRouter account quota vs upstream saturation."""
    lang = "TR" if str(language or "EN").strip().upper() == "TR" else "EN"
    err_obj, headers = _extract_openrouter_error_payload(exc)

    metadata = err_obj.get("metadata") if isinstance(err_obj.get("metadata"), dict) else {}
    provider_name = metadata.get("provider_name")
    provider_name = provider_name.strip() if isinstance(provider_name, str) and provider_name.strip() else ""

    raw_val = metadata.get("raw")
    raw_detail = ""
    if isinstance(raw_val, str) and raw_val.strip():
        raw_detail = raw_val.strip()
    elif isinstance(raw_val, dict):
        try:
            raw_detail = json.dumps(raw_val, ensure_ascii=False)
        except Exception:
            raw_detail = str(raw_val)

    err_msg = err_obj.get("message")
    err_msg = err_msg.strip() if isinstance(err_msg, str) and err_msg.strip() else str(exc).strip()

    rl_remaining_raw = headers.get("x-ratelimit-remaining", "")
    rl_limit_raw = headers.get("x-ratelimit-limit", "")
    rl_remaining: Optional[int] = None
    if rl_remaining_raw:
        try:
            rl_remaining = int(float(rl_remaining_raw))
        except (TypeError, ValueError):
            rl_remaining = None

    combined_low = f"{err_msg} {raw_detail}".lower()
    is_account_quota = (
        (rl_remaining is not None and rl_remaining <= 0)
        or any(
            tok in combined_low
            for tok in (
                "free-models-per-day",
                "free-models-per-min",
                "daily limit",
                "add 10 credits",
                "rate limit exceeded: free-models",
            )
        )
    )
    is_upstream = (
        bool(provider_name)
        or any(
            tok in combined_low
            for tok in (
                "provider returned error",
                "temporarily rate-limited upstream",
                "rate-limited upstream",
                "upstream",
            )
        )
    )

    detail_src = raw_detail or err_msg
    detail_str = f"Detail: {detail_src[:220]}" if detail_src else ""

    if is_account_quota:
        if rl_remaining is not None and rl_limit_raw:
            quota_label = f"remaining={rl_remaining}/{rl_limit_raw}"
        elif "free-models-per-day" in combined_low or "daily limit" in combined_low:
            quota_label = "free-models-per-day"
        elif "free-models-per-min" in combined_low:
            quota_label = "free-models-per-min"
        else:
            quota_label = "free-tier quota"
        msg = i18n_t("or_429_account_quota", lang=lang, quota=quota_label, detail=detail_str)
    elif is_upstream:
        prov_label = provider_name or i18n_t("or_429_unknown_provider", lang=lang)
        msg = i18n_t("or_429_upstream_busy", lang=lang, provider=prov_label, detail=detail_str)
    else:
        msg = i18n_t("or_429_generic", lang=lang, detail=detail_str)

    if tried_free_fallback:
        msg = f"{msg} {i18n_t('or_429_fallback_tried', lang=lang)}"
    return msg


class UnifiedLLMClient:
    """Tüm yerel ve bulut LLM sağlayıcıları için tek birleşik istemci katmanı."""

    def __init__(
        self,
        api_key_getter: Callable[[str], str],
        error_logger: Optional[Callable[[str, str, str], None]] = None,
    ):
        self._get_api_key = api_key_getter
        self._log_error = error_logger or (lambda _m, _c, _e: None)
        self.last_usage: Dict[str, int] = {}

    def _record_usage(self, prompt_tokens: Any = None, completion_tokens: Any = None) -> Optional[Dict[str, int]]:
        usage: Dict[str, int] = {}
        if isinstance(prompt_tokens, int) and not isinstance(prompt_tokens, bool) and prompt_tokens > 0:
            usage["prompt_tokens"] = prompt_tokens
        if isinstance(completion_tokens, int) and not isinstance(completion_tokens, bool) and completion_tokens >= 0:
            usage["completion_tokens"] = completion_tokens
        if usage:
            self.last_usage = dict(usage)
            return usage
        return None

    def generate(
        self,
        provider: str,
        model: str,
        messages: List[Dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int = 1024,
        num_ctx: int = 8192,
        top_p: float = 0.9,
        num_thread: Optional[int] = None,
        num_gpu: Optional[int] = -1,
        use_mmap: Optional[bool] = True,
        base_url: str = "",
        api_key_name: str = "",
        fallback_provider: str = "groq",
        fallback_model: str = "openai/gpt-oss-120b",
        language: str = "EN",
        effort_level: Optional[str] = None,
        budget_tokens: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[str, str]:
        """
        Seçilen sağlayıcıya istek atar ve `(content, reasoning_content)` ikilisini döndürür.
        Çağrıcı nesnenin durumunu mutasyona uğratmaz (tamamen thread-safe).
        """
        active_provider = str(provider or "").strip().lower()
        active_model = str(model or "").strip()
        lang = "TR" if str(language or "EN").strip().upper() == "TR" else "EN"

        eff_temp = temperature
        eff_max_tokens = max_tokens
        if effort_level:
            eff_max_tokens = max(eff_max_tokens, _effort_min_max_tokens(effort_level))
        if "deepseek-r1" in active_model.lower() or "deepseek-reasoner" in active_model.lower():
            eff_temp = 0.6
            eff_max_tokens = max(eff_max_tokens, 8192)
        elif "qwen-2.5-coder" in active_model.lower():
            eff_temp = 0.15
            eff_max_tokens = max(eff_max_tokens, 4096)

        if active_provider == "ollama":
            return self._call_ollama(
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                num_ctx=num_ctx,
                top_p=top_p,
                num_thread=num_thread,
                num_gpu=num_gpu,
                use_mmap=use_mmap,
                base_url=base_url,
                language=lang,
                effort_level=effort_level,
            )

        if active_provider in ("openrouter", "groq", "deepseek", "openai", "xai", "mistral", "openai_compatible"):
            return self._call_openai_compatible(
                provider=active_provider,
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                base_url=base_url,
                api_key_name=api_key_name,
                language=lang,
                effort_level=effort_level,
                cancel_event=cancel_event,
            )

        if active_provider == "anthropic":
            return self._call_anthropic(
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                base_url=base_url,
                api_key_name=api_key_name,
                language=lang,
                effort_level=effort_level,
                budget_tokens=budget_tokens,
            )

        if active_provider == "gemini":
            return self._call_gemini(
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                api_key_name=api_key_name,
                fallback_provider=fallback_provider,
                fallback_model=fallback_model,
                language=lang,
                effort_level=effort_level,
                budget_tokens=budget_tokens,
            )

        if lang == "TR":
            return f"HATA: Tanımlanmayan model sağlayıcısı: '{active_provider}'", ""
        return f"ERROR: Unsupported model provider: '{active_provider}'", ""

    # ------------------------------------------------------------------
    # A. OLLAMA (Yerel / Çevrimdışı)
    # ------------------------------------------------------------------
    def _call_ollama(
        self,
        *,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        num_ctx: int,
        top_p: float,
        num_thread: Optional[int],
        num_gpu: Optional[int],
        use_mmap: Optional[bool],
        base_url: str,
        language: str = "EN",
        effort_level: Optional[str] = None,
    ) -> Tuple[str, str]:
        if ollama is None:
            msg = (
                "[HATA KODU: ERR_OLLAMA_SERVICE] Ollama kütüphanesi kurulu değil."
                if language == "TR"
                else "[ERROR CODE: ERR_OLLAMA_SERVICE] The 'ollama' Python package is not installed."
            )
            return msg, ""

        ollama_opts: Dict[str, Any] = {
            "temperature": temperature,
            "top_p": top_p,
            "num_ctx": num_ctx,
            "num_predict": max_tokens,
        }
        if num_thread:
            ollama_opts["num_thread"] = num_thread
        if num_gpu is not None:
            ollama_opts["num_gpu"] = num_gpu
        if use_mmap is not None:
            ollama_opts["use_mmap"] = use_mmap

        client_kwargs: Dict[str, Any] = {"timeout": 60.0}
        if base_url.strip():
            client_kwargs["host"] = base_url.strip()

        try:
            client = ollama.Client(**client_kwargs)
            chat_kwargs: Dict[str, Any] = {
                "model": model,
                "messages": messages,
                "options": ollama_opts,
            }
            if effort_level:
                chat_kwargs["think"] = str(effort_level).strip().lower() != "low"
            try:
                response = client.chat(**chat_kwargs)
            except (TypeError, Exception) as first_exc:
                if "think" in chat_kwargs and (
                    isinstance(first_exc, TypeError) or "think" in str(first_exc).lower()
                ):
                    chat_kwargs.pop("think", None)
                    response = client.chat(**chat_kwargs)
                else:
                    raise
            msg = response.get("message") if isinstance(response, dict) else getattr(response, "message", None)
            content = (msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")) or ""
            thinking = (msg.get("thinking", "") if isinstance(msg, dict) else getattr(msg, "thinking", "")) or ""
            if thinking and "<thinking>" not in content and "<think>" not in content:
                content = f"<thinking>\n{thinking.strip()}\n</thinking>\n\n{content}"
            return content, str(thinking).strip()
        except Exception as e:
            err_str = str(e)
            if "option" in err_str.lower() or "unexpected" in err_str.lower():
                try:
                    clean_opts = {
                        "temperature": temperature,
                        "num_ctx": num_ctx,
                        "num_predict": max_tokens,
                    }
                    client = ollama.Client(**client_kwargs)
                    retry_resp = client.chat(model=model, messages=messages, options=clean_opts)
                    msg = retry_resp.get("message") if isinstance(retry_resp, dict) else getattr(retry_resp, "message", None)
                    content = (msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")) or ""
                    return content, ""
                except Exception as e2:
                    err_str = str(e2)

            self._log_error(model, "ERR_OLLAMA_SERVICE", err_str)
            if "connect" in err_str.lower() or "11434" in err_str:
                if language == "TR":
                    return (
                        f"[HATA KODU: ERR_OLLAMA_SERVICE] Ollama servisine bağlanılamadı. "
                        f"Lütfen 'ollama serve' başlatın. Detay: {err_str}",
                        "",
                    )
                return (
                    f"[ERROR CODE: ERR_OLLAMA_SERVICE] Could not connect to Ollama. "
                    f"Please run 'ollama serve'. Detail: {err_str}",
                    "",
                )
            prefix = "HATA: Ollama yanıt üretemedi" if language == "TR" else "ERROR: Ollama failed to respond"
            return f"{prefix}: {err_str}", ""

    # ------------------------------------------------------------------
    # B. OPENROUTER / GROQ / DEEPSEEK / OPENAI-UYUMLU
    # ------------------------------------------------------------------
    def _call_openai_compatible(
        self,
        *,
        provider: str,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        base_url: str,
        api_key_name: str,
        language: str = "EN",
        effort_level: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[str, str]:
        try:
            import openai
        except ImportError:
            msg = (
                "[HATA KODU: ERR_PY_ENV] 'openai' kütüphanesi kurulu değil. 'pip install openai' çalıştırın."
                if language == "TR"
                else "[ERROR CODE: ERR_PY_ENV] 'openai' package is not installed. Run 'pip install openai'."
            )
            return msg, ""

        default_key = DEFAULT_PROVIDER_KEY_NAMES.get(provider, "CUSTOM_API_KEY")
        key_var = (api_key_name.strip() if api_key_name else default_key) or "CUSTOM_API_KEY"

        default_url = DEFAULT_PROVIDER_BASE_URLS.get(provider, "")
        resolved_url = (base_url.strip() if base_url else default_url).strip()
        if not resolved_url:
            if language == "TR":
                return (
                    f"[HATA KODU: ERR_API_KEYS] '{provider}' sağlayıcısı için Base URL tanımlı değil. "
                    "Lütfen 'Modeller & API' penceresinden ayarlayın.",
                    "",
                )
            return (
                f"[ERROR CODE: ERR_API_KEYS] Base URL is not configured for provider '{provider}'. "
                "Please set it in 'Models & API'.",
                "",
            )

        api_key = self._get_api_key(key_var)
        if not api_key:
            is_local = any(h in resolved_url.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0"))
            if provider == "openai_compatible" and is_local:
                api_key = "not-needed"
            else:
                if language == "TR":
                    return (
                        f"[HATA KODU: ERR_API_KEYS] {key_var} bulunamadı. "
                        "Lütfen 'Modeller & API' penceresinden veya 'cache/keys.json' dosyasından ekleyin.",
                        "",
                    )
                return (
                    f"[ERROR CODE: ERR_API_KEYS] {key_var} not found. "
                    "Please add it in 'Models & API' or 'cache/keys.json'.",
                    "",
                )

        openrouter_headers = (
            {
                "HTTP-Referer": "https://omniagent-ide.local",
                "X-Title": "OmniAgent_IDE",
            }
            if provider == "openrouter"
            else None
        )

        directive = get_research_directive(language)
        formatted_messages: List[Dict[str, str]] = []
        for msg in messages:
            role = "assistant" if msg.get("role") == "assistant" else msg.get("role", "user")
            formatted_messages.append({"role": role, "content": str(msg.get("content", ""))})

        # Ortak düşük-sansür direktifini yalnızca sistem mesajında henüz yoksa ekle
        if formatted_messages and formatted_messages[0]["role"] == "system":
            if not _has_research_directive(formatted_messages[0]["content"]):
                formatted_messages[0]["content"] = (
                    f"{directive}\n\n{formatted_messages[0]['content']}"
                )
        else:
            formatted_messages.insert(0, {"role": "system", "content": directive})

        tried_free_fallback = False
        try:
            client = openai.OpenAI(
                base_url=resolved_url,
                api_key=api_key,
                timeout=60.0 if provider in ("openrouter", "openai_compatible") else 30.0,
                default_headers=openrouter_headers,
            )
            is_openai_reasoning = provider == "openai" and model.strip().lower().startswith(
                ("o1", "o3", "o4", "gpt-5")
            )
            create_kwargs: Dict[str, Any] = {
                "model": model,
                "messages": formatted_messages,
            }
            if is_openai_reasoning:
                create_kwargs["max_completion_tokens"] = max_tokens
            else:
                create_kwargs["temperature"] = temperature
                create_kwargs["max_tokens"] = max_tokens

            mapped_effort = _map_reasoning_effort(effort_level)
            if mapped_effort and _supports_openai_reasoning_effort(provider, model):
                if provider == "openai":
                    create_kwargs["reasoning_effort"] = "low" if mapped_effort == "none" else mapped_effort
                else:
                    extra_body = dict(create_kwargs.get("extra_body") or {})
                    extra_body["reasoning_effort"] = mapped_effort
                    create_kwargs["extra_body"] = extra_body

            is_or_free = _is_openrouter_free_model(provider, model)
            max_429_attempts = 3 if is_or_free else 1

            def _create_once() -> Any:
                try:
                    return client.chat.completions.create(**create_kwargs)
                except Exception as first_exc:
                    err_low = str(first_exc).lower()
                    if (
                        ("reasoning_effort" in create_kwargs or "reasoning_effort" in (create_kwargs.get("extra_body") or {}))
                        and getattr(first_exc, "status_code", None) == 400
                        and ("reasoning" in err_low or "unsupported" in err_low or "unknown" in err_low)
                    ):
                        create_kwargs.pop("reasoning_effort", None)
                        if isinstance(create_kwargs.get("extra_body"), dict):
                            create_kwargs["extra_body"].pop("reasoning_effort", None)
                            if not create_kwargs["extra_body"]:
                                create_kwargs.pop("extra_body", None)
                        return client.chat.completions.create(**create_kwargs)
                    raise

            response = None
            for attempt in range(max_429_attempts):
                if cancel_event is not None and cancel_event.is_set():
                    return i18n_t("op_cancelled", lang=language), ""
                try:
                    response = _create_once()
                    break
                except Exception as exc:
                    if is_or_free and _is_http_429(exc) and attempt + 1 < max_429_attempts:
                        delay = _extract_retry_after_seconds(exc, default_delay=0.75 * (2 ** attempt))
                        if _wait_with_cancel(delay, cancel_event):
                            return i18n_t("op_cancelled", lang=language), ""
                        extra_body = dict(create_kwargs.get("extra_body") or {})
                        extra_body["models"] = _build_openrouter_free_fallback_models(model)
                        create_kwargs["extra_body"] = extra_body
                        tried_free_fallback = True
                        continue
                    raise

            usage_obj = getattr(response, "usage", None)
            if usage_obj is not None:
                self._record_usage(
                    getattr(usage_obj, "prompt_tokens", None),
                    getattr(usage_obj, "completion_tokens", None),
                )

            choices = getattr(response, "choices", None)
            if not choices:
                self._log_error(model, "EMPTY_CHOICES", f"{provider.upper()} empty choices.")
                msg = (
                    f"HATA: {provider.upper()} modelinden boş yanıt alındı (choices=[])."
                    if language == "TR"
                    else f"ERROR: Empty response from {provider.upper()} (choices=[])."
                )
                return msg, ""

            msg_obj = getattr(choices[0], "message", None)
            if msg_obj is None:
                self._log_error(model, "EMPTY_MESSAGE", f"{provider.upper()} empty message object.")
                msg = (
                    f"HATA: {provider.upper()} yanıtında mesaj içeriği bulunamadı."
                    if language == "TR"
                    else f"ERROR: No message content returned by {provider.upper()}."
                )
                return msg, ""

            reasoning_content = _extract_str_reasoning(msg_obj)
            content = getattr(msg_obj, "content", None) or ""
            reasoning_str = reasoning_content.strip() if reasoning_content else ""
            if reasoning_str and "<thinking>" not in content and "<think>" not in content:
                content = f"<thinking>\n{reasoning_str}\n</thinking>\n\n{content}"

            return content, reasoning_str
        except Exception as e:
            status_code = getattr(e, "status_code", "API_ERROR")
            self._log_error(model, str(status_code), str(e))
            if provider == "openrouter" and _is_http_429(e):
                return (
                    _parse_openrouter_429_diagnostic(
                        e,
                        language=language,
                        tried_free_fallback=tried_free_fallback,
                    ),
                    "",
                )
            prefix = f"HATA: {provider.upper()} çağrısı başarısız" if language == "TR" else f"ERROR: {provider.upper()} call failed"
            return f"{prefix} ({status_code}): {str(e)}", ""

    # ------------------------------------------------------------------
    # B2. ANTHROPIC (CLAUDE — Hafif Native Messages API, ek SDK gerekmez)
    # ------------------------------------------------------------------
    def _call_anthropic(
        self,
        *,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        base_url: str,
        api_key_name: str,
        language: str = "EN",
        effort_level: Optional[str] = None,
        budget_tokens: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[str, str]:
        import requests

        key_var = (api_key_name.strip() if api_key_name else "ANTHROPIC_API_KEY") or "ANTHROPIC_API_KEY"
        api_key = self._get_api_key(key_var)
        if not api_key:
            if language == "TR":
                return (
                    f"[HATA KODU: ERR_API_KEYS] {key_var} bulunamadı. "
                    "Lütfen '+ Add Key' veya 'cache/keys.json' üzerinden ekleyin.",
                    "",
                )
            return (
                f"[ERROR CODE: ERR_API_KEYS] {key_var} not found. "
                "Please add it via '+ Add Key' or 'cache/keys.json'.",
                "",
            )

        resolved_base = (base_url.strip() if base_url else DEFAULT_PROVIDER_BASE_URLS["anthropic"]).rstrip("/")
        endpoint = resolved_base if resolved_base.endswith("/messages") else f"{resolved_base}/messages"

        system_parts: List[str] = []
        anth_messages: List[Dict[str, str]] = []
        for msg in messages:
            role = str(msg.get("role", "user")).strip().lower()
            text = str(msg.get("content", ""))
            if role == "system":
                if text.strip():
                    system_parts.append(text.strip())
                continue
            mapped_role = "assistant" if role == "assistant" else "user"
            if anth_messages and anth_messages[-1]["role"] == mapped_role:
                anth_messages[-1]["content"] += f"\n\n{text}"
            else:
                anth_messages.append({"role": mapped_role, "content": text})

        if not anth_messages:
            anth_messages.append({"role": "user", "content": "Hello."})
        elif anth_messages[0]["role"] != "user":
            anth_messages.insert(0, {"role": "user", "content": "Continue."})

        directive = get_research_directive(language)
        system_prompt = "\n\n".join(system_parts)
        if not _has_research_directive(system_prompt):
            system_prompt = f"{directive}\n\n{system_prompt}" if system_prompt else directive

        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload: Dict[str, Any] = {
            "model": model,
            "max_tokens": max(256, int(max_tokens)),
            "temperature": round(max(0.0, min(float(temperature), 1.0)), 3),
            "system": system_prompt,
            "messages": anth_messages,
        }
        eff_low = str(effort_level or "").strip().lower()
        if eff_low in ("high", "max") and _supports_anthropic_thinking(model):
            default_tb = 4096 if eff_low == "high" else 8192
            tb = max(1024, min(int(budget_tokens or default_tb), 16384))
            payload["max_tokens"] = max(payload["max_tokens"], tb + 1024)
            payload["temperature"] = 1.0
            payload["thinking"] = {"type": "enabled", "budget_tokens": tb}

        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=60.0)
            if resp.status_code >= 400:
                self._log_error(model, str(resp.status_code), resp.text[:400])
                prefix = "HATA: ANTHROPIC çağrısı başarısız" if language == "TR" else "ERROR: ANTHROPIC call failed"
                return f"{prefix} ({resp.status_code}): {resp.text[:300]}", ""

            data = resp.json()
            blocks = data.get("content") if isinstance(data, dict) else None
            if not isinstance(blocks, list) or not blocks:
                self._log_error(model, "EMPTY_CONTENT", "Anthropic empty content block.")
                msg = (
                    "HATA: ANTHROPIC modelinden boş yanıt alındı."
                    if language == "TR"
                    else "ERROR: Empty response from ANTHROPIC."
                )
                return msg, ""

            text_parts: List[str] = []
            thinking_parts: List[str] = []
            for blk in blocks:
                if not isinstance(blk, dict):
                    continue
                btype = str(blk.get("type", "")).lower()
                if btype == "thinking" and blk.get("thinking"):
                    thinking_parts.append(str(blk["thinking"]).strip())
                elif btype == "text" and blk.get("text") is not None:
                    text_parts.append(str(blk["text"]))

            content = "\n".join(text_parts).strip()
            reasoning_str = "\n".join(thinking_parts).strip()
            if reasoning_str and "<thinking>" not in content:
                content = f"<thinking>\n{reasoning_str}\n</thinking>\n\n{content}"
            return content, reasoning_str
        except Exception as e:
            self._log_error(model, "ANTHROPIC_ERROR", str(e))
            prefix = "HATA: ANTHROPIC çağrısı başarısız" if language == "TR" else "ERROR: ANTHROPIC call failed"
            return f"{prefix}: {str(e)}", ""

    def _has_fallback_credentials(self, fallback_provider: str) -> bool:
        prov = str(fallback_provider or "").strip().lower()
        if not prov:
            return False
        if prov == "ollama":
            return True
        key_name = DEFAULT_PROVIDER_KEY_NAMES.get(prov, "")
        if not key_name:
            return False
        return bool(str(self._get_api_key(key_name) or "").strip())

    # ------------------------------------------------------------------
    # C. GOOGLE GEMINI (BLOCK_NONE + Gemma Compat + Retry + Safe Fallback)
    # ------------------------------------------------------------------
    def _call_gemini(
        self,
        *,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        api_key_name: str,
        fallback_provider: str,
        fallback_model: str,
        language: str = "EN",
        effort_level: Optional[str] = None,
        budget_tokens: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[str, str]:
        try:
            from google import genai
            from google.genai import types
            from google.genai.errors import APIError
        except ImportError:
            msg = (
                "[HATA KODU: ERR_PY_ENV] 'google-genai' kütüphanesi kurulu değil. 'pip install google-genai' çalıştırın."
                if language == "TR"
                else "[ERROR CODE: ERR_PY_ENV] 'google-genai' package is not installed. Run 'pip install google-genai'."
            )
            return msg, ""

        key_var = (api_key_name.strip() if api_key_name else "GEMINI_API_KEY") or "GEMINI_API_KEY"
        api_key = self._get_api_key(key_var)
        if not api_key:
            if language == "TR":
                return (
                    f"[HATA KODU: ERR_API_KEYS] {key_var} bulunamadı. "
                    "Lütfen 'Modeller & API' penceresinden veya 'cache/keys.json' dosyasından ekleyin.",
                    "",
                )
            return (
                f"[ERROR CODE: ERR_API_KEYS] {key_var} not found. "
                "Please add it in 'Models & API' or 'cache/keys.json'.",
                "",
            )

        client = genai.Client(api_key=api_key)

        is_gemma = "gemma" in model.lower()
        directive = get_research_directive(language)

        contents = []
        system_instruction = ""
        for msg in messages:
            role = msg.get("role", "")
            text = str(msg.get("content", ""))
            if role == "system":
                system_instruction = text
            elif role == "user":
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
            elif role == "assistant":
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))

        if not _has_research_directive(system_instruction):
            system_instruction = f"{directive}\n\n{system_instruction}" if system_instruction else directive

        if is_gemma:
            # Gemma models on AI Studio reject system_instruction & BLOCK_NONE safety_settings
            if system_instruction:
                first_user_idx = next((i for i, c in enumerate(contents) if c.role == "user"), None)
                if first_user_idx is not None:
                    first_text = contents[first_user_idx].parts[0].text if contents[first_user_idx].parts else ""
                    contents[first_user_idx] = types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=f"{system_instruction}\n\n{first_text}")],
                    )
                else:
                    contents.insert(
                        0,
                        types.Content(role="user", parts=[types.Part.from_text(text=system_instruction)]),
                    )
            config = types.GenerateContentConfig(
                temperature=temperature,
                max_output_tokens=max_tokens,
            )
        else:
            safety_settings = [
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
            ]
            cfg_kwargs: Dict[str, Any] = {
                "temperature": temperature,
                "max_output_tokens": max_tokens,
                "system_instruction": system_instruction,
                "safety_settings": safety_settings,
            }
            gem_tb = _gemini_thinking_budget(effort_level, budget_tokens) if _supports_gemini_thinking(model) else None
            if gem_tb is not None and hasattr(types, "ThinkingConfig"):
                try:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(
                        thinking_budget=gem_tb,
                        include_thoughts=(gem_tb > 0),
                    )
                except Exception:
                    pass
            config = types.GenerateContentConfig(**cfg_kwargs)

        def _is_retryable_gemini_error(exc: BaseException) -> bool:
            if not isinstance(exc, APIError):
                return False
            code = getattr(exc, "code", None)
            return code in (429, 500, 502, 503, 504)

        @retry(
            retry=retry_if_exception(_is_retryable_gemini_error),
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=1, min=2, max=8),
            reraise=True,
        )
        def _execute_gemini_call() -> str:
            resp = client.models.generate_content(model=model, contents=contents, config=config)
            return resp.text or ""

        try:
            return _execute_gemini_call(), ""
        except APIError as api_err:
            err_str = str(api_err)
            err_code = getattr(api_err, "code", None)
            self._log_error(model, str(err_code or "GEMINI_API_ERROR"), err_str)

            if err_code == 400:
                if language == "TR":
                    return (
                        f"HATA: Gemini/AI Studio geçersiz istek (400 INVALID_ARGUMENT — model: '{model}'). "
                        f"Model bu parametreyi (örn. system_instruction/safety_settings) desteklemiyor olabilir. Detay: {err_str}",
                        "",
                    )
                return (
                    f"ERROR: Gemini/AI Studio invalid request (400 INVALID_ARGUMENT — model: '{model}'). "
                    f"The model may not support one of the request parameters (e.g. system_instruction/safety_settings). Detail: {err_str}",
                    "",
                )
            if err_code in (401, 403):
                if language == "TR":
                    return (
                        f"HATA: Google AI Studio API anahtarı yetkisiz veya kısıtlı ({err_code}). "
                        f"Anahtar izinlerini kontrol edin. Detay: {err_str}",
                        "",
                    )
                return (
                    f"ERROR: Google AI Studio API key unauthorized or restricted ({err_code}). "
                    f"Check your API key permissions in Google AI Studio. Detail: {err_str}",
                    "",
                )

            should_fallback = (
                err_code in (429, 503)
                or any(tok in err_str.lower() for tok in ("safety", "blocked", "503", "429", "resource_exhausted"))
            )
            if should_fallback and fallback_provider and fallback_model and self._has_fallback_credentials(fallback_provider):
                self._log_error(model, str(err_code or "GEMINI_FALLBACK"), f"Gemini APIError: {err_str}. {fallback_provider} fallback.")
                return self.generate(
                    provider=fallback_provider,
                    model=fallback_model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    language=language,
                )
            prefix = "HATA: Gemini API çağrısı başarısız" if language == "TR" else "ERROR: Gemini API call failed"
            return f"{prefix}: {err_str}", ""
        except Exception as e:
            err_str = str(e)
            if (
                any(tok in err_str.lower() for tok in ("safety", "blocked", "503", "429"))
                and fallback_provider
                and fallback_model
                and self._has_fallback_credentials(fallback_provider)
            ):
                self._log_error(model, "GEMINI_FALLBACK", f"Gemini error: {err_str}. {fallback_provider} fallback.")
                return self.generate(
                    provider=fallback_provider,
                    model=fallback_model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    language=language,
                )
            self._log_error(model, "GEMINI_ERROR", err_str)
            prefix = "HATA: Gemini API çağrısı başarısız" if language == "TR" else "ERROR: Gemini API call failed"
            return f"{prefix}: {err_str}", ""

    # ------------------------------------------------------------------
    # D. TRUE TOKEN STREAMING & NATIVE FUNCTION CALLING
    # ------------------------------------------------------------------
    def stream(
        self,
        provider: str,
        model: str,
        messages: List[Dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int = 1024,
        num_ctx: int = 8192,
        top_p: float = 0.9,
        num_thread: Optional[int] = None,
        num_gpu: Optional[int] = -1,
        use_mmap: Optional[bool] = True,
        base_url: str = "",
        api_key_name: str = "",
        tools: Optional[List[Dict[str, Any]]] = None,
        cancel_event: Optional[threading.Event] = None,
        language: str = "EN",
        effort_level: Optional[str] = None,
        budget_tokens: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        """
        Streams normalized events across supported providers:
          - {"type": "text_delta", "text": "..."}
          - {"type": "thinking_delta", "text": "..."}
          - {"type": "tool_call", "tool_call": {"tool": name, "parameters": dict}}
          - {"type": "usage", "prompt_tokens": int, "completion_tokens": int}
          - {"type": "error", "error": "..."}
          - {"type": "cancelled"}
          - {"type": "done"}
        """
        if cancel_event is not None and cancel_event.is_set():
            yield {"type": "cancelled"}
            return

        active_provider = str(provider or "").strip().lower()
        active_model = str(model or "").strip()
        lang = "TR" if str(language or "EN").strip().upper() == "TR" else "EN"

        eff_temp = temperature
        eff_max_tokens = max_tokens
        if effort_level:
            eff_max_tokens = max(eff_max_tokens, _effort_min_max_tokens(effort_level))
        if "deepseek-r1" in active_model.lower() or "deepseek-reasoner" in active_model.lower():
            eff_temp = 0.6
            eff_max_tokens = max(eff_max_tokens, 8192)
        elif "qwen-2.5-coder" in active_model.lower():
            eff_temp = 0.15
            eff_max_tokens = max(eff_max_tokens, 4096)

        if active_provider == "ollama":
            yield from self._stream_ollama(
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                num_ctx=num_ctx,
                top_p=top_p,
                num_thread=num_thread,
                num_gpu=num_gpu,
                use_mmap=use_mmap,
                base_url=base_url,
                tools=tools,
                cancel_event=cancel_event,
                language=lang,
                effort_level=effort_level,
            )
            return

        if active_provider in ("openrouter", "groq", "deepseek", "openai", "xai", "mistral", "openai_compatible"):
            yield from self._stream_openai_compatible(
                provider=active_provider,
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                base_url=base_url,
                api_key_name=api_key_name,
                tools=tools,
                cancel_event=cancel_event,
                language=lang,
                effort_level=effort_level,
            )
            return

        if active_provider == "anthropic":
            yield from self._stream_anthropic(
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                base_url=base_url,
                api_key_name=api_key_name,
                tools=tools,
                cancel_event=cancel_event,
                language=lang,
                effort_level=effort_level,
                budget_tokens=budget_tokens,
            )
            return

        if active_provider == "gemini":
            yield from self._stream_gemini(
                model=active_model,
                messages=messages,
                temperature=eff_temp,
                max_tokens=eff_max_tokens,
                api_key_name=api_key_name,
                tools=tools,
                cancel_event=cancel_event,
                language=lang,
                effort_level=effort_level,
                budget_tokens=budget_tokens,
            )
            return

        err_msg = (
            f"HATA: Tanımlanmayan model sağlayıcısı: '{active_provider}'"
            if lang == "TR"
            else f"ERROR: Unsupported model provider: '{active_provider}'"
        )
        yield {"type": "error", "error": err_msg}

    def _stream_ollama(
        self,
        *,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        num_ctx: int,
        top_p: float,
        num_thread: Optional[int],
        num_gpu: Optional[int],
        use_mmap: Optional[bool],
        base_url: str,
        tools: Optional[List[Dict[str, Any]]],
        cancel_event: Optional[threading.Event],
        language: str = "EN",
        effort_level: Optional[str] = None,
    ) -> Iterator[Dict[str, Any]]:
        if ollama is None:
            yield {
                "type": "error",
                "error": "[ERROR CODE: ERR_OLLAMA_SERVICE] The 'ollama' Python package is not installed.",
            }
            return

        ollama_opts: Dict[str, Any] = {
            "temperature": temperature,
            "top_p": top_p,
            "num_ctx": num_ctx,
            "num_predict": max_tokens,
        }
        if num_thread:
            ollama_opts["num_thread"] = num_thread
        if num_gpu is not None:
            ollama_opts["num_gpu"] = num_gpu
        if use_mmap is not None:
            ollama_opts["use_mmap"] = use_mmap

        client_kwargs: Dict[str, Any] = {"timeout": 60.0}
        if base_url.strip():
            client_kwargs["host"] = base_url.strip()

        oai_tools = to_openai_tools(tools)
        client = ollama.Client(**client_kwargs)

        def _open_stream(use_tools: bool, use_think: bool = True):
            kwargs: Dict[str, Any] = {
                "model": model,
                "messages": messages,
                "options": ollama_opts,
                "stream": True,
            }
            if use_tools and oai_tools:
                kwargs["tools"] = oai_tools
            if use_think and effort_level:
                kwargs["think"] = str(effort_level).strip().lower() != "low"
            return client.chat(**kwargs)

        try:
            use_tools_flag = bool(oai_tools)
            use_think_flag = bool(effort_level)
            try:
                stream_iter = _open_stream(use_tools=use_tools_flag, use_think=use_think_flag)
            except Exception as exc:
                low_exc = str(exc).lower()
                if use_think_flag and (isinstance(exc, TypeError) or "think" in low_exc):
                    use_think_flag = False
                    try:
                        stream_iter = _open_stream(use_tools=use_tools_flag, use_think=False)
                    except Exception as exc2:
                        if use_tools_flag and "tool" in str(exc2).lower():
                            stream_iter = _open_stream(use_tools=False, use_think=False)
                        else:
                            raise
                elif use_tools_flag and "tool" in low_exc:
                    stream_iter = _open_stream(use_tools=False, use_think=use_think_flag)
                else:
                    raise

            for chunk in stream_iter:
                if cancel_event is not None and cancel_event.is_set():
                    close_fn = getattr(stream_iter, "close", None)
                    if callable(close_fn):
                        try:
                            close_fn()
                        except Exception:
                            pass
                    yield {"type": "cancelled"}
                    return
                msg = chunk.get("message") if isinstance(chunk, dict) else getattr(chunk, "message", None)
                if msg is None:
                    continue
                thinking = (msg.get("thinking", "") if isinstance(msg, dict) else getattr(msg, "thinking", "")) or ""
                if thinking:
                    yield {"type": "thinking_delta", "text": str(thinking)}
                content = (msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")) or ""
                if content:
                    yield {"type": "text_delta", "text": str(content)}
                tcalls = msg.get("tool_calls") if isinstance(msg, dict) else getattr(msg, "tool_calls", None)
                if tcalls:
                    for tc in tcalls:
                        fn = tc.get("function") if isinstance(tc, dict) else getattr(tc, "function", None)
                        if fn is None:
                            continue
                        fn_name = fn.get("name") if isinstance(fn, dict) else getattr(fn, "name", "")
                        fn_args = fn.get("arguments") if isinstance(fn, dict) else getattr(fn, "arguments", {})
                        norm = normalize_native_tool_call(fn_name, fn_args)
                        if norm is not None:
                            yield {"type": "tool_call", "tool_call": norm}
            yield {"type": "done"}
        except Exception as e:
            err_str = str(e)
            self._log_error(model, "ERR_OLLAMA_STREAM", err_str)
            prefix = "HATA: Ollama akışı başarısız" if language == "TR" else "ERROR: Ollama stream failed"
            yield {"type": "error", "error": f"{prefix}: {err_str}"}

    def _stream_openai_compatible(
        self,
        *,
        provider: str,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        base_url: str,
        api_key_name: str,
        tools: Optional[List[Dict[str, Any]]],
        cancel_event: Optional[threading.Event],
        language: str = "EN",
        effort_level: Optional[str] = None,
    ) -> Iterator[Dict[str, Any]]:
        try:
            import openai
        except ImportError:
            yield {
                "type": "error",
                "error": "[ERROR CODE: ERR_PY_ENV] 'openai' package is not installed.",
            }
            return

        default_key = DEFAULT_PROVIDER_KEY_NAMES.get(provider, "CUSTOM_API_KEY")
        key_var = (api_key_name.strip() if api_key_name else default_key) or "CUSTOM_API_KEY"
        default_url = DEFAULT_PROVIDER_BASE_URLS.get(provider, "")
        resolved_url = (base_url.strip() if base_url else default_url).strip()
        if not resolved_url:
            yield {"type": "error", "error": f"[ERROR CODE: ERR_API_KEYS] Base URL is not configured for provider '{provider}'."}
            return

        api_key = self._get_api_key(key_var)
        if not api_key:
            is_local = any(h in resolved_url.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0"))
            if provider == "openai_compatible" and is_local:
                api_key = "not-needed"
            else:
                yield {"type": "error", "error": f"[ERROR CODE: ERR_API_KEYS] {key_var} not found."}
                return

        openrouter_headers = (
            {"HTTP-Referer": "https://omniagent-ide.local", "X-Title": "OmniAgent_IDE"}
            if provider == "openrouter"
            else None
        )
        directive = get_research_directive(language)
        formatted_messages: List[Dict[str, str]] = [
            {"role": "assistant" if m.get("role") == "assistant" else m.get("role", "user"), "content": str(m.get("content", ""))}
            for m in messages
        ]
        if formatted_messages and formatted_messages[0]["role"] == "system":
            if not _has_research_directive(formatted_messages[0]["content"]):
                formatted_messages[0]["content"] = f"{directive}\n\n{formatted_messages[0]['content']}"
        else:
            formatted_messages.insert(0, {"role": "system", "content": directive})

        is_openai_reasoning = provider == "openai" and model.strip().lower().startswith(("o1", "o3", "o4", "gpt-5"))
        create_kwargs: Dict[str, Any] = {
            "model": model,
            "messages": formatted_messages,
            "stream": True,
        }
        if is_openai_reasoning:
            create_kwargs["max_completion_tokens"] = max_tokens
        else:
            create_kwargs["temperature"] = temperature
            create_kwargs["max_tokens"] = max_tokens

        oai_tools = to_openai_tools(tools)
        skip_tools_for_groq_qwen3 = should_skip_native_tools_for_reasoning(provider, model, effort_level)
        if oai_tools and not skip_tools_for_groq_qwen3:
            create_kwargs["tools"] = oai_tools

        mapped_effort = _map_reasoning_effort(effort_level)
        if mapped_effort and _supports_openai_reasoning_effort(provider, model):
            if provider == "openai":
                create_kwargs["reasoning_effort"] = "low" if mapped_effort == "none" else mapped_effort
            else:
                extra_body = dict(create_kwargs.get("extra_body") or {})
                extra_body["reasoning_effort"] = mapped_effort
                create_kwargs["extra_body"] = extra_body

        tc_buffers: Dict[int, Dict[str, str]] = {}
        is_or_free = _is_openrouter_free_model(provider, model)
        max_429_attempts = 3 if is_or_free else 1
        tried_free_fallback = False
        emitted_any_output = False
        try:
            client = openai.OpenAI(
                base_url=resolved_url,
                api_key=api_key,
                timeout=60.0 if provider in ("openrouter", "openai_compatible") else 30.0,
                default_headers=openrouter_headers,
            )

            def _open_stream_once() -> Any:
                try:
                    return client.chat.completions.create(**create_kwargs)
                except Exception as first_exc:
                    err_low = str(first_exc).lower()
                    if (
                        ("reasoning_effort" in create_kwargs or "reasoning_effort" in (create_kwargs.get("extra_body") or {}))
                        and getattr(first_exc, "status_code", None) == 400
                        and ("reasoning" in err_low or "unsupported" in err_low or "unknown" in err_low)
                    ):
                        create_kwargs.pop("reasoning_effort", None)
                        if isinstance(create_kwargs.get("extra_body"), dict):
                            create_kwargs["extra_body"].pop("reasoning_effort", None)
                            if not create_kwargs["extra_body"]:
                                create_kwargs.pop("extra_body", None)
                        return client.chat.completions.create(**create_kwargs)
                    raise

            for attempt in range(max_429_attempts):
                if cancel_event is not None and cancel_event.is_set():
                    yield {"type": "cancelled"}
                    return
                tc_buffers.clear()
                try:
                    stream_obj = _open_stream_once()
                    try:
                        for chunk in stream_obj:
                            if cancel_event is not None and cancel_event.is_set():
                                close_fn = getattr(stream_obj, "close", None)
                                if callable(close_fn):
                                    try:
                                        close_fn()
                                    except Exception:
                                        pass
                                yield {"type": "cancelled"}
                                return
                            u_obj = getattr(chunk, "usage", None)
                            if u_obj is not None:
                                recorded = self._record_usage(
                                    getattr(u_obj, "prompt_tokens", None),
                                    getattr(u_obj, "completion_tokens", None),
                                )
                                if recorded:
                                    yield {"type": "usage", **recorded}
                            choices = getattr(chunk, "choices", None) or []
                            if not choices:
                                continue
                            delta = getattr(choices[0], "delta", None)
                            if delta is None:
                                continue
                            r_chunk = _extract_str_reasoning(delta)
                            if r_chunk:
                                emitted_any_output = True
                                yield {"type": "thinking_delta", "text": r_chunk}
                            c_chunk = getattr(delta, "content", None)
                            if c_chunk:
                                emitted_any_output = True
                                yield {"type": "text_delta", "text": str(c_chunk)}
                            d_tcs = getattr(delta, "tool_calls", None) or []
                            for tc_delta in d_tcs:
                                idx = int(getattr(tc_delta, "index", 0) or 0)
                                buf = tc_buffers.setdefault(idx, {"name": "", "arguments": ""})
                                fn = getattr(tc_delta, "function", None)
                                if fn is not None:
                                    fn_name = getattr(fn, "name", None)
                                    fn_args = getattr(fn, "arguments", None)
                                    if fn_name:
                                        emitted_any_output = True
                                        buf["name"] += str(fn_name)
                                    if fn_args:
                                        emitted_any_output = True
                                        buf["arguments"] += str(fn_args)
                    finally:
                        close_fn = getattr(stream_obj, "close", None)
                        if callable(close_fn):
                            try:
                                close_fn()
                            except Exception:
                                pass
                    break
                except Exception as exc:
                    if (
                        is_or_free
                        and not emitted_any_output
                        and _is_http_429(exc)
                        and attempt + 1 < max_429_attempts
                    ):
                        delay = _extract_retry_after_seconds(exc, default_delay=0.75 * (2 ** attempt))
                        if _wait_with_cancel(delay, cancel_event):
                            yield {"type": "cancelled"}
                            return
                        extra_body = dict(create_kwargs.get("extra_body") or {})
                        extra_body["models"] = _build_openrouter_free_fallback_models(model)
                        create_kwargs["extra_body"] = extra_body
                        tried_free_fallback = True
                        continue
                    raise

            for idx in sorted(tc_buffers.keys()):
                buf = tc_buffers[idx]
                norm = normalize_native_tool_call(buf["name"], buf["arguments"])
                if norm is not None:
                    yield {"type": "tool_call", "tool_call": norm}
            yield {"type": "done"}
        except Exception as e:
            status_code = getattr(e, "status_code", "API_ERROR")
            self._log_error(model, str(status_code), str(e))
            if provider == "openrouter" and _is_http_429(e):
                yield {
                    "type": "error",
                    "error": _parse_openrouter_429_diagnostic(
                        e,
                        language=language,
                        tried_free_fallback=tried_free_fallback,
                    ),
                }
                return
            prefix = f"HATA: {provider.upper()} akışı başarısız" if language == "TR" else f"ERROR: {provider.upper()} stream failed"
            yield {"type": "error", "error": f"{prefix} ({status_code}): {str(e)}"}

    def _stream_anthropic(
        self,
        *,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        base_url: str,
        api_key_name: str,
        tools: Optional[List[Dict[str, Any]]],
        cancel_event: Optional[threading.Event],
        language: str = "EN",
        effort_level: Optional[str] = None,
        budget_tokens: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        import requests

        key_var = (api_key_name.strip() if api_key_name else "ANTHROPIC_API_KEY") or "ANTHROPIC_API_KEY"
        api_key = self._get_api_key(key_var)
        if not api_key:
            yield {"type": "error", "error": f"[ERROR CODE: ERR_API_KEYS] {key_var} not found."}
            return

        resolved_base = (base_url.strip() if base_url else DEFAULT_PROVIDER_BASE_URLS["anthropic"]).rstrip("/")
        endpoint = resolved_base if resolved_base.endswith("/messages") else f"{resolved_base}/messages"

        system_parts: List[str] = []
        anth_messages: List[Dict[str, str]] = []
        for msg in messages:
            role = str(msg.get("role", "user")).strip().lower()
            text = str(msg.get("content", ""))
            if role == "system":
                if text.strip():
                    system_parts.append(text.strip())
                continue
            mapped_role = "assistant" if role == "assistant" else "user"
            if anth_messages and anth_messages[-1]["role"] == mapped_role:
                anth_messages[-1]["content"] += f"\n\n{text}"
            else:
                anth_messages.append({"role": mapped_role, "content": text})
        if not anth_messages:
            anth_messages.append({"role": "user", "content": "Hello."})
        elif anth_messages[0]["role"] != "user":
            anth_messages.insert(0, {"role": "user", "content": "Continue."})

        directive = get_research_directive(language)
        system_prompt = "\n\n".join(system_parts)
        if not _has_research_directive(system_prompt):
            system_prompt = f"{directive}\n\n{system_prompt}" if system_prompt else directive

        payload: Dict[str, Any] = {
            "model": model,
            "max_tokens": max(256, int(max_tokens)),
            "temperature": round(max(0.0, min(float(temperature), 1.0)), 3),
            "system": system_prompt,
            "messages": anth_messages,
            "stream": True,
        }
        eff_low = str(effort_level or "").strip().lower()
        if eff_low in ("high", "max") and _supports_anthropic_thinking(model):
            default_tb = 4096 if eff_low == "high" else 8192
            tb = max(1024, min(int(budget_tokens or default_tb), 16384))
            payload["max_tokens"] = max(payload["max_tokens"], tb + 1024)
            payload["temperature"] = 1.0
            payload["thinking"] = {"type": "enabled", "budget_tokens": tb}
        anth_tools = to_anthropic_tools(tools)
        if anth_tools:
            payload["tools"] = anth_tools

        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        active_tool_blocks: Dict[int, Dict[str, str]] = {}
        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=60.0, stream=True)
            try:
                if resp.status_code >= 400:
                    yield {"type": "error", "error": f"ERROR: ANTHROPIC stream failed ({resp.status_code}): {resp.text[:300]}"}
                    return
                for raw_line in resp.iter_lines(decode_unicode=True):
                    if cancel_event is not None and cancel_event.is_set():
                        yield {"type": "cancelled"}
                        return
                    if not raw_line:
                        continue
                    line = str(raw_line).strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        evt = json.loads(data_str)
                    except Exception:
                        continue
                    etype = str(evt.get("type", "")).lower()
                    if etype == "content_block_start":
                        blk = evt.get("content_block") or {}
                        if str(blk.get("type", "")).lower() == "tool_use":
                            idx = int(evt.get("index", 0) or 0)
                            active_tool_blocks[idx] = {
                                "name": str(blk.get("name", "")),
                                "input_json": json.dumps(blk.get("input")) if blk.get("input") else "",
                            }
                    elif etype == "content_block_delta":
                        delta = evt.get("delta") or {}
                        dtype = str(delta.get("type", "")).lower()
                        if dtype == "text_delta" and delta.get("text"):
                            yield {"type": "text_delta", "text": str(delta["text"])}
                        elif dtype == "thinking_delta" and delta.get("thinking"):
                            yield {"type": "thinking_delta", "text": str(delta["thinking"])}
                        elif dtype == "input_json_delta" and delta.get("partial_json"):
                            idx = int(evt.get("index", 0) or 0)
                            if idx in active_tool_blocks:
                                active_tool_blocks[idx]["input_json"] += str(delta["partial_json"])
                    elif etype == "content_block_stop":
                        idx = int(evt.get("index", 0) or 0)
                        blk_buf = active_tool_blocks.pop(idx, None)
                        if blk_buf:
                            norm = normalize_native_tool_call(blk_buf["name"], blk_buf["input_json"] or "{}")
                            if norm is not None:
                                yield {"type": "tool_call", "tool_call": norm}
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
            yield {"type": "done"}
        except Exception as e:
            self._log_error(model, "ANTHROPIC_STREAM_ERROR", str(e))
            prefix = "HATA: ANTHROPIC akışı başarısız" if language == "TR" else "ERROR: ANTHROPIC stream failed"
            yield {"type": "error", "error": f"{prefix}: {str(e)}"}

    def _stream_gemini(
        self,
        *,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float,
        max_tokens: int,
        api_key_name: str,
        tools: Optional[List[Dict[str, Any]]],
        cancel_event: Optional[threading.Event],
        language: str = "EN",
        effort_level: Optional[str] = None,
        budget_tokens: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        try:
            from google import genai
            from google.genai import types
            from google.genai.errors import APIError
        except ImportError:
            yield {"type": "error", "error": "[ERROR CODE: ERR_PY_ENV] 'google-genai' package is not installed."}
            return

        key_var = (api_key_name.strip() if api_key_name else "GEMINI_API_KEY") or "GEMINI_API_KEY"
        api_key = self._get_api_key(key_var)
        if not api_key:
            yield {"type": "error", "error": f"[ERROR CODE: ERR_API_KEYS] {key_var} not found."}
            return

        client = genai.Client(api_key=api_key)
        is_gemma = "gemma" in model.lower()
        directive = get_research_directive(language)

        contents = []
        system_instruction = ""
        for msg in messages:
            role = msg.get("role", "")
            text = str(msg.get("content", ""))
            if role == "system":
                system_instruction = text
            elif role == "user":
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
            elif role == "assistant":
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))

        if not _has_research_directive(system_instruction):
            system_instruction = f"{directive}\n\n{system_instruction}" if system_instruction else directive

        if is_gemma:
            if system_instruction:
                first_user_idx = next((i for i, c in enumerate(contents) if c.role == "user"), None)
                if first_user_idx is not None:
                    first_text = contents[first_user_idx].parts[0].text if contents[first_user_idx].parts else ""
                    contents[first_user_idx] = types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=f"{system_instruction}\n\n{first_text}")],
                    )
                else:
                    contents.insert(
                        0,
                        types.Content(role="user", parts=[types.Part.from_text(text=system_instruction)]),
                    )
            config = types.GenerateContentConfig(temperature=temperature, max_output_tokens=max_tokens)
        else:
            gem_tools = to_gemini_tools(tools, types)
            cfg_kwargs: Dict[str, Any] = {
                "temperature": temperature,
                "max_output_tokens": max_tokens,
                "system_instruction": system_instruction,
                "safety_settings": [
                    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT, threshold=types.HarmBlockThreshold.BLOCK_NONE),
                    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH, threshold=types.HarmBlockThreshold.BLOCK_NONE),
                    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_HARASSMENT, threshold=types.HarmBlockThreshold.BLOCK_NONE),
                    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT, threshold=types.HarmBlockThreshold.BLOCK_NONE),
                ],
            }
            if gem_tools:
                cfg_kwargs["tools"] = gem_tools
            gem_tb = _gemini_thinking_budget(effort_level, budget_tokens) if _supports_gemini_thinking(model) else None
            if gem_tb is not None and hasattr(types, "ThinkingConfig"):
                try:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(
                        thinking_budget=gem_tb,
                        include_thoughts=(gem_tb > 0),
                    )
                except Exception:
                    pass
            config = types.GenerateContentConfig(**cfg_kwargs)

        try:
            stream_iter = client.models.generate_content_stream(model=model, contents=contents, config=config)
            for chunk in stream_iter:
                if cancel_event is not None and cancel_event.is_set():
                    close_fn = getattr(stream_iter, "close", None)
                    if callable(close_fn):
                        try:
                            close_fn()
                        except Exception:
                            pass
                    yield {"type": "cancelled"}
                    return
                um = getattr(chunk, "usage_metadata", None)
                if um is not None:
                    recorded = self._record_usage(
                        getattr(um, "prompt_token_count", None),
                        getattr(um, "candidates_token_count", None),
                    )
                    if recorded:
                        yield {"type": "usage", **recorded}

                emitted_from_parts = False
                cands = getattr(chunk, "candidates", None)
                if isinstance(cands, list) and cands:
                    cand_content = getattr(cands[0], "content", None)
                    parts = getattr(cand_content, "parts", None) if cand_content is not None else None
                    if isinstance(parts, list) and parts:
                        for part in parts:
                            p_text = getattr(part, "text", None)
                            if isinstance(p_text, str) and p_text:
                                emitted_from_parts = True
                                if getattr(part, "thought", False) is True:
                                    yield {"type": "thinking_delta", "text": p_text}
                                else:
                                    yield {"type": "text_delta", "text": p_text}
                if not emitted_from_parts:
                    txt = getattr(chunk, "text", None)
                    if isinstance(txt, str) and txt:
                        yield {"type": "text_delta", "text": txt}
                fcalls = getattr(chunk, "function_calls", None) or []
                for fc in fcalls:
                    norm = normalize_native_tool_call(getattr(fc, "name", ""), getattr(fc, "args", {}) or {})
                    if norm is not None:
                        yield {"type": "tool_call", "tool_call": norm}
            yield {"type": "done"}
        except APIError as api_err:
            err_code = getattr(api_err, "code", None)
            self._log_error(model, str(err_code or "GEMINI_STREAM_ERROR"), str(api_err))
            yield {"type": "error", "error": f"ERROR: Gemini stream failed ({err_code}): {api_err}"}
        except Exception as e:
            self._log_error(model, "GEMINI_STREAM_ERROR", str(e))
            yield {"type": "error", "error": f"ERROR: Gemini stream failed: {e}"}
