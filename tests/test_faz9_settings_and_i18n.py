"""Faz 9 tests: Plan/Build/Core removal, spacious live tabbed Settings Center, EN/TR live toggle & unclipped inputs."""

from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QSpinBox

from core.i18n import get_language, set_language, t
from core.settings import SettingsManager
from ui.main_window import MainWindow
from ui.settings_dialog import SettingsDialog


def test_plan_build_core_removed_and_quick_language_toggle_live(qapp, isolated_data_dir):
    set_language("EN")
    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    mw = MainWindow(initial_workspace=str(isolated_data_dir), settings_manager=sm, mock_ai=True)
    try:
        # 1. Plan/Build/Core completely removed; Turbo / Full Ask / Read-Only remain English
        btn_texts = [b.text() for b in mw.findChildren(QPushButton)]
        for mode in ("Turbo", "Full Ask", "Read-Only"):
            assert mode in btn_texts
        for removed in ("Plan", "Build", "Core"):
            assert removed not in btn_texts
        assert not hasattr(mw.effort_slider, "workflow_group")
        assert not hasattr(mw.effort_slider, "workflow_mode_changed")

        # 2. Initial EN state across tabs & controls
        assert mw.btn_lang.text() == "🌐 EN"
        assert mw.workspace_tabs.tabText(0) == "💬 Chat"
        assert mw.workspace_tabs.tabText(1) == "📋 Activity"
        assert mw.workspace_tabs.tabText(2) == "💻 Terminal"
        assert mw.btn_settings.text() == "⚙️ Settings"
        assert mw.chat_panel.btn_send.text() == "Send"
        assert mw.chat_panel.btn_stop.text() == "⏹ Stop"
        assert mw.effort_slider.lbl_effort_text.text().startswith("Effort:")

        # 3. One-click live toggle EN -> TR updates every surface while keeping execution modes English
        new_lang = mw.toggle_language_live()
        assert new_lang == "TR"
        assert mw.btn_lang.text() == "🌐 TR"
        assert mw.btn_add_key.text() == "🔑 + Anahtar Ekle"
        assert t("rev_eng_title", lang="TR") == "Tersine Mühendislik"
        assert t("lbl_model_memory", lang="TR") == "Model Belleği:"
        assert t("mm_lbl_temp", lang="TR") == "Sıcaklık (Temperature):"
        assert mw.workspace_tabs.tabText(0) == "💬 Sohbet"
        assert mw.workspace_tabs.tabText(1) == "📋 Aktivite"
        assert mw.workspace_tabs.tabText(2) == "💻 Terminal"
        assert mw.btn_settings.text() == "⚙️ Ayarlar"
        assert mw.btn_guide.text() == "❓ Rehber"
        assert mw.chat_panel.btn_send.text() == "Gönder"
        assert mw.chat_panel.btn_stop.text() == "⏹ Durdur"
        assert mw.effort_slider.lbl_effort_text.text().startswith("Efor:")
        assert mw.workspace_tree.btn_new_chat.text() == "➕ Yeni Sohbet"
        assert "çalışma dizininde" in mw.terminal_panel.lbl_hint.text().lower()
        assert "Rollback" in mw.activity_panel.lbl_hint.text()
        # Execution modes remain exact English even in TR
        tr_btn_texts = [b.text() for b in mw.findChildren(QPushButton)]
        for mode in ("Turbo", "Full Ask", "Read-Only"):
            assert mode in tr_btn_texts

        # 4. Toggle back TR -> EN cleanly
        assert mw.toggle_language_live() == "EN"
        assert mw.workspace_tabs.tabText(0) == "💬 Chat"
        assert mw.workspace_tabs.tabText(1) == "📋 Activity"
        assert mw.btn_settings.text() == "⚙️ Settings"
        assert mw.chat_panel.btn_send.text() == "Send"
        assert mw.effort_slider.lbl_effort_text.text().startswith("Effort:")
    finally:
        mw.close()


