"""Offline contract tests for core.providers.UnifiedLLMClient."""

from unittest.mock import MagicMock, patch

from google.genai.errors import APIError

from core.providers import UnifiedLLMClient


def _make_client(keys=None):
    store = dict(keys or {})
    return UnifiedLLMClient(api_key_getter=lambda name: store.get(name, ""))


def test_openrouter_ascii_x_title_and_no_extra_headers():
    captured_init = {}
    captured_create = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured_create.update(kwargs)
            msg = MagicMock()
            msg.content = "ok"
            msg.reasoning_content = None
            msg.model_extra = {}
            choice = MagicMock()
            choice.message = msg
            resp = MagicMock()
            resp.choices = [choice]
            return resp

    class FakeChat:
        completions = FakeCompletions()

    class FakeOpenAI:
        def __init__(self, **kwargs):
            captured_init.update(kwargs)
            self.chat = FakeChat()

    client = _make_client({"OPENROUTER_API_KEY": "sk-or-v1-test"})
    with patch("openai.OpenAI", FakeOpenAI):
        text, _ = client.generate(
            provider="openrouter",
            model="openai/gpt-4o-mini",
            messages=[{"role": "user", "content": "hi"}],
            language="EN",
        )
    assert text == "ok"
    headers = captured_init.get("default_headers", {})
    assert headers.get("X-Title") == "OmniAgent_IDE"
    assert headers["X-Title"].isascii()
    assert "extra_headers" not in captured_create


def test_openai_reasoning_model_payload():
    captured_create = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured_create.update(kwargs)
            msg = MagicMock()
            msg.content = "reasoned"
            msg.reasoning_content = None
            msg.model_extra = {}
            choice = MagicMock()
            choice.message = msg
            resp = MagicMock()
            resp.choices = [choice]
            return resp

    class FakeChat:
        completions = FakeCompletions()

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.chat = FakeChat()

    client = _make_client({"OPENAI_API_KEY": "sk-proj-test"})
    with patch("openai.OpenAI", FakeOpenAI):
        text, _ = client.generate(
            provider="openai",
            model="o3-mini",
            messages=[{"role": "user", "content": "2+2"}],
            temperature=0.7,
            max_tokens=512,
            language="EN",
        )
    assert text == "reasoned"
    assert captured_create.get("max_completion_tokens") == 512
    assert "max_tokens" not in captured_create
    assert "temperature" not in captured_create


def test_gemini_gemma_merges_system_and_skips_safety():
    captured = []

    class FakeModels:
        def generate_content(self, model=None, contents=None, config=None):
            captured.append({"model": model, "contents": contents, "config": config})
            resp = MagicMock()
            resp.text = "hello from gemma"
            return resp

    fake_client = MagicMock()
    fake_client.models = FakeModels()

    client = _make_client({"GEMINI_API_KEY": "AIzaFakeKey12345678901234567890"})
    with patch("google.genai.Client", return_value=fake_client):
        text, _ = client.generate(
            provider="gemini",
            model="gemma-3-27b-it",
            messages=[
                {"role": "system", "content": "SYS_RULE_XYZ"},
                {"role": "user", "content": "USER_HELLO"},
            ],
            language="EN",
        )
    assert "hello from gemma" in text
    assert len(captured) == 1
    cfg = captured[0]["config"]
    cfg_dict = cfg if isinstance(cfg, dict) else (cfg.model_dump() if hasattr(cfg, "model_dump") else vars(cfg))
    assert not cfg_dict.get("system_instruction")
    assert not cfg_dict.get("safety_settings")
    contents_str = str(captured[0]["contents"])
    assert "SYS_RULE_XYZ" in contents_str and "USER_HELLO" in contents_str


def test_gemini_400_no_retry_no_fallback():
    attempts = {"n": 0}
    fallback_calls = {"n": 0}

    def fake_400(model=None, contents=None, config=None):
        attempts["n"] += 1
        raise APIError(400, {"error": {"code": 400, "message": "Invalid argument", "status": "INVALID_ARGUMENT"}})

    fake_client = MagicMock()
    fake_client.models.generate_content = fake_400

    client = _make_client({
        "GEMINI_API_KEY": "AIzaFakeKey12345678901234567890",
        "GROQ_API_KEY": "gsk_should_not_be_called",
    })
    with patch("google.genai.Client", return_value=fake_client), \
         patch.object(client, "_call_openai_compatible", side_effect=lambda *a, **kw: (fallback_calls.__setitem__("n", fallback_calls["n"] + 1) or ("fb", ""))):
        text, _ = client.generate(
            provider="gemini",
            model="gemini-2.5-flash",
            messages=[{"role": "user", "content": "hi"}],
            language="EN",
        )
    assert attempts["n"] == 1
    assert fallback_calls["n"] == 0
    assert "400" in text


def test_gemini_429_without_fallback_key_preserves_original_error():
    def fake_429(model=None, contents=None, config=None):
        raise APIError(429, {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}})

    fake_client = MagicMock()
    fake_client.models.generate_content = fake_429

    client = _make_client({"GEMINI_API_KEY": "AIzaFakeKey12345678901234567890"})
    with patch("google.genai.Client", return_value=fake_client), \
         patch("time.sleep", return_value=None):
        text, _ = client.generate(
            provider="gemini",
            model="gemini-2.5-flash",
            messages=[{"role": "user", "content": "hi"}],
            language="EN",
        )
    assert "429" in text or "Quota" in text or "RESOURCE_EXHAUSTED" in text
    assert "GROQ_API_KEY" not in text
