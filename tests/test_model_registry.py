"""Offline tests for core.model_registry (persistence, pruning, OS keyring & fallback)."""

import json
import stat
from unittest.mock import patch

from core.model_registry import ModelRegistry


class _FakeKeyring:
    def __init__(self, fail_write: bool = False):
        self.data = {}
        self.fail_write = fail_write

    def get_keyring(self):
        return self

    def set_password(self, service, username, password):
        if self.fail_write and not username.startswith("__omniagent_keyring_probe__"):
            raise RuntimeError("vault locked")
        self.data[(service, username)] = password

    def get_password(self, service, username):
        return self.data.get((service, username))

    def delete_password(self, service, username):
        self.data.pop((service, username), None)


class _FailKeyring:
    def get_keyring(self):
        return self

    def set_password(self, service, username, password):
        raise RuntimeError("no dbus")

    def get_password(self, service, username):
        raise RuntimeError("no dbus")


def test_empty_models_json_persists_across_reload(tmp_path):
    reg = ModelRegistry(models_path=tmp_path / "models.json", keys_path=tmp_path / "keys.json")
    reg.delete_models([m["id"] for m in reg.list_models()])
    assert reg.list_models() == []
    reg.reload()
    assert reg.list_models() == []


def test_find_and_prune_ghost_models(tmp_path):
    reg = ModelRegistry(models_path=tmp_path / "models.json", keys_path=tmp_path / "keys.json")
    reg.delete_models([m["id"] for m in reg.list_models()])
    reg.add_model({"id": "ghost_ol", "provider": "ollama", "model_id": "missing:7b"})
    reg.add_model({"id": "real_ol", "provider": "ollama", "model_id": "qwen2.5:7b"})
    reg.add_model({"id": "ghost_cl", "provider": "anthropic", "model_id": "claude-3-5-sonnet"})
    reg.add_model({"id": "real_cl", "provider": "gemini", "model_id": "gemini-2.5-flash"})

    ghosts = reg.find_ghost_models(
        installed_ollama={"qwen2.5:7b"},
        api_keys={"GEMINI_API_KEY": "AIzaRealKey1234567890"},
    )
    assert {g["id"] for g in ghosts} == {"ghost_ol", "ghost_cl"}

    res = reg.prune_ghost_models(
        installed_ollama={"qwen2.5:7b"},
        api_keys={"GEMINI_API_KEY": "AIzaRealKey1234567890"},
    )
    assert res["removed_count"] == 2
    assert {m["id"] for m in reg.list_models()} == {"real_ol", "real_cl"}


def test_keyring_verified_roundtrip_scrubs_plaintext_file(tmp_path, monkeypatch):
    monkeypatch.delenv("OMNIAGENT_DISABLE_KEYRING", raising=False)
    keys_path = tmp_path / "keys.json"
    fake_kr = _FakeKeyring()
    reg = ModelRegistry(
        models_path=tmp_path / "models.json",
        keys_path=keys_path,
        use_keyring=True,
        keyring_module=fake_kr,
    )
    assert reg.get_key_storage_mode() == "keyring"

    reg.save_api_keys({"GEMINI_API_KEY": "AIzaSuperSecret999", "GROQ_API_KEY": "gsk_secret_123"})
    loaded = reg.load_api_keys()
    assert loaded["GEMINI_API_KEY"] == "AIzaSuperSecret999"
    assert loaded["GROQ_API_KEY"] == "gsk_secret_123"

    raw_on_disk = keys_path.read_text(encoding="utf-8")
    assert "AIzaSuperSecret999" not in raw_on_disk
    assert "gsk_secret_123" not in raw_on_disk
    assert json.loads(raw_on_disk) == {"__storage__": "keyring"}


