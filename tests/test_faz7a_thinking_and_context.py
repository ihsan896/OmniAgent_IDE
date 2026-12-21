"""Offline Faz 7A tests: multi-provider thinking engine, Groq qwen3 tools skip, AddKeyDialog max_ctx & ModelContextDialog."""

from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from core.agent import OmniAgent
from core.checkpoint_store import CheckpointStore
from core.i18n import set_language
from core.model_registry import ModelRegistry
from core.providers import (
    COMMON_RESEARCH_DIRECTIVE_TR,
    UnifiedLLMClient,
    _has_research_directive,
    should_skip_native_tools_for_reasoning,
)
from core.settings import SettingsManager
from ui.add_key_dialog import AddKeyDialog
from ui.chat_panel import ChatPanel
from ui.main_window import MainWindow
from ui.model_context_dialog import ModelContextDialog
from ui.theme_manager import apply_settings_to_app, get_theme


def _make_client(keys=None):
    store = dict(keys or {})
    return UnifiedLLMClient(api_key_getter=lambda name: store.get(name, ""))


def test_groq_qwen3_reasoning_effort_skips_tools_and_extracts_delta_reasoning():
    captured_calls = []

    def _chunk(reasoning=None, content=None, prompt_tokens=None):
        c = MagicMock()
        d = MagicMock()
        d.content = content
        d.reasoning_content = None
        d.reasoning = None
        d.model_extra = {"reasoning": reasoning} if reasoning else {}
        d.tool_calls = None
        ch = MagicMock()
        ch.delta = d
        c.choices = [ch]
        if prompt_tokens is not None:
            u = MagicMock()
            u.prompt_tokens = prompt_tokens
            u.completion_tokens = 12
            c.usage = u
        else:
            c.usage = None
        return c

    class FakeStream:
        def __init__(self, items):
            self._items = items

        def __iter__(self):
            return iter(self._items)

        def close(self):
            pass

    def fake_create(**kwargs):
        captured_calls.append(dict(kwargs))
        return FakeStream([
            _chunk(reasoning="Step 1: factor "),
            _chunk(content="Answer is 42.", prompt_tokens=321),
        ])

    fake_openai = MagicMock()
    fake_openai.chat.completions.create.side_effect = fake_create
    client = _make_client({"GROQ_API_KEY": "gsk_test12345"})
    tool_spec = [{"name": "read_file", "description": "Read", "parameters": {"type": "object"}}]

    with patch("openai.OpenAI", return_value=fake_openai):
        # High effort -> reasoning_effort='medium', max_tokens >= 4096, native tools omitted for Groq qwen3
        evts_high = list(
            client.stream(
                provider="groq",
                model="qwen/qwen3.8-27b",
                messages=[{"role": "user", "content": "think"}],
                max_tokens=1024,
                tools=tool_spec,
                effort_level="High",
            )
        )
        # Low effort -> reasoning_effort='none', native tools kept
        _evts_low = list(
            client.stream(
                provider="groq",
                model="qwen/qwen3.8-27b",
                messages=[{"role": "user", "content": "fast"}],
                max_tokens=512,
                tools=tool_spec,
                effort_level="Low",
            )
        )

    assert should_skip_native_tools_for_reasoning("groq", "qwen/qwen3.8-27b", "High") is True
    assert should_skip_native_tools_for_reasoning("groq", "qwen/qwen3.8-27b", "Low") is False

    high_kw = captured_calls[0]
    assert high_kw.get("extra_body", {}).get("reasoning_effort") == "medium"
    assert high_kw.get("max_tokens", 0) >= 4096
    assert "tools" not in high_kw
    assert any(e["type"] == "thinking_delta" and "Step 1" in e["text"] for e in evts_high)
    assert any(e["type"] == "text_delta" and "42" in e["text"] for e in evts_high)
    assert any(e["type"] == "usage" and e["prompt_tokens"] == 321 for e in evts_high)

    low_kw = captured_calls[1]
    assert low_kw.get("extra_body", {}).get("reasoning_effort") == "none"
    assert "tools" in low_kw


