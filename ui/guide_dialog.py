"""Scrollable in-app User Guide dialog (F1 / Guide toolbar button)."""

from __future__ import annotations

import webbrowser
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
)

from core.i18n import get_language, t
from core.paths import PROJECT_ROOT
from ui.theme_manager import configure_dialog_window, get_active_theme


def _build_quickstart_markdown(lang: str) -> str:
    if lang == "TR":
        return """# OmniAgent_IDE — Hızlı Başlangıç

1. **Başlatma (`./run.sh`):** Linux, macOS veya Windows Git Bash/WSL üzerinde `./run.sh` ile başlatın. Sağlık kontrolü: `./run.sh --doctor --json`.
2. **API Anahtarı & Yerel Modeller:** Üst çubuktan **`+ Add Key`** (`Ctrl+Shift+K`) ile Gemini (`AIza`), OpenRouter, OpenAI, Anthropic, Groq veya DeepSeek anahtarı ekleyin. Yerel Ollama modelleri için **`🧰 Araçlar ▾ → Model Öner`** (`Ctrl+H`) kullanın.
3. **Model Değiştirme & Silme:** Aktif modeli açılır listeden seçin; hemen yanındaki **`🗑️`** butonu veya sağ tık menüsüyle aktif modeli anında silebilirsiniz. Kullanılamayan modeller için **`🧰 Araçlar ▾ → Hayalet Modelleri Temizle`** çalıştırın.
4. **Yürütme Modları (daima İngilizce):** `Turbo` (tam otonom), `Full Ask` (diff/onaylı), `Read-Only` (çift katmanlı salt-okunur kilit).
5. **Sekmeler & Canlı Ayarlar:** `Chat` (akış + `Stop`, soldaki dosyaya çift tıklayınca `@dosya` referansı ekler), `Activity` (araç/yama/checkpoint akışı + `Rollback`), `Terminal`. Üst çubuktaki **`🌐 EN/TR`** veya **`⚙️ Ayarlar`** (`Ctrl+,`) ile dil, tema ve motor ayarlarını anında değiştirin.
6. **MCP & Kısayollar:** MCP sunucuları için `Ctrl+K`, Komut Paleti için `Ctrl+P`, Hızlı Eylemler için sol alttaki **`⚡ Hızlı Eylemler ▾`** (`Ctrl+W`/`Ctrl+J`/`Ctrl+U`/`Ctrl+B`), bu rehber için `F1`.
"""
    return """# OmniAgent_IDE — Quick Start

1. **Launch (`./run.sh`):** Start on Linux, macOS, or Windows Git Bash/WSL with `./run.sh`. Diagnostics: `./run.sh --doctor --json`.
2. **API Keys & Local Models:** Click **`+ Add Key`** (`Ctrl+Shift+K`) to auto-detect Gemini (`AIza`), OpenRouter, OpenAI, Anthropic, Groq, or DeepSeek keys. For local Ollama models, open **`🧰 Tools ▾ → Recommend Model`** (`Ctrl+H`).
3. **Switch & Delete Models:** Select a model from the Active Model dropdown. Click **`🗑️`** right next to it (or right-click the dropdown) to delete it immediately. Use **`🧰 Tools ▾ → Prune Ghost Models`** to clean missing/unkeyed entries.
4. **Execution Modes (always English):** `Turbo` (fully autonomous), `Full Ask` (diff/approval prompt), `Read-Only` (strict read-only lock).
5. **Workspace Tabs & Live Settings:** `Chat` (streaming + `Stop`, double-clicking a workspace file inserts an `@file` reference), `Activity` (tool/patch/checkpoint timeline + `Rollback`), `Terminal`. Switch language/theme/defaults live via **`🌐 EN/TR`** or **`⚙️ Settings`** (`Ctrl+,`).
6. **MCP & Shortcuts:** MCP servers `Ctrl+K`, Command Palette `Ctrl+P`, Quick Actions menu at bottom-left (`Ctrl+W`/`Ctrl+J`/`Ctrl+U`/`Ctrl+B`), this Guide `F1`.
"""


class GuideDialog(QDialog):
    """In-app scrollable documentation viewer displaying Quick Start and README.md."""

    def __init__(self, parent=None, guide_path: Path | None = None):
        super().__init__(parent)
        self.theme = get_active_theme()
        self.guide_path = Path(guide_path) if guide_path is not None else (PROJECT_ROOT / "README.md")
        self.setWindowTitle(t("guide_title"))
        self.resize(760, 580)
        configure_dialog_window(self, min_width=480, min_height=360)
        self._apply_theme()
        self._build_ui()

    def _apply_theme(self) -> None:
        p = self.theme
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {p['bg_main']};
                color: {p['text_primary']};
            }}
            QTabWidget::pane {{
                border: 1px solid {p['border']};
                background-color: {p['bg_surface']};
            }}
            QTabBar::tab {{
                background-color: {p['bg_button']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                padding: 6px 14px;
                margin-right: 2px;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
            }}
            QTabBar::tab:selected {{
                background-color: {p['bg_surface']};
                color: {p['text_strong']};
                font-weight: bold;
            }}
            QTextBrowser {{
                background-color: {p['bg_surface']};
                color: {p['text_primary']};
                border: none;
                padding: 10px;
                font-size: 13px;
            }}
            QPushButton {{
                background-color: {p['bg_button']};
                color: {p['text_strong']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                padding: 6px 16px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {p['bg_button_hover']};
            }}
            """
        )

    def _create_browser(self) -> QTextBrowser:
        browser = QTextBrowser(self)
        browser.setOpenExternalLinks(False)
        browser.setOpenLinks(False)
        browser.anchorClicked.connect(lambda url, b=browser: self._on_anchor_clicked(b, url))
        return browser

    @staticmethod
    def _on_anchor_clicked(browser: QTextBrowser, url: QUrl) -> None:
        raw = url.toString()
        if raw.startswith("#"):
            browser.scrollToAnchor(raw[1:])
            return
        if url.scheme().lower() in ("http", "https"):
            webbrowser.open(raw)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.tabs = QTabWidget(self)
        lang = get_language()
        quickstart_md = _build_quickstart_markdown(lang)

        self.browser_quickstart = self._create_browser()
        self.browser_quickstart.setMarkdown(quickstart_md)
        self.tabs.addTab(self.browser_quickstart, t("guide_tab_quickstart"))

        self.browser_full = self._create_browser()
        full_md = quickstart_md
        if self.guide_path.exists():
            try:
                content = self.guide_path.read_text(encoding="utf-8")
                if content.strip():
                    full_md = content
            except Exception:
                pass
        self.browser_full.setMarkdown(full_md)
        self.tabs.addTab(self.browser_full, t("guide_tab_full"))

        layout.addWidget(self.tabs, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_close = QPushButton(t("guide_btn_close"))
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        layout.addLayout(btn_row)
