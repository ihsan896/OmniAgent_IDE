"""
OmniAgent_IDE - Canlı Tema (QSS) ve Yazı Tipi Motoru (ui/theme_manager.py)
Sürüm: 1.0
Tanım:
- 4 profesyonel tema profili: Dark Obsidian, Midnight Cyber, Nord Slate, Light Clean.
- Ayrı UI fontu + Kod bloğu (Pygments) fontu/boyutu yönetimi.
- Ayarlar değiştiğinde yeniden başlatma gerektirmeden tüm QApplication ve aktif pencereye anında uygulanır.
"""

from typing import Any, Dict, Tuple

from PySide6.QtGui import QFont

THEMES: Dict[str, Dict[str, str]] = {
    "dark_obsidian": {
        "name": "Dark Obsidian",
        "bg_main": "#1E1E1E",
        "bg_sidebar": "#161616",
        "bg_surface": "#252526",
        "bg_input": "#2F3336",
        "bg_button": "#333333",
        "bg_button_hover": "#444444",
        "bg_selection": "#2A2D2E",
        "bg_code": "#272822",
        "bg_code_header": "#1A1A1A",
        "bg_thinking": "#1A1D20",
        "border": "#3C3C3C",
        "border_subtle": "#333333",
        "text_primary": "#D4D4D4",
        "text_strong": "#FFFFFF",
        "text_muted": "#888888",
        "accent": "#0E639C",
        "accent_hover": "#1177BB",
        "user_color": "#569CD6",
        "assistant_color": "#4EC9B0",
        "error_color": "#FF6B6B",
        "pygments_style": "monokai",
    },
    "midnight_cyber": {
        "name": "Midnight Cyber",
        "bg_main": "#0D1117",
        "bg_sidebar": "#090D12",
        "bg_surface": "#161B22",
        "bg_input": "#1C2330",
        "bg_button": "#1F2937",
        "bg_button_hover": "#2D3B4E",
        "bg_selection": "#1F3044",
        "bg_code": "#11161F",
        "bg_code_header": "#0A0E14",
        "bg_thinking": "#101924",
        "border": "#263344",
        "border_subtle": "#1E2937",
        "text_primary": "#D8E6F2",
        "text_strong": "#F0F8FF",
        "text_muted": "#7C93AA",
        "accent": "#0088CC",
        "accent_hover": "#00A6E8",
        "user_color": "#38BDF8",
        "assistant_color": "#00E5FF",
        "error_color": "#FF5C77",
        "pygments_style": "native",
    },
    "nord_slate": {
        "name": "Nord Slate",
        "bg_main": "#2E3440",
        "bg_sidebar": "#242933",
        "bg_surface": "#3B4252",
        "bg_input": "#434C5E",
        "bg_button": "#434C5E",
        "bg_button_hover": "#4C566A",
        "bg_selection": "#4C566A",
        "bg_code": "#272C36",
        "bg_code_header": "#21262E",
        "bg_thinking": "#292F3A",
        "border": "#4C566A",
        "border_subtle": "#3B4252",
        "text_primary": "#E5E9F0",
        "text_strong": "#ECEFF4",
        "text_muted": "#9AA5B8",
        "accent": "#5E81AC",
        "accent_hover": "#81A1C1",
        "user_color": "#81A1C1",
        "assistant_color": "#88C0D0",
        "error_color": "#BF616A",
        "pygments_style": "nord",
    },
    "light_clean": {
        "name": "Light Clean",
        "bg_main": "#F5F7FA",
        "bg_sidebar": "#EAEEF4",
        "bg_surface": "#FFFFFF",
        "bg_input": "#FFFFFF",
        "bg_button": "#E2E8F0",
        "bg_button_hover": "#CBD5E1",
        "bg_selection": "#DBEAFE",
        "bg_code": "#F8FAFC",
        "bg_code_header": "#E2E8F0",
        "bg_thinking": "#EEF2F7",
        "border": "#CBD5E1",
        "border_subtle": "#DCE3EC",
        "text_primary": "#1E293B",
        "text_strong": "#0F172A",
        "text_muted": "#64748B",
        "accent": "#0E639C",
        "accent_hover": "#1177BB",
        "user_color": "#1D4ED8",
        "assistant_color": "#0F766E",
        "error_color": "#DC2626",
        "pygments_style": "default",
    },
}


_ACTIVE_THEME_ID: str = "dark_obsidian"


def get_active_theme_id() -> str:
    return _ACTIVE_THEME_ID


def get_active_theme() -> Dict[str, str]:
    return get_theme(_ACTIVE_THEME_ID)


def get_theme(theme_id: str) -> Dict[str, str]:
    key = str(theme_id or "dark_obsidian").strip().lower()
    return dict(THEMES.get(key, THEMES["dark_obsidian"]))


def list_theme_choices() -> list[Tuple[str, str]]:
    return [(k, v["name"]) for k, v in THEMES.items()]


