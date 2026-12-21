"""Offscreen Faz 6 tests: active model deletion, simplified Tools/Quick Actions menus, and GuideDialog."""

from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from core.i18n import set_language
from core.model_registry import ModelRegistry
from core.settings import SettingsManager
from ui.guide_dialog import GuideDialog
from ui.main_window import MainWindow
from ui.theme_manager import apply_settings_to_app, get_theme


def test_active_model_deletion_and_empty_state(qapp, isolated_data_dir):
    set_language("EN")
    reg = ModelRegistry()
    reg.delete_models([m["id"] for m in reg.list_models()])
    m1 = reg.add_model({
        "display_name": "Alpha Local",
        "provider": "ollama",
        "model_id": "qwen2.5-coder:3b",
    })
    m2 = reg.add_model({
        "display_name": "Beta Local",
        "provider": "ollama",
        "model_id": "qwen3:8b",
    })

    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    mw = MainWindow(initial_workspace=str(isolated_data_dir), settings_manager=sm, mock_ai=True)
    try:
        assert mw.model_combo.count() == 2
        assert mw.btn_delete_model.isEnabled() is True
        assert mw.model_combo.contextMenuPolicy() == Qt.CustomContextMenu

        # Cancelling confirmation leaves models intact
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            assert mw.delete_active_model(confirm=True) is False
        assert len(mw.agent.model_registry.list_models()) == 2

        # Confirming deletion removes active model and switches to remaining model
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            assert mw.delete_active_model(confirm=True) is True
        remaining = mw.agent.model_registry.list_models()
        assert len(remaining) == 1
        assert remaining[0]["id"] == m2["id"]
        assert mw.model_combo.currentData(Qt.UserRole) == m2["id"]
        assert mw.agent.active_model_entry_id == m2["id"]
        assert mw.btn_delete_model.isEnabled() is True

        # Deleting the last model leaves safe placeholder & disables delete button
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            assert mw.delete_active_model(confirm=True) is True
        assert mw.agent.model_registry.list_models() == []
        assert mw.model_combo.count() == 1
        assert mw.model_combo.currentData(Qt.UserRole) is None
        assert mw.agent.active_model_entry_id is None
        assert mw.btn_delete_model.isEnabled() is False

        # Deleting when already empty is a safe no-op
        assert mw.delete_active_model(confirm=False) is False
        assert m1["id"] != m2["id"]
    finally:
        mw.close()


def test_simplified_toolbar_tools_menu_and_quick_actions(qapp, isolated_data_dir):
    set_language("EN")
    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    mw = MainWindow(initial_workspace=str(isolated_data_dir), settings_manager=sm, mock_ai=True)
    try:
        # Simplified top toolbar widgets
        assert hasattr(mw, "btn_delete_model")
        assert hasattr(mw, "btn_add_key")
        assert hasattr(mw, "btn_manage_models")
        assert hasattr(mw, "btn_tools")
        assert hasattr(mw, "btn_settings")
        assert hasattr(mw, "btn_guide")
        assert not hasattr(mw, "btn_hw_recommend")
        assert not hasattr(mw, "btn_mcp")
        assert not hasattr(mw.effort_slider, "lbl_fast")
        assert not hasattr(mw.effort_slider, "lbl_smart")

        # Tools dropdown holds 4 non-separator actions
        tool_actions = [a for a in mw.tools_menu.actions() if not a.isSeparator()]
        assert len(tool_actions) == 4
        assert mw.act_hw_recommend in tool_actions
        assert mw.act_mcp_manager in tool_actions
        assert mw.act_prune_ghosts in tool_actions
        assert mw.act_cmd_palette in tool_actions

        # WorkspaceTree Quick Actions dropdown holds 4 actions
        assert hasattr(mw.workspace_tree, "btn_quick_actions")
        quick_actions = [a for a in mw.workspace_tree.quick_actions_menu.actions() if not a.isSeparator()]
        assert len(quick_actions) == 4
        assert mw.workspace_tree.act_web in quick_actions
        assert mw.workspace_tree.act_reverse in quick_actions
        assert mw.workspace_tree.act_ocr in quick_actions
        assert mw.workspace_tree.act_git in quick_actions

        # F1 guide shortcut registered
        assert mw.shortcut_guide.key().toString() == "F1"

        # Prune Ghost Models quick action wired cleanly (no ghosts)
        with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=({"qwen2.5-coder:3b"}, "api")):
            mw.agent.model_registry.delete_models([m["id"] for m in mw.agent.model_registry.list_models()])
            mw.agent.model_registry.add_model({
                "display_name": "Installed Local",
                "provider": "ollama",
                "model_id": "qwen2.5-coder:3b",
            })
            with patch.object(QMessageBox, "information"):
                assert mw.prune_ghost_models_quick() == 0
    finally:
        mw.close()


def test_guide_dialog_en_tr_and_light_clean(qapp):
    tr_chars = set("çğıöşüÇĞİÖŞÜ")

    # EN + Light Clean theme compliance
    light = get_theme("light_clean")
    apply_settings_to_app(qapp, {"theme": "light_clean", "language": "EN"})
    set_language("EN")
    dlg_en = GuideDialog()
    try:
        assert dlg_en.tabs.count() == 2
        assert not (set(dlg_en.windowTitle()) & tr_chars)
        assert not (set(dlg_en.tabs.tabText(0)) & tr_chars)
        assert not (set(dlg_en.tabs.tabText(1)) & tr_chars)
        assert not (set(dlg_en.btn_close.text()) & tr_chars)
        assert "Quick Start" in dlg_en.browser_quickstart.toPlainText()
        assert "README.md" in dlg_en.tabs.tabText(1)
        assert "OmniAgent_IDE" in dlg_en.browser_full.toPlainText()
        assert "Prune Ghost Models" in dlg_en.browser_full.toPlainText()
        qss = dlg_en.styleSheet()
        assert light["bg_main"] in qss
        assert "#1E1E1E" not in qss
        assert "#141414" not in qss
        assert "#262626" not in qss
    finally:
        dlg_en.close()

    # TR quick-start content
    set_language("TR")
    dlg_tr = GuideDialog()
    try:
        assert "Hızlı Başlangıç" in dlg_tr.browser_quickstart.toPlainText()
        assert "Kullanım Rehberi" in dlg_tr.windowTitle()
    finally:
        dlg_tr.close()
        apply_settings_to_app(qapp, {"theme": "dark_obsidian", "language": "EN"})
        set_language("EN")
