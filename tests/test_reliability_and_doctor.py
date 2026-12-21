"""Offline tests for AskUserBroker, TaskStore, AgentLoopGuard, doctor & mock-ai."""

import json
import stat
import threading
import time

from core.agent import OmniAgent
from core.ask_user_broker import AskUserBroker
from core.doctor import run_doctor
from core.loop_guard import AgentLoopGuard
from core.model_registry import ModelRegistry
from core.task_store import TaskHistoryStore, TaskStateStore


def test_ask_user_broker_answer_and_cancel_all():
    broker = AskUserBroker()
    received = {}

    def on_req(payload):
        received.update(payload)
        threading.Timer(0.05, lambda: broker.submit_answer(payload["request_id"], "yes")).start()

    res = broker.ask("Proceed?", options=["yes", "no"], on_request=on_req, timeout=2.0)
    assert res["success"] is True and res["answered"] is True and res["answer"] == "yes"
    assert received["question"] == "Proceed?"

    # Test cancel_all()
    holder = {}

    def _wait_ask():
        holder["res"] = broker.ask("Blocking?", timeout=5.0)

    t = threading.Thread(target=_wait_ask, daemon=True)
    t.start()
    deadline = time.monotonic() + 1.0
    while not broker.list_pending() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert broker.cancel_all() == 1
    t.join(timeout=1.5)
    assert holder["res"]["cancelled"] is True and holder["res"]["success"] is False


def test_task_state_and_history_stores_atomic_0600(tmp_path):
    sp = tmp_path / "task_state.json"
    hp = tmp_path / "task_history.json"
    store = TaskStateStore(sp)
    hist = TaskHistoryStore(hp, max_entries=3)

    task = store.create_task("chat-1", "do stuff", model="m", provider="ollama", mode="Turbo")
    assert task["status"] == "queued"
    store.update_status(task["task_id"], "running", detail="step 1")
    store.update_status(task["task_id"], "waiting_for_user", detail="ask")
    done = store.update_status(task["task_id"], "completed", result_preview="all good")
    assert done["status"] == "completed"
    assert stat.S_IMODE(sp.stat().st_mode) == 0o600

    hist.record(done)
    for i in range(4):
        t = store.create_task("chat-1", f"p{i}")
        d = store.update_status(t["task_id"], "stopped")
        hist.record(d)

    entries = hist.list_history(limit=10)
    assert len(entries) == 3
    assert stat.S_IMODE(hp.stat().st_mode) == 0o600


def test_loop_guard_throttling_and_read_cache(tmp_path):
    guard = AgentLoopGuard(max_identical_failures=2, max_identical_calls=3)
    f = tmp_path / "note.txt"
    f.write_text("hello", encoding="utf-8")

    # Failure throttling
    params = {"file_path": "missing.txt"}
    assert guard.check_before_call("read_file", params) is None
    guard.record_result("read_file", params, {"success": False, "error": "nope"}, str(tmp_path))
    guard.record_result("read_file", params, {"success": False, "error": "nope"}, str(tmp_path))
    blocked = guard.check_before_call("read_file", params)
    assert blocked is not None and blocked["loop_blocked"] is True

    # Read cache hit & write invalidation
    r_params = {"file_path": "note.txt"}
    guard.record_result("read_file", r_params, {"success": True, "content": "hello"}, str(tmp_path))
    cached = guard.get_cached_read(r_params, str(tmp_path))
    assert cached is not None and cached["cached_read"] is True and cached["content"] == "hello"

    f.write_text("hello world", encoding="utf-8")
    assert guard.get_cached_read(r_params, str(tmp_path)) is None

    guard.record_result("read_file", r_params, {"success": True, "content": "hello world"}, str(tmp_path))
    guard.record_result("write_file", r_params, {"success": True}, str(tmp_path))
    assert guard.get_cached_read(r_params, str(tmp_path)) is None


def test_doctor_json_never_leaks_secrets(isolated_data_dir, capsys):
    canary = "AIzaCANARY_SECRET_SHOULD_NEVER_APPEAR_9999"
    keys_path = isolated_data_dir / "cache" / "keys.json"
    models_path = isolated_data_dir / "cache" / "models.json"
    reg = ModelRegistry(models_path=models_path, keys_path=keys_path)
    reg.save_api_keys({"GEMINI_API_KEY": canary})

    from unittest.mock import MagicMock, patch
    fake_cls = MagicMock(return_value=reg)
    fake_cls.list_installed_ollama_tags.return_value = (None, "offline")
    with patch("core.doctor.ModelRegistry", fake_cls):
        report = run_doctor(as_json=True)
    out = capsys.readouterr().out
    parsed = json.loads(out)

    assert canary not in out
    assert parsed["status"] in ("ok", "degraded")
    assert parsed["secrets"]["storage_mode"] in ("keyring", "file_0600")
    assert "GEMINI_API_KEY" in parsed["secrets"]["configured_key_names"]
    assert "ram_total_gb" in parsed["hardware"]
    assert report["paths"]["writable"] is True


def test_mock_ai_react_and_tool_flow(isolated_data_dir, tmp_path):
    target = tmp_path / "hello.txt"
    target.write_text("MOCK_CONTENT_OK", encoding="utf-8")

    agent = OmniAgent(mock_ai=True)
    agent.set_workspace(tmp_path)
    reply1 = agent.chat("Say hi")
    assert "[Mock AI]" in reply1

    reply2 = agent.chat('MOCK_TOOL:read_file:{"file_path":"hello.txt"}')
    assert "MOCK_AI_DONE:" in reply2
    assert "MOCK_CONTENT_OK" in reply2
    assert agent.task_store.get_state()["status"] == "completed"
