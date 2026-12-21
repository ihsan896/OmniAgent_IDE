"""Offline tests for core.key_detector."""

import threading
import time
from unittest.mock import MagicMock, patch

from core import key_detector


def test_sanitize_api_key():
    assert key_detector.sanitize_api_key("  Bearer AIzaTest123\n\r") == "AIzaTest123"
    assert key_detector.sanitize_api_key("\t sk-proj-abc \n") == "sk-proj-abc"
    assert key_detector.sanitize_api_key("") == ""


def test_classify_key_prefix():
    assert "openrouter" in key_detector.classify_key_prefix("sk-or-v1-abc")
    assert "groq" in key_detector.classify_key_prefix("gsk_abc")
    assert "gemini" in key_detector.classify_key_prefix("AIzaAbc123")
    assert "anthropic" in key_detector.classify_key_prefix("sk-ant-api03-abc")
    assert "xai" in key_detector.classify_key_prefix("xai-abc")
    assert "openai" in key_detector.classify_key_prefix("sk-proj-abc")


def test_gemini_pagination_and_gemma_flag():
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(dict(params or {}))
        resp = MagicMock()
        resp.status_code = 200
        if not (params or {}).get("pageToken"):
            resp.json.return_value = {
                "models": [
                    {
                        "name": "models/gemini-2.5-flash",
                        "displayName": "Gemini 2.5 Flash",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ],
                "nextPageToken": "PAGE2",
            }
        else:
            resp.json.return_value = {
                "models": [
                    {
                        "name": "models/gemma-3-27b-it",
                        "displayName": "Gemma 3 27B IT",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ]
            }
        return resp

    with patch("core.key_detector.requests.get", side_effect=fake_get):
        res = key_detector.fetch_provider_models("gemini", "AIzaTestKey1234567890", timeout=2)
    assert res["success"] is True
    assert len(calls) == 2 and calls[1]["pageToken"] == "PAGE2"
    by_id = {m["model_id"]: m for m in res["models"]}
    assert "gemini-2.5-flash" in by_id and "gemma-3-27b-it" in by_id
    assert by_id["gemma-3-27b-it"]["supports_system_instruction"] is False


def test_gemini_403_falls_back_to_generate_content():
    def fake_get(*args, **kwargs):
        resp = MagicMock()
        resp.status_code = 403
        resp.text = "forbidden"
        resp.json.return_value = {"error": {"message": "forbidden"}}
        return resp

    def fake_post(*args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}
        return resp

    with patch("core.key_detector.requests.get", side_effect=fake_get), \
         patch("core.key_detector.requests.post", side_effect=fake_post):
        res = key_detector.fetch_provider_models("gemini", "AIzaRestricted1234567890", timeout=2)
    assert res["success"] is True
    assert len(res["models"]) >= 1


def test_parallel_probe_for_unknown_prefix():
    seen_threads = set()
    lock = threading.Lock()

    def fake_probe(provider, api_key, *, base_url="", timeout=3.5):
        with lock:
            seen_threads.add(threading.get_ident())
        time.sleep(0.12)
        if provider == "openai":
            return {"success": True, "provider": provider, "models": [{"model_id": "gpt-4o"}], "error": ""}
        return {"success": False, "provider": provider, "models": [], "error": "nope"}

    with patch("core.key_detector.fetch_provider_models", side_effect=fake_probe):
        t0 = time.monotonic()
        res = key_detector.detect_and_fetch_models("unknown-xyz-1234567890", timeout=3.0)
        elapsed = time.monotonic() - t0
    assert res["success"] is True and res["provider"] == "openai"
    assert len(seen_threads) >= 2
    assert elapsed < 0.65