def build_app_qss(theme_id: str, ui_font_family: str = "Segoe UI", ui_font_size: int = 13) -> str:
    """Seçilen tema profili ve UI fontuna göre tam QApplication QSS üretir."""
    p = get_theme(theme_id)
    safe_font = str(ui_font_family or "Segoe UI").replace('"', "").replace("'", "")
    size = max(9, min(int(ui_font_size), 24))
    return f"""
        QMainWindow, QDialog {{
            background-color: {p['bg_main']};
            color: {p['text_primary']};
            font-family: "{safe_font}", "Segoe UI", Inter, sans-serif;
            font-size: {size}px;
        }}
        QWidget {{
            color: {p['text_primary']};
            font-family: "{safe_font}", "Segoe UI", Inter, sans-serif;
        }}
        QSplitter::handle {{
            background-color: {p['border_subtle']};
        }}
        QLabel {{
            color: {p['text_primary']};
        }}
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
            background-color: {p['bg_surface']};
            color: {p['text_strong']};
            border: 1px solid {p['border']};
            border-radius: 5px;
            padding: 5px 10px;
            min-height: 32px;
        }}
        QPlainTextEdit {{
            background-color: {p['bg_surface']};
            color: {p['text_strong']};
            border: 1px solid {p['border']};
            border-radius: 5px;
            padding: 6px 8px;
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 24px;
            border-left: 1px solid {p['border_subtle']};
        }}
        QComboBox QAbstractItemView {{
            background-color: {p['bg_surface']};
            color: {p['text_strong']};
            selection-background-color: {p['accent']};
            selection-color: #FFFFFF;
            outline: 0;
        }}
        QComboBox QAbstractItemView::item {{
            min-height: 26px;
            padding: 4px 8px;
        }}
        QCheckBox {{
            spacing: 8px;
            color: {p['text_primary']};
        }}
        QGroupBox {{
            border: 1px solid {p['border']};
            border-radius: 6px;
            margin-top: 12px;
            padding: 12px 10px 10px 10px;
            font-weight: bold;
            color: {p['text_strong']};
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            subcontrol-position: top left;
            padding: 0 6px;
            color: {p['assistant_color']};
        }}
        QTabWidget::pane {{
            border: 1px solid {p['border']};
            background-color: {p['bg_main']};
        }}
        QTabBar::tab {{
            background-color: {p['bg_surface']};
            color: {p['text_primary']};
            padding: 8px 16px;
            border: 1px solid {p['border']};
            border-bottom: none;
        }}
        QTabBar::tab:selected {{
            background-color: {p['accent']};
            color: #FFFFFF;
            font-weight: bold;
        }}
        QMenu {{
            background-color: {p['bg_surface']};
            color: {p['text_primary']};
            border: 1px solid {p['border']};
            border-radius: 6px;
            padding: 4px;
        }}
        QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
        QMenu::item:selected {{ background-color: {p['accent']}; color: #FFFFFF; }}
    """


def apply_settings_to_app(app, settings: Dict[str, Any], window=None) -> Dict[str, str]:
    """
    Tema, UI fontu, kod fontu ve dili yeniden başlatma gerektirmeden anında uygular.
    """
    from core.i18n import set_language

    global _ACTIVE_THEME_ID
    set_language(settings.get("language", "EN"))
    theme_id = settings.get("theme", "dark_obsidian")
    _ACTIVE_THEME_ID = str(theme_id or "dark_obsidian").strip().lower()
    ui_font_family = settings.get("ui_font_family", "Segoe UI")
    ui_font_size = int(settings.get("ui_font_size", 13))
    theme = get_theme(theme_id)

    if app is not None:
        app.setFont(QFont(ui_font_family, ui_font_size))
        app.setStyleSheet(build_app_qss(theme_id, ui_font_family, ui_font_size))

    if window is not None and hasattr(window, "apply_personalization"):
        window.apply_personalization(settings, theme)

    return theme


def clamp_window_to_screen(widget, desired_w: int, desired_h: int) -> None:
    """Clamps initial window size to the primary screen's availableGeometry when available."""
    try:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if avail.width() > 0 and avail.height() > 0:
                w = min(int(desired_w), max(widget.minimumWidth(), int(avail.width() * 0.94)))
                h = min(int(desired_h), max(widget.minimumHeight(), int(avail.height() * 0.92)))
                widget.resize(w, h)
                return
    except Exception:
        pass
    widget.resize(int(desired_w), int(desired_h))


def configure_dialog_window(dialog, *, min_width: int = 420, min_height: int = 320) -> None:
    """
    Ensures every QDialog is movable, resizable, minimizable, maximizable, and closable
    with a size grip and safe screen-clamped initial geometry.
    """
    from PySide6.QtCore import Qt

    flags = (dialog.windowFlags() & ~Qt.FramelessWindowHint) | (
        Qt.Window
        | Qt.WindowMinimizeButtonHint
        | Qt.WindowMaximizeButtonHint
        | Qt.WindowCloseButtonHint
    )
    dialog.setWindowFlags(flags)
    if hasattr(dialog, "setSizeGripEnabled"):
        dialog.setSizeGripEnabled(True)
    dialog.setMinimumSize(int(min_width), int(min_height))
    cur = dialog.size()
    clamp_window_to_screen(dialog, max(cur.width(), min_width), max(cur.height(), min_height))
