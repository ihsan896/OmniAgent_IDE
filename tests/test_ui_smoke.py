"""Offscreen Qt UI smoke tests for MainWindow, Stop button, ModelManagerDialog & --mock-ai."""

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QAbstractItemView, QLabel, QListWidget, QPushButton, QTabWidget

from core.i18n import set_language
from core.model_registry import ModelRegistry
from core.settings import SettingsManager
from ui.main_window import MainWindow
from ui.model_manager_dialog import ModelManagerDialog


def test_mainwindow_and_model_manager_offscreen_en(qapp, isolated_data_dir):
    set_language("EN")
    reg = ModelRegistry()
    reg.delete_models([m["id"] for m in reg.list_models()])
    assert reg.list_models() == []

    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    mw = MainWindow(initial_workspace=str(isolated_data_dir), settings_manager=sm, mock_ai=True)
    try:
        assert mw.windowTitle() == "OmniAgent_IDE"
        assert mw.workspace_tabs.count() == 3
        assert mw.workspace_tabs.currentIndex() == 0
        assert mw.workspace_tabs.tabText(0) == "💬 Chat"
        assert mw.workspace_tabs.tabText(1) == "📋 Activity"
        assert mw.workspace_tabs.tabText(2) == "💻 Terminal"
        assert not hasattr(mw, "code_editor")
        assert mw.activity_panel is not None and mw.terminal_panel is not None
        assert mw.activity_panel.lbl_hint.text().strip()
        assert mw.terminal_panel.lbl_hint.text().strip()

        # Stop button toggles cleanly via set_busy()
        assert mw.chat_panel.btn_send.isHidden() is False
        assert mw.chat_panel.btn_stop.isHidden() is True
        mw.chat_panel.set_busy(True)
        assert mw.chat_panel.btn_send.isHidden() is True
        assert mw.chat_panel.btn_stop.isHidden() is False
        mw.chat_panel.set_busy(False)
        assert mw.chat_panel.btn_send.isHidden() is False
        assert mw.chat_panel.btn_stop.isHidden() is True

        # Exact English execution modes only (Plan/Build/Core removed in Faz 9)
        all_btn_texts = [b.text() for b in mw.findChildren(QPushButton)]
        for mode in ("Turbo", "Full Ask", "Read-Only"):
            assert mode in all_btn_texts
        for removed in ("Plan", "Build", "Core"):
            assert removed not in all_btn_texts

        # Zero Turkish character leaks in EN MainWindow labels/buttons
        tr_chars = set("çğıöşüÇĞİÖŞÜ")
        for w in list(mw.findChildren(QPushButton)) + list(mw.findChildren(QLabel)):
            txt = w.text()
            if "Türkçe" not in txt:
                assert not (set(txt) & tr_chars), f"Turkish leak: {txt!r}"

        # ModelManagerDialog checks
        dlg = ModelManagerDialog(registry=reg, parent=mw)
        try:
            assert dlg.windowTitle() == "⚙️ Models & API Manager"
            assert hasattr(dlg, "btn_prune_ghosts")
            assert not (set(dlg.btn_prune_ghosts.text()) & tr_chars)
            ext_lists = [
                lw for lw in dlg.findChildren(QListWidget)
                if lw.selectionMode() == QAbstractItemView.ExtendedSelection
            ]
            assert ext_lists
            for tabs in dlg.findChildren(QTabWidget):
                for i in range(tabs.count()):
                    assert not (set(tabs.tabText(i)) & tr_chars)
        finally:
            dlg.close()

        # End-to-end --mock-ai message through AgentWorker
        loop = QEventLoop()
        mw.process_message("smoke test prompt")
        QTimer.singleShot(3000, loop.quit)

        def _poll():
            if mw._worker is None and mw.chat_panel._busy is False:
                loop.quit()
            else:
                QTimer.singleShot(25, _poll)

        QTimer.singleShot(25, _poll)
        loop.exec()
        html = mw.chat_panel.browser.toHtml()
        assert "Mock AI" in html
    finally:
        mw.close()
