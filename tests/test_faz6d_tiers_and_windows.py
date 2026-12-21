"""Offline Faz 6D tests: OpenRouter Free/Paid tier filtering, simplified AddKeyDialog & window flags."""

from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt

from core.catalog import CatalogManager
from core.i18n import set_language
from core.key_detector import fetch_provider_models
from core.mcp_manager import MCPManager
from core.model_registry import ModelRegistry
from core.settings import SettingsManager
from ui.add_key_dialog import AddKeyDialog
from ui.diff_preview_dialog import DiffPreviewDialog
from ui.guide_dialog import GuideDialog
from ui.hardware_recommender_dialog import HardwareRecommenderDialog
from ui.main_window import MainWindow
from ui.mcp_manager_dialog import MCPManagerDialog
from ui.model_manager_dialog import ModelManagerDialog
from ui.oobe_wizard import OOBEWizard
from ui.settings_dialog import SettingsDialog
from ui.tool_approval_dialog import ToolApprovalDialog


def _make_openrouter_mocks(auth_data: dict):
    models_payload = {
        "data": [
            {
                "id": "meta-llama/llama-3.3-70b-instruct:free",
                "name": "Llama 3.3 70B Free",
                "context_length": 131072,
                "created": 1740000000,
                "pricing": {"prompt": "0", "completion": "0"},
            },
            {
                "id": "deepseek/deepseek-r1-zero",
                "name": "DeepSeek R1 Zero-Priced",
                "context_length": 65536,
                "created": 1740000000,
                "pricing": {"prompt": "0.0", "completion": "0"},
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
            resp.json.return_value = {"data": auth_data}
        else:
            resp.json.return_value = models_payload
        return resp

    return fake_get


def test_openrouter_free_tier_filters_to_free_models_only():
    fake_get = _make_openrouter_mocks({"is_free_tier": True, "limit": 0, "limit_remaining": 0, "usage": 0})
    with patch("core.key_detector.requests.get", side_effect=fake_get):
        res = fetch_provider_models("openrouter", "sk-or-v1-freetest12345", timeout=2)
    assert res["success"] is True
    assert res["tier"] == "free"
    assert res["models"][0]["model_id"] == "openrouter/free"
    assert len(res["models"]) == 3
    assert all(m["is_free"] is True for m in res["models"])
    assert len(res["all_models"]) == 4

    # limit_remaining == 0 even when is_free_tier is False also treats as free tier
    fake_zero = _make_openrouter_mocks({"is_free_tier": False, "limit": 5.0, "limit_remaining": 0.0, "usage": 5.0})
    with patch("core.key_detector.requests.get", side_effect=fake_zero):
        res_zero = fetch_provider_models("openrouter", "sk-or-v1-zerotest12345", timeout=2)
    assert res_zero["tier"] == "free"
    assert res_zero["models"][0]["model_id"] == "openrouter/free"
    assert all(m["is_free"] is True for m in res_zero["models"])


def test_openrouter_paid_tier_returns_all_models():
    fake_get = _make_openrouter_mocks({"is_free_tier": False, "limit": 25.0, "limit_remaining": 18.5, "usage": 6.5})
    with patch("core.key_detector.requests.get", side_effect=fake_get):
        res = fetch_provider_models("openrouter", "sk-or-v1-paidtest12345", timeout=2)
    assert res["success"] is True
    assert res["tier"] == "paid"
    ids = {m["model_id"] for m in res["models"]}
    assert "openrouter/free" in ids
    assert "anthropic/claude-sonnet-4" in ids
    assert "meta-llama/llama-3.3-70b-instruct:free" in ids
    assert len(res["models"]) == 4


def test_add_key_dialog_hides_custom_url_and_toggles_paid_models(qapp, tmp_path):
    set_language("EN")
    with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(None, "offline")):
        reg = ModelRegistry(models_path=tmp_path / "models.json", keys_path=tmp_path / "keys.json")
    dlg = AddKeyDialog(reg)
    try:
        assert dlg.cb_advanced_endpoint.isChecked() is False
        assert dlg.custom_url_container.isHidden() is True
        assert dlg.inp_custom_url.isHidden() is True

        dlg.cb_advanced_endpoint.setChecked(True)
        assert dlg.custom_url_container.isHidden() is False
        assert dlg.inp_custom_url.isHidden() is False

        free_m = {
            "provider": "openrouter",
            "model_id": "llama:free",
            "display_name": "OpenRouter - Llama Free",
            "max_ctx": 131072,
            "is_free": True,
            "tier": "free",
        }
        paid_m = {
            "provider": "openrouter",
            "model_id": "anthropic/claude-sonnet-4",
            "display_name": "OpenRouter - Claude Sonnet 4",
            "max_ctx": 200000,
            "is_free": False,
            "tier": "paid",
        }
        dlg.populate_detection_result({
            "success": True,
            "provider": "openrouter",
            "provider_label": "OpenRouter",
            "api_key_name": "OPENROUTER_API_KEY",
            "tier": "free",
            "models": [free_m],
            "all_models": [free_m, paid_m],
        })
        assert dlg.lbl_tier_badge.isHidden() is False
        assert dlg.lbl_tier_badge.text() == "Free Tier"
        assert dlg.cb_show_paid.isHidden() is False
        assert dlg.list_models.count() == 1
        assert "[FREE]" in dlg.list_models.item(0).text()

        dlg.cb_show_paid.setChecked(True)
        assert dlg.list_models.count() == 2
        texts = [dlg.list_models.item(i).text() for i in range(dlg.list_models.count())]
        assert any("[PAID]" in t for t in texts)
    finally:
        dlg.close()


def test_all_windows_and_dialogs_are_resizable_minimizable_maximizable(qapp, isolated_data_dir):
    set_language("EN")
    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(None, "offline")):
        reg = ModelRegistry(models_path=isolated_data_dir / "models.json", keys_path=isolated_data_dir / "keys.json")
    cat = CatalogManager(catalog_path=isolated_data_dir / "catalog.json")
    mcp = MCPManager(servers_path=isolated_data_dir / "mcp.json")

    mw = MainWindow(initial_workspace=str(isolated_data_dir), settings_manager=sm, mock_ai=True)
    with patch.object(OOBEWizard, "_start_hardware_scan", return_value=None):
        oobe = OOBEWizard(sm, model_registry=reg, catalog_manager=cat)

    dialogs = [
        oobe,
        AddKeyDialog(reg),
        ModelManagerDialog(reg, catalog_manager=cat),
        HardwareRecommenderDialog(catalog_manager=cat, registry=reg),
        MCPManagerDialog(mcp_manager=mcp),
        SettingsDialog(sm),
        GuideDialog(),
        DiffPreviewDialog("Diff", "--- a\n+++ b\n"),
        ToolApprovalDialog("execute_terminal", {"command": "echo hi"}),
    ]

    try:
        # MainWindow checks
        mw_flags = mw.windowFlags()
        assert not (mw_flags & Qt.FramelessWindowHint)
        assert mw_flags & Qt.WindowMinimizeButtonHint
        assert mw_flags & Qt.WindowMaximizeButtonHint
        assert mw.isFullScreen() is False
        assert mw.minimumWidth() <= 700

        # OOBE + all dialogs
        for dlg in dialogs:
            flags = dlg.windowFlags()
            assert not (flags & Qt.FramelessWindowHint), type(dlg).__name__
            assert flags & Qt.WindowMinimizeButtonHint, type(dlg).__name__
            assert flags & Qt.WindowMaximizeButtonHint, type(dlg).__name__
            assert flags & Qt.WindowCloseButtonHint, type(dlg).__name__
            assert dlg.isFullScreen() is False, type(dlg).__name__
            assert dlg.isSizeGripEnabled() is True, type(dlg).__name__
            assert dlg.minimumWidth() <= 700, f"{type(dlg).__name__} minW={dlg.minimumWidth()}"
    finally:
        for dlg in dialogs:
            dlg.close()
        mw.close()
