"""Offline tests for UnifiedLLMClient.stream(), cancel_event & native function calling."""

import threading
from unittest.mock import MagicMock, patch

from core.agent import OmniAgent
from core.providers import UnifiedLLMClient


def _make_client(keys=None):
    store = dict(keys or {})
    return UnifiedLLMClient(api_key_getter=lambda name: store.get(name, ""))


def test_stream_openai_compatible_chunks_and_native_tool_call():
    def _chunk(content=None, tc_idx=None, tc_name=None, tc_args=None):
        c = MagicMock()
        d = MagicMock()
        d.content = content
        d.reasoning_content = None
        d.model_extra = {}
        if tc_idx is not None:
            tc = MagicMock()
            tc.index = tc_idx
            fn = MagicMock()
            fn.name = tc_name
            fn.arguments = tc_args
            tc.function = fn
            d.tool_calls = [tc]
        else:
            d.tool_calls = None
        ch = MagicMock()
        ch.delta = d
        c.choices = [ch]
        return c

    chunks = [
        _chunk(content="Let me "),
        _chunk(content="check."),
        _chunk(tc_idx=0, tc_name="read_file", tc_args='{"file_path":'),
        _chunk(tc_idx=0, tc_name="", tc_args='"main.py"}'),
    ]

    class FakeStream:
        def __init__(self):
            self.closed = False

        def __iter__(self):
            return iter(chunks)

        def close(self):
            self.closed = True

    fake_stream = FakeStream()
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = fake_stream

    client = _make_client({"OPENROUTER_API_KEY": "sk-or-v1-test"})
    with patch("openai.OpenAI", return_value=fake_openai):
        events = list(
            client.stream(
                provider="openrouter",
                model="openai/gpt-4o-mini",
                messages=[{"role": "user", "content": "read main.py"}],
                tools=[{"name": "read_file", "description": "Read", "parameters": {"type": "object"}}],
            )
        )
    texts = [e["text"] for e in events if e["type"] == "text_delta"]
    assert "".join(texts) == "Let me check."
    tcs = [e["tool_call"] for e in events if e["type"] == "tool_call"]
    assert tcs == [{"tool": "read_file", "parameters": {"file_path": "main.py"}}]
    assert fake_stream.closed is True


def test_stream_ollama_cancellation_stops_immediately():
    cancel_ev = threading.Event()
    produced = []

    def _gen():
        for i in range(5):
            produced.append(i)
            yield {"message": {"content": f"tok{i}"}}

    fake_client = MagicMock()
    fake_client.chat.return_value = _gen()

    client = _make_client()
    received = []
    with patch("core.providers.ollama.Client", return_value=fake_client):
        for evt in client.stream(
            provider="ollama",
            model="qwen3.5:4b",
            messages=[{"role": "user", "content": "hi"}],
            cancel_event=cancel_ev,
        ):
            received.append(evt)
            if evt["type"] == "text_delta":
                cancel_ev.set()

    assert received[-1]["type"] == "cancelled"
    assert len(produced) == 2  # Stopped right after cancel_event triggered on chunk 1


def test_stream_anthropic_sse_text_and_tool_use():
    sse_lines = [
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hi "}}',
        'data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","name":"list_dir","input":{}}}',
        'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"directory\\":\\".\\"}"}}',
        'data: {"type":"content_block_stop","index":1}',
    ]
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.iter_lines.return_value = iter(sse_lines)

    client = _make_client({"ANTHROPIC_API_KEY": "sk-ant-test"})
    with patch("requests.post", return_value=fake_resp):
        events = list(
            client.stream(
                provider="anthropic",
                model="claude-3-5-sonnet-latest",
                messages=[{"role": "user", "content": "ls"}],
                tools=[{"name": "list_dir", "description": "List", "parameters": {"type": "object"}}],
            )
        )
    assert any(e["type"] == "text_delta" and e["text"] == "Hi " for e in events)
    assert any(e["type"] == "tool_call" and e["tool_call"] == {"tool": "list_dir", "parameters": {"directory": "."}} for e in events)


def test_stream_gemini_text_and_native_function_call():
    chunk1 = MagicMock()
    chunk1.text = "Scanning..."
    chunk1.function_calls = []

    fc = MagicMock()
    fc.name = "read_file"
    fc.args = {"file_path": "a.py"}
    chunk2 = MagicMock()
    chunk2.text = ""
    chunk2.function_calls = [fc]

    fake_client = MagicMock()
    fake_client.models.generate_content_stream.return_value = iter([chunk1, chunk2])

    client = _make_client({"GEMINI_API_KEY": "AIzaFakeKey1234567890"})
    with patch("google.genai.Client", return_value=fake_client):
        events = list(
            client.stream(
                provider="gemini",
                model="gemini-2.5-flash",
                messages=[{"role": "user", "content": "read a.py"}],
                tools=[{"name": "read_file", "description": "Read", "parameters": {"type": "object"}}],
            )
        )
    assert any(e["type"] == "text_delta" and e["text"] == "Scanning..." for e in events)
    assert any(e["type"] == "tool_call" and e["tool_call"] == {"tool": "read_file", "parameters": {"file_path": "a.py"}} for e in events)


def test_agent_uses_native_stream_tool_call_and_creates_checkpoint(isolated_data_dir, tmp_path):
    target = tmp_path / "demo.txt"
    target.write_text("v1\n", encoding="utf-8")

    from core.checkpoint_store import CheckpointStore
    agent = OmniAgent(mock_ai=False)
    agent.checkpoint_store = CheckpointStore(checkpoints_dir=isolated_data_dir / "checkpoints")
    agent.set_workspace(tmp_path)
    streamed = []
    activities = []
    agent.stream_callback = lambda kind, delta: streamed.append((kind, delta))
    agent.activity_callback = lambda kind, msg, meta: activities.append(kind)

    call_idx = {"n": 0}

    def fake_stream(*args, **kwargs):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            yield {"type": "text_delta", "text": "Updating file."}
            yield {"type": "tool_call", "tool_call": {"tool": "write_file", "parameters": {"file_path": "demo.txt", "content": "v2\n"}}}
            yield {"type": "done"}
        else:
            yield {"type": "text_delta", "text": "Updated!"}
            yield {"type": "done"}

    with patch.object(agent.llm_client, "stream", side_effect=fake_stream):
        reply = agent.chat("update demo.txt")

    assert "Updated!" in reply
    assert target.read_text(encoding="utf-8") == "v2\n"
    assert any(k == "text_delta" for k, _ in streamed)
    assert "checkpoint" in activities and "patch" in activities
    ckpts = agent.checkpoint_store.list_checkpoints(limit=1)
    assert ckpts and "demo.txt" in ckpts[0]["files"]