def test_settings_dialog_spacious_tabbed_unclipped_live_and_rollback(qapp, isolated_data_dir):
    set_language("EN")
    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    dlg = SettingsDialog(sm)
    live_events = []
    dlg.live_settings_changed.connect(live_events.append)
    try:
        # 1. Spacious geometry (offscreen virtual screen is 800x600, clamped to ~752x552) & 3 categorized tabs
        assert dlg.width() >= 700 and dlg.height() >= 520
        assert dlg.minimumWidth() >= 640 and dlg.minimumHeight() >= 480
        assert dlg.tabs.count() == 3
        # QTabWidget tab titles use single '&' (never literal '&&'), while QPushButton keeps '&&'
        for idx in range(dlg.tabs.count()):
            assert "&&" not in dlg.tabs.tabText(idx)
            assert "&" in dlg.tabs.tabText(idx)
        assert "&&" in dlg.btn_save.text()  # "Save && Apply" renders cleanly without mnemonic

        # 2. All QComboBox / QLineEdit / QSpinBox inputs have min-height >= 32px (no vertical clipping)
        for widget in (
            list(dlg.findChildren(QComboBox))
            + list(dlg.findChildren(QLineEdit))
            + list(dlg.findChildren(QSpinBox))
        ):
            # Ignore internal QLineEdit inside QSpinBox / QComboBox
            if isinstance(widget, QLineEdit) and isinstance(widget.parent(), (QSpinBox, QComboBox)):
                continue
            assert widget.minimumHeight() >= 32, f"Input too short (clipping risk): {widget} ({widget.minimumHeight()}px)"

        # 3. Quick language toggle inside Settings updates tabs & emits live_settings_changed immediately
        dlg._toggle_language_quick()
        assert dlg.cmb_lang.currentData() == "TR"
        assert get_language() == "TR"
        for idx in range(dlg.tabs.count()):
            assert "&&" not in dlg.tabs.tabText(idx)
        assert dlg.tabs.tabText(0) == "🎨 Görünüm & Dil"
        assert dlg.tabs.tabText(1) == "🤖 Yapay Zekâ & Yürütme"
        assert dlg.tabs.tabText(2) == "⌨️ Kısayollar & Sistem"
        assert live_events and live_events[-1]["language"] == "TR"

        # 4. AI & Execution fields emit live changes
        dlg.cmb_default_effort.setCurrentIndex(dlg.cmb_default_effort.findData("High"))
        dlg.cmb_default_mode.setCurrentIndex(dlg.cmb_default_mode.findData("Full Ask"))
        dlg.chk_auto_verify.setChecked(True)
        assert live_events[-1]["default_effort"] == "High"
        assert live_events[-1]["default_execution_mode"] == "Full Ask"
        assert live_events[-1]["auto_verify_enabled"] is True

        # 5. Cancel rolls back to initial settings cleanly
        dlg.reject()
        assert get_language() == "EN"
        assert live_events[-1]["language"] == "EN"
        assert live_events[-1]["default_effort"] == "Medium"
        assert live_events[-1]["default_execution_mode"] == "Turbo"
        assert sm.get("language") == "EN"
    finally:
        dlg.close()

    # 6. Opening SettingsDialog while live language is TR honors get_language() without reverting to EN
    set_language("TR")
    dlg_sync = SettingsDialog(sm)
    try:
        assert dlg_sync.cmb_lang.currentData() == "TR"
        assert get_language() == "TR"
        assert dlg_sync.tabs.tabText(0) == "🎨 Görünüm & Dil"
    finally:
        dlg_sync.close()
    set_language("EN")

    # 6. Save persists new AI & Execution defaults atomically
    dlg2 = SettingsDialog(sm)
    try:
        dlg2.cmb_default_effort.setCurrentIndex(dlg2.cmb_default_effort.findData("Max"))
        dlg2.cmb_default_mode.setCurrentIndex(dlg2.cmb_default_mode.findData("Read-Only"))
        dlg2.chk_auto_verify.setChecked(True)
        dlg2._on_save_clicked()
        reloaded = SettingsManager(settings_path=isolated_data_dir / "settings.json").get_all()
        assert reloaded["default_effort"] == "Max"
        assert reloaded["default_execution_mode"] == "Read-Only"
        assert reloaded["auto_verify_enabled"] is True
    finally:
        dlg2.close()
