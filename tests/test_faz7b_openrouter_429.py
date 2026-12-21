"""Offline Faz 7B tests: OpenRouter Auto Free Router, zero-cost 429 fallback & 429 diagnostics."""

import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.key_detector import fetch_provider_models
from core.providers import (
    UnifiedLLMClient,
    _build_openrouter_free_fallback_models,
    _is_openrouter_free_model,
    _parse_openrouter_429_diagnostic,
)


class _Fake429Error(Exception):
    def __init__(self, message: str = "Error code: 429 - Provider returned error", *, body=None, headers=None):
        super().__init__(message)
        self.status_code = 429
        self.body = body
        self.response = SimpleNamespace(
            status_code=429,
            headers=headers or {},
            json=(lambda: body if isinstance(body, dict) else {}),
        )


def test_openrouter_auto_free_router_prepended_and_deduplicated():
    models_payload = {
        "data": [
            {
                "id": "openrouter/free",
                "name": "Free Models Router",
                "context_length": 200000,
                "created": 1750000000,
                "pricing": {"prompt": "0", "completion": "0"},
            },
            {
                "id": "meta-llama/llama-3.3-70b-instruct:free",
                "name": "Llama 3.3 70B Free",
                "context_length": 131072,
                "created": 1740000000,
                "pricing": {"prompt": "0", "completion": "0"},
            },
            {
                "id": "anthropic/claude-sonnet-4",
                "name": "Claude Sonnet 4",
                "context_length": 200000,
                "created": 1750000000,
                "pricing": {"prompt": "0.000003", "completion": "0.000015"},
            },
        ]
    }

    def fake_get(url, headers=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 200
        if "/auth/key" in url:
            resp.json.return_value = {"data": {"is_free_tier": True, "limit": 0, "limit_remaining": 0, "usage": 0}}
        else:
            resp.json.return_value = models_payload
        return resp

    with patch("core.key_detector.requests.get", side_effect=fake_get):
        res = fetch_provider_models("openrouter", "sk-or-v1-freetest", timeout=2)

    assert res["success"] is True
    assert res["tier"] == "free"
    assert res["models"][0]["model_id"] == "openrouter/free"
    assert res["models"][0]["is_free"] is True
    assert res["models"][0]["tier"] == "free"
    assert res["models"][0]["default_selected"] is True
    # Deduplicated: openrouter/free appears exactly once
    free_router_count = sum(1 for m in res["models"] if m["model_id"] == "openrouter/free")
    assert free_router_count == 1
    assert res["models"][0]["max_ctx"] == 200000


def test_zero_cost_fallback_builder_never_includes_paid_models():
    assert _is_openrouter_free_model("openrouter", "qwen/qwen3-32b:free") is True
    assert _is_openrouter_free_model("openrouter", "openrouter/free") is True
    assert _is_openrouter_free_model("openrouter", "anthropic/claude-sonnet-4") is False
    assert _is_openrouter_free_model("groq", "qwen/qwen3-32b:free") is False

    fb = _build_openrouter_free_fallback_models("meta-llama/llama-3.3-70b-instruct:free")
    assert fb == ["meta-llama/llama-3.3-70b-instruct:free", "openrouter/free"]
    assert all(m == "openrouter/free" or m.endswith(":free") for m in fb)

    assert _build_openrouter_free_fallback_models("openrouter/free") == ["openrouter/free"]
    assert _build_openrouter_free_fallback_models("anthropic/claude-sonnet-4") == ["openrouter/free"]


def test_openrouter_free_stream_429_retries_with_zero_cost_fallback():
    captured_calls = []

    class _FakeStream:
        def __init__(self, text):
            self._chunks = [
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text, reasoning=None, reasoning_content=None, tool_calls=None))])
            ]

        def __iter__(self):
            return iter(self._chunks)

        def close(self):
            pass

    def fake_create(**kwargs):
        captured_calls.append(dict(kwargs))
        if len(captured_calls) == 1:
            raise _Fake429Error(
                body={
                    "error": {
                        "message": "Provider returned error",
                        "metadata": {
                            "provider_name": "Venice",
                            "raw": "meta-llama/llama-3.3-70b-instruct:free is temporarily rate-limited upstream.",
                        },
                    }
                },
                headers={"Retry-After": "0.1"},
            )
        return _FakeStream("recovered via openrouter/free")

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = fake_create

    client = UnifiedLLMClient(api_key_getter=lambda k: "sk-or-v1-test" if k == "OPENROUTER_API_KEY" else "")
    with patch("openai.OpenAI", return_value=mock_client):
        events = list(
            client.stream(
                provider="openrouter",
                model="meta-llama/llama-3.3-70b-instruct:free",
                messages=[{"role": "user", "content": "hi"}],
                language="EN",
            )
        )

    assert len(captured_calls) == 2
    assert "models" not in (captured_calls[0].get("extra_body") or {})
    fb_models = (captured_calls[1].get("extra_body") or {}).get("models")
    assert fb_models == ["meta-llama/llama-3.3-70b-instruct:free", "openrouter/free"]
    assert all(m == "openrouter/free" or m.endswith(":free") for m in fb_models)
    text_out = "".join(e["text"] for e in events if e.get("type") == "text_delta")
    assert text_out == "recovered via openrouter/free"
    assert events[-1]["type"] == "done"