def test_ollama_gemini_anthropic_effort_wiring():
    # 1. Ollama: Low -> think=False, High -> think=True
    ollama_calls = []
    fake_ollama = MagicMock()

    def fake_ollama_chat(**kwargs):
        ollama_calls.append(dict(kwargs))
        return iter([{"message": {"thinking": "plan", "content": "ok"}}])

    fake_ollama.chat.side_effect = fake_ollama_chat
    client = _make_client({
        "GEMINI_API_KEY": "AIzaFakeKey1234567890",
        "ANTHROPIC_API_KEY": "sk-ant-test123",
    })
    with patch("core.providers.ollama.Client", return_value=fake_ollama):
        list(client.stream(provider="ollama", model="qwen3.5:4b", messages=[{"role": "user", "content": "hi"}], effort_level="Low"))
        list(client.stream(provider="ollama", model="qwen3.5:4b", messages=[{"role": "user", "content": "hi"}], effort_level="High"))
    assert ollama_calls[0].get("think") is False
    assert ollama_calls[1].get("think") is True

    # 2. Gemini 2.5: ThinkingConfig + part.thought=True -> thinking_delta
    gem_captured = []
    thought_part = MagicMock()
    thought_part.thought = True
    thought_part.text = "Internal step"
    answer_part = MagicMock()
    answer_part.thought = False
    answer_part.text = "Final answer"
    cand = MagicMock()
    cand.content.parts = [thought_part, answer_part]
    gem_chunk = MagicMock()
    gem_chunk.candidates = [cand]
    gem_chunk.function_calls = []
    gem_chunk.usage_metadata = None

    fake_gem = MagicMock()

    def fake_gem_stream(model=None, contents=None, config=None):
        gem_captured.append(config)
        return iter([gem_chunk])

    fake_gem.models.generate_content_stream.side_effect = fake_gem_stream
    with patch("google.genai.Client", return_value=fake_gem):
        gem_evts = list(
            client.stream(
                provider="gemini",
                model="gemini-2.5-flash",
                messages=[{"role": "user", "content": "analyze"}],
                effort_level="High",
                budget_tokens=8192,
            )
        )
    assert any(e["type"] == "thinking_delta" and e["text"] == "Internal step" for e in gem_evts)
    assert any(e["type"] == "text_delta" and e["text"] == "Final answer" for e in gem_evts)
    cfg_dump = gem_captured[0].model_dump() if hasattr(gem_captured[0], "model_dump") else vars(gem_captured[0])
    assert cfg_dump.get("thinking_config", {}).get("thinking_budget") == 8192

    # 3. Anthropic claude-sonnet-4: High -> thinking enabled + temperature=1.0
    anth_payloads = []
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.iter_lines.return_value = iter([
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"deep"}}',
        'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"done"}}',
    ])

    def fake_post(url, headers=None, json=None, timeout=None, stream=None):
        anth_payloads.append(dict(json or {}))
        return fake_resp

    with patch("requests.post", side_effect=fake_post):
        anth_evts = list(
            client.stream(
                provider="anthropic",
                model="claude-sonnet-4-20250514",
                messages=[{"role": "user", "content": "audit"}],
                effort_level="High",
                budget_tokens=4096,
            )
        )
    assert anth_payloads[0].get("thinking", {}).get("type") == "enabled"
    assert anth_payloads[0].get("temperature") == 1.0
    assert anth_payloads[0].get("max_tokens", 0) > anth_payloads[0]["thinking"]["budget_tokens"]
    assert any(e["type"] == "thinking_delta" and e["text"] == "deep" for e in anth_evts)


def test_add_key_dialog_preserves_per_model_max_ctx_and_user_override(qapp, tmp_path):
    set_language("EN")
    with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(None, "offline")):
        reg = ModelRegistry(models_path=tmp_path / "models.json", keys_path=tmp_path / "keys.json")

    dlg = AddKeyDialog(reg)
    try:
        m_small = {
            "provider": "groq",
            "model_id": "guard-small",
            "display_name": "Groq - Guard Small",
            "max_ctx": 4096,
            "is_free": True,
            "tier": "free",
        }
        m_qwen = {
            "provider": "groq",
            "model_id": "qwen/qwen3.8-27b",
            "display_name": "Groq - Qwen3.8-27B",
            "max_ctx": 131072,
            "is_free": True,
            "tier": "free",
        }
        dlg.inp_api_key.setText("gsk_demo_123456")
        dlg.populate_detection_result({
            "success": True,
            "provider": "groq",
            "provider_label": "Groq",
            "api_key_name": "GROQ_API_KEY",
            "tier": "free",
            "models": [m_small, m_qwen],
            "all_models": [m_small, m_qwen],
        })
        assert dlg._ctx_user_modified is False
        # Without touching spn_ctx, each saved model preserves its own API max_ctx!
        with patch.object(QMessageBox, "information"):
            dlg._apply_selection()
        saved = {m["model_id"]: m for m in reg.list_models()}
        assert saved["guard-small"]["max_ctx"] == 4096
        assert saved["qwen/qwen3.8-27b"]["max_ctx"] == 131072

        # When user explicitly edits spn_ctx, focusing another row must NOT clobber it
        dlg.spn_ctx.setValue(65536)
        assert dlg._ctx_user_modified is True
        dlg.list_models.setCurrentRow(0)
        assert dlg.spn_ctx.value() == 65536
    finally:
        dlg.close()


