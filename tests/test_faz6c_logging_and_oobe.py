"""Offline Faz 6C tests: `loglar/` rotating logger with secret redaction & OOBE persistence."""

import json
import logging
import stat
from unittest.mock import patch

from core.catalog import CatalogManager
from core.logger import LOGGER_NAME, setup_runtime_logging
from core.model_registry import ModelRegistry
from core.paths import LOGS_DIR
from core.settings import SettingsManager
from main import has_existing_user_data, should_run_oobe
from ui.oobe_wizard import OOBEWizard


def _close_runtime_handlers() -> None:
    logger = logging.getLogger(LOGGER_NAME)
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass


def test_paths_logs_dir_is_loglar():
    assert LOGS_DIR.name == "loglar"


def test_runtime_logger_creates_log_and_redacts_secrets(tmp_path):
    loglar_dir = tmp_path / "loglar"
    secrets = [
        "AIzaSyDummyGeminiSecretKey123456",
        "sk-or-v1-abcdef1234567890",
        "sk-ant-api03-secretvalue1234",
        "gsk_SecretGroqKey987654321",
        "sk-proj-OpenAISecretKey99999",
        "xai-SecretGrokKey123456",
    ]
    bearer_tok = "SuperSecretBearerTokenXYZ987"
    try:
        logger = setup_runtime_logging(logs_dir=loglar_dir, install_hooks=False)
        assert logger.propagate is False
        assert len(logger.handlers) == 1

        logger.info("Testing keys: %s", " | ".join(secrets))
        logger.warning("Authorization: Bearer %s", bearer_tok)
        logger.warning("Header Bearer %s", bearer_tok)
        try:
            raise RuntimeError(f"boom api_key={secrets[0]} token={bearer_tok}")
        except RuntimeError:
            logger.exception("Caught secret exception")

        for h in logger.handlers:
            h.flush()

        log_file = loglar_dir / "omniagent_ide.log"
        assert log_file.exists()
        assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
        text = log_file.read_text(encoding="utf-8")
        assert "runtime logging initialized" in text
        assert "[REDACTED]" in text
        for secret in (*secrets, bearer_tok):
            assert secret not in text, f"Secret leaked to log: {secret}"
    finally:
        _close_runtime_handlers()


def test_oobe_close_and_reject_persist_onboarding_0600(qapp, tmp_path):
    for action in ("close", "reject"):
        sub = tmp_path / action
        sub.mkdir()
        settings_path = sub / "settings.json"
        sm = SettingsManager(settings_path=settings_path)
        assert sm.is_onboarding_completed() is False

        with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(None, "offline")):
            reg = ModelRegistry(models_path=sub / "models.json", keys_path=sub / "keys.json")
        cat = CatalogManager(catalog_path=sub / "catalog.json")

        with patch.object(OOBEWizard, "_start_hardware_scan", return_value=None):
            wiz = OOBEWizard(sm, model_registry=reg, catalog_manager=cat, fullscreen=False)
            if action == "close":
                wiz.close()
            else:
                wiz.reject()

        assert settings_path.exists()
        assert stat.S_IMODE(settings_path.stat().st_mode) == 0o600
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        assert saved["onboarding_completed"] is True
        assert sm.is_onboarding_completed() is True


def test_should_run_oobe_respects_existing_cache_and_force_flags(tmp_path):
    # 1. Fresh empty cache -> run OOBE
    c_empty = tmp_path / "empty_cache"
    c_empty.mkdir()
    sm1 = SettingsManager(settings_path=c_empty / "settings.json")
    assert has_existing_user_data(c_empty) is False
    assert should_run_oobe(sm1, cache_dir=c_empty) is True

    # 2. Empty models.json ([]) alone -> still fresh
    (c_empty / "models.json").write_text("[]", encoding="utf-8")
    assert has_existing_user_data(c_empty) is False
    assert should_run_oobe(sm1, cache_dir=c_empty) is True

    # 3. Populated keys.json -> skip OOBE & mark onboarding completed
    c_keys = tmp_path / "keys_cache"
    c_keys.mkdir()
    (c_keys / "keys.json").write_text(json.dumps({"GEMINI_API_KEY": "AIzaDemo123456"}), encoding="utf-8")
    sm2 = SettingsManager(settings_path=c_keys / "settings.json")
    assert should_run_oobe(sm2, cache_dir=c_keys) is False
    assert sm2.is_onboarding_completed() is True

    # 4. Non-empty models.json -> skip OOBE
    c_models = tmp_path / "models_cache"
    c_models.mkdir()
    (c_models / "models.json").write_text(json.dumps([{"id": "local-ollama-qwen"}]), encoding="utf-8")
    sm3 = SettingsManager(settings_path=c_models / "settings.json")
    assert should_run_oobe(sm3, cache_dir=c_models) is False
    assert sm3.is_onboarding_completed() is True

    # 5. Existing chats/*.json -> skip OOBE
    c_chats = tmp_path / "chats_cache"
    (c_chats / "chats").mkdir(parents=True)
    (c_chats / "chats" / "chat_1.json").write_text("{}", encoding="utf-8")
    sm4 = SettingsManager(settings_path=c_chats / "settings.json")
    assert should_run_oobe(sm4, cache_dir=c_chats) is False
    assert sm4.is_onboarding_completed() is True

    # 6. force_oobe (--reset-onboarding / --factory-reset) -> always run OOBE
    assert should_run_oobe(sm4, force_oobe=True, cache_dir=c_chats) is True
    assert should_run_oobe(sm4, mock_ai=True, force_oobe=True, cache_dir=c_chats) is False