def test_openrouter_free_call_429_retries_with_zero_cost_fallback():
    captured_calls = []

    def fake_create(**kwargs):
        captured_calls.append(dict(kwargs))
        if len(captured_calls) == 1:
            raise _Fake429Error(headers={"Retry-After": "0.1"})
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="non-stream ok", reasoning=None, reasoning_content=None))],
            usage=None,
        )

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = fake_create

    client = UnifiedLLMClient(api_key_getter=lambda k: "sk-or-v1-test" if k == "OPENROUTER_API_KEY" else "")
    with patch("openai.OpenAI", return_value=mock_client):
        content, _ = client.generate(
            provider="openrouter",
            model="qwen/qwen3-32b:free",
            messages=[{"role": "user", "content": "hi"}],
            effort_level="High",
            language="EN",
        )

    assert content == "non-stream ok"
    assert len(captured_calls) == 2
    eb = captured_calls[1].get("extra_body") or {}
    assert eb.get("models") == ["qwen/qwen3-32b:free", "openrouter/free"]
    assert eb.get("reasoning_effort") == "medium"


def test_openrouter_free_429_backoff_aborts_immediately_on_cancel_event():
    cancel_ev = threading.Event()

    def trigger_cancel_soon():
        time.sleep(0.05)
        cancel_ev.set()

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = _Fake429Error(headers={"Retry-After": "5"})

    client = UnifiedLLMClient(api_key_getter=lambda k: "sk-or-v1-test" if k == "OPENROUTER_API_KEY" else "")
    t0 = time.monotonic()
    stopper = threading.Thread(target=trigger_cancel_soon, daemon=True)
    stopper.start()
    with patch("openai.OpenAI", return_value=mock_client):
        events = list(
            client.stream(
                provider="openrouter",
                model="meta-llama/llama-3.3-70b-instruct:free",
                messages=[{"role": "user", "content": "hi"}],
                cancel_event=cancel_ev,
                language="EN",
            )
        )
    elapsed = time.monotonic() - t0
    stopper.join(timeout=1.0)

    assert events == [{"type": "cancelled"}]
    assert elapsed < 1.5
    assert mock_client.chat.completions.create.call_count == 1


def test_openrouter_429_diagnostic_distinguishes_upstream_vs_account_quota():
    upstream_err = _Fake429Error(
        body={
            "error": {
                "message": "Provider returned error",
                "metadata": {
                    "provider_name": "Chutes",
                    "raw": "qwen/qwen3-32b:free is temporarily rate-limited upstream.",
                },
            }
        }
    )
    msg_en = _parse_openrouter_429_diagnostic(upstream_err, language="EN", tried_free_fallback=True)
    msg_tr = _parse_openrouter_429_diagnostic(upstream_err, language="TR", tried_free_fallback=True)
    assert "Upstream provider saturation" in msg_en
    assert "Chutes" in msg_en
    assert "temporarily rate-limited upstream" in msg_en
    assert "openrouter/free" in msg_en
    assert "Üst sağlayıcı yoğunluğu" in msg_tr
    assert "Chutes" in msg_tr

    quota_err = _Fake429Error(
        body={
            "error": {
                "message": "Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day.",
            }
        },
        headers={"X-RateLimit-Limit": "50", "X-RateLimit-Remaining": "0"},
    )
    q_en = _parse_openrouter_429_diagnostic(quota_err, language="EN", tried_free_fallback=False)
    q_tr = _parse_openrouter_429_diagnostic(quota_err, language="TR", tried_free_fallback=False)
    assert "Account quota reached" in q_en
    assert "remaining=0/50" in q_en
    assert "Hesap kotası doldu" in q_tr
    assert "remaining=0/50" in q_tr


def test_openrouter_paid_model_429_never_retries_or_falls_back():
    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = _Fake429Error(
        body={"error": {"message": "Provider returned error", "metadata": {"provider_name": "Anthropic"}}}
    )
    client = UnifiedLLMClient(api_key_getter=lambda k: "sk-or-v1-test" if k == "OPENROUTER_API_KEY" else "")
    with patch("openai.OpenAI", return_value=mock_client):
        events = list(
            client.stream(
                provider="openrouter",
                model="anthropic/claude-sonnet-4",
                messages=[{"role": "user", "content": "hi"}],
                language="EN",
            )
        )
    assert mock_client.chat.completions.create.call_count == 1
    assert events[0]["type"] == "error"
    assert "Anthropic" in events[0]["error"]