def test_model_context_dialog_live_update_prompt_priority_and_light_clean(qapp, isolated_data_dir, tmp_path):
    set_language("EN")
    light = get_theme("light_clean")
    apply_settings_to_app(qapp, {"theme": "light_clean", "language": "EN"})

    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(None, "offline")):
        reg = ModelRegistry(models_path=isolated_data_dir / "models.json", keys_path=isolated_data_dir / "keys.json")
    entry = reg.add_model({
        "display_name": "Groq - Qwen3.8-27B",
        "provider": "groq",
        "model_id": "qwen/qwen3.8-27b",
        "max_ctx": 4096,
        "temperature": 0.3,
    })

    agent = OmniAgent(mock_ai=True)
    agent.model_registry = reg
    agent.checkpoint_store = CheckpointStore(isolated_data_dir / "checkpoints")
    agent.set_workspace(tmp_path)
    agent.set_model_config(entry)
    assert agent.active_num_ctx == 4096

    dlg = ModelContextDialog(
        reg,
        entry,
        prompt_preview_fn=lambda d: f"PREVIEW {d['max_ctx']} {d['model_memory']}",
    )
    try:
        # Light Clean QSS & window flags
        assert light["bg_main"] in dlg.styleSheet()
        assert "#1E1E1E" not in dlg.styleSheet()
        assert dlg.windowFlags() & Qt.WindowMaximizeButtonHint
        assert dlg.isSizeGripEnabled() is True

        # Click 128K preset, enter model memory & custom system prompt, preview & save
        dlg.preset_buttons["128K"].click()
        assert dlg.spn_max_ctx.value() == 131072
        dlg.txt_model_memory.setPlainText("ALWAYS_USE_MEMORY_CANARY_7A")
        dlg.txt_system_prompt.setPlainText("CUSTOM_SYS_CANARY_7A")
        dlg.cb_show_prompt.setChecked(True)
        assert "ALWAYS_USE_MEMORY_CANARY_7A" in dlg.txt_prompt_preview.toPlainText()

        captured_saved = []
        dlg.model_config_updated.connect(lambda s: captured_saved.append(s))
        dlg._save_and_apply()
        assert len(captured_saved) == 1
        agent.set_model_config(captured_saved[0])

        assert agent.active_num_ctx == 131072
        prompt = agent._build_system_prompt()
        assert "ALWAYS_USE_MEMORY_CANARY_7A" in prompt
        assert "CUSTOM_SYS_CANARY_7A" in prompt
        # Priority placement: custom directive & memory appear BEFORE active environment / tools
        assert prompt.index("CUSTOM_SYS_CANARY_7A") < prompt.index("ACTIVE MODEL & ENVIRONMENT:")
        assert prompt.index("ALWAYS_USE_MEMORY_CANARY_7A") < prompt.index("ACTIVE MODEL & ENVIRONMENT:")
    finally:
        dlg.close()
        apply_settings_to_app(qapp, {"theme": "dark_obsidian", "language": "EN"})

    # MainWindow Ctrl+E & brain button smoke check
    mw = MainWindow(initial_workspace=str(isolated_data_dir), settings_manager=sm, mock_ai=True)
    try:
        assert hasattr(mw, "btn_model_memory")
        assert mw.shortcut_model_ctx.key().toString() == "Ctrl+E"
    finally:
        mw.close()


def test_has_research_directive_ascii_tr_and_chat_panel_stream_separator(qapp):
    assert _has_research_directive(COMMON_RESEARCH_DIRECTIVE_TR) is True
    assert _has_research_directive("[OMNIAGENT_IDE ÇEKİRDEK ARAŞTIRMA DİREKTİFİ]\ncustom body") is True
    assert _has_research_directive("[OMNIAGENT_IDE CORE RESEARCH DIRECTIVE]\ncustom body") is True
    assert _has_research_directive("unrelated prompt") is False

    # ChatPanel visual transition between thinking_delta and text_delta
    panel = ChatPanel()
    panel.begin_stream()
    panel.append_stream_delta("thinking_delta", "checking steps")
    panel.append_stream_delta("text_delta", "final answer")
    txt = panel.stream_preview.toPlainText()
    assert "[thinking]" in txt
    assert "─── [answer] ───" in txt
    assert txt.index("checking steps") < txt.index("final answer")