def test_failing_keyring_falls_back_to_file_0600(tmp_path, monkeypatch):
    monkeypatch.delenv("OMNIAGENT_DISABLE_KEYRING", raising=False)
    keys_path = tmp_path / "keys.json"
    reg = ModelRegistry(
        models_path=tmp_path / "models.json",
        keys_path=keys_path,
        use_keyring=True,
        keyring_module=_FailKeyring(),
    )
    assert reg.get_key_storage_mode() == "file_0600"
    reg.save_api_keys({"OPENAI_API_KEY": "sk-proj-fallback-42"})
    assert reg.load_api_keys()["OPENAI_API_KEY"] == "sk-proj-fallback-42"
    mode = stat.S_IMODE(keys_path.stat().st_mode)
    assert mode == 0o600


def test_fresh_registry_offline_ollama_starts_empty_zero_ghosts(tmp_path):
    models_path = tmp_path / "models.json"
    keys_path = tmp_path / "keys.json"
    with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(None, "offline")):
        reg = ModelRegistry(models_path=models_path, keys_path=keys_path)
    assert reg.list_models() == []
    assert models_path.exists()
    assert json.loads(models_path.read_text(encoding="utf-8")) == []


def test_fresh_registry_discovers_only_installed_ollama_models(tmp_path):
    models_path = tmp_path / "models.json"
    keys_path = tmp_path / "keys.json"
    fake_tags = {"qwen2.5-coder:7b", "llama3:latest", "llama3"}
    with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(fake_tags, "api")):
        reg = ModelRegistry(models_path=models_path, keys_path=keys_path)
    models = reg.list_models()
    assert len(models) == 2
    assert {m["provider"] for m in models} == {"ollama"}
    assert {m["model_id"] for m in models} == {"llama3:latest", "qwen2.5-coder:7b"}
    assert all(m["id"].startswith("local-ollama-") for m in models)


def test_prune_unconfigured_builtins_cleans_legacy_preserves_custom(tmp_path):
    models_path = tmp_path / "models.json"
    keys_path = tmp_path / "keys.json"
    legacy = [
        {"id": "builtin-gemini-25-flash", "provider": "gemini", "model_id": "gemini-2.5-flash", "api_key_name": "GEMINI_API_KEY"},
        {"id": "builtin-groq-gpt-oss-120b", "provider": "groq", "model_id": "openai/gpt-oss-120b", "api_key_name": "GROQ_API_KEY"},
        {"id": "builtin-ollama-missing", "provider": "ollama", "model_id": "missing:7b"},
        {"id": "builtin-ollama-installed", "provider": "ollama", "model_id": "qwen2.5-coder:7b"},
        {"id": "custom-user-openai", "provider": "openai", "model_id": "gpt-4o", "api_key_name": "OPENAI_API_KEY"},
        {"id": "detected-anthropic", "provider": "anthropic", "model_id": "claude-sonnet-4", "api_key_name": "ANTHROPIC_API_KEY"},
    ]
    models_path.write_text(json.dumps(legacy), encoding="utf-8")
    reg = ModelRegistry(models_path=models_path, keys_path=keys_path)

    # Online Ollama: prunes unkeyed builtin cloud (groq) + uninstalled builtin ollama (missing)
    res_online = reg.prune_unconfigured_builtins(
        installed_ollama={"qwen2.5-coder:7b"},
        api_keys={"GEMINI_API_KEY": "AIzaValidKey123456"},
    )
    assert res_online["removed_count"] == 2
    assert {e["id"] for e in res_online["removed"]} == {"builtin-groq-gpt-oss-120b", "builtin-ollama-missing"}
    assert {m["id"] for m in reg.list_models()} == {
        "builtin-gemini-25-flash",
        "builtin-ollama-installed",
        "custom-user-openai",
        "detected-anthropic",
    }

    # Offline Ollama: keeps builtin-ollama-installed, still prunes unkeyed builtin-gemini-25-flash, preserves custom/detected
    res_offline = reg.prune_unconfigured_builtins(
        installed_ollama=None,
        ollama_checked=True,
        api_keys={},
    )
    assert res_offline["removed_count"] == 1
    assert res_offline["removed"][0]["id"] == "builtin-gemini-25-flash"
    assert {m["id"] for m in reg.list_models()} == {
        "builtin-ollama-installed",
        "custom-user-openai",
        "detected-anthropic",
    }

