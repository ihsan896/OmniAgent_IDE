import html as html_lib
import re
from typing import Any, Dict, Optional
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QTextBrowser, 
                               QTextEdit, QPushButton, QHBoxLayout)
from PySide6.QtCore import Signal, Qt

from core.i18n import t
from ui.theme_manager import get_theme

class ChatPanel(QWidget):
    send_requested = Signal(str)
    refresh_requested = Signal()

    def __init__(self):
        super().__init__()
        self._theme: Dict[str, str] = get_theme("dark_obsidian")
        self._ui_font_family: str = "Segoe UI"
        self._ui_font_size: int = 13
        self._code_font_family: str = "Consolas"
        self._code_font_size: int = 12
        self._user_name: str = ""
        self.init_ui()

    def get_user_display_name(self) -> str:
        return self._user_name.strip() or t("user_default_name")

    def apply_personalization(self, settings: Dict[str, Any], theme: Optional[Dict[str, str]] = None):
        """Tema, UI/kod yazı tipi, kullanıcı adı ve dili yeniden başlatmadan canlı uygular."""
        self._theme = dict(theme or get_theme(settings.get("theme", "dark_obsidian")))
        self._ui_font_family = str(settings.get("ui_font_family", "Segoe UI") or "Segoe UI").replace('"', "")
        self._ui_font_size = int(settings.get("ui_font_size", 13))
        self._code_font_family = str(settings.get("code_font_family", "Consolas") or "Consolas").replace('"', "")
        self._code_font_size = int(settings.get("code_font_size", 12))
        self._user_name = str(settings.get("user_name", "") or "").strip()

        p = self._theme
        self.browser.setStyleSheet(f"""
            QTextBrowser {{
                background-color: transparent;
                color: {p['text_primary']};
                border: none;
                font-family: "{self._ui_font_family}", "Segoe UI", Inter, sans-serif;
                font-size: {self._ui_font_size}px;
            }}
        """)
        self.lbl_thinking.setStyleSheet(
            f"color: {p['assistant_color']}; font-style: italic; font-size: {max(11, self._ui_font_size - 1)}px; "
            f"font-weight: bold; margin-bottom: 2px;"
        )
        self.input_box.setPlaceholderText(t("input_placeholder"))
        self.input_box.setStyleSheet(f"""
            QTextEdit {{
                background-color: {p['bg_input']};
                color: {p['text_strong']};
                border: 1px solid {p['border']};
                border-radius: 12px;
                padding: 12px;
                font-family: "{self._ui_font_family}", "Segoe UI", sans-serif;
                font-size: {self._ui_font_size}px;
            }}
        """)
        self.btn_send.setText(t("btn_send"))
        self.btn_send.setStyleSheet(f"""
            QPushButton {{
                background-color: {p['accent']};
                color: #FFFFFF;
                border-radius: 5px;
                font-weight: bold;
                font-size: {max(11, self._ui_font_size - 1)}px;
            }}
            QPushButton:hover {{
                background-color: {p['accent_hover']};
            }}
            QPushButton:disabled {{
                background-color: {p['bg_button']};
                color: {p['text_muted']};
            }}
        """)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        
        # Message Display
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.anchorClicked.connect(self.on_anchor_clicked)
        self.browser.setStyleSheet("""
            QTextBrowser {
                background-color: transparent;
                color: #D4D4D4;
                border: none;
                font-family: 'Segoe UI', Inter, sans-serif;
                font-size: 14px;
            }
        """)
        layout.addWidget(self.browser, stretch=4)
        
        # Canlı Düşünme Göstergesi (Live Timer)
        from PySide6.QtWidgets import QLabel
        self.lbl_thinking = QLabel("OmniAgent_İDE düşünüyor...")
        self.lbl_thinking.setStyleSheet("color: #4EC9B0; font-style: italic; font-size: 13px; font-weight: bold; margin-bottom: 2px;")
        self.lbl_thinking.hide()
        layout.addWidget(self.lbl_thinking)
        
        # Input Area
        input_layout = QHBoxLayout()
        self.input_box = QTextEdit()
        self.input_box.setFixedHeight(50)
        self.input_box.setPlaceholderText("Mesajınızı yazın... (Göndermek için Enter, Alt satır için Shift+Enter)")
        self.input_box.setStyleSheet("""
            QTextEdit {
                background-color: #2F3336;
                color: #FFFFFF;
                border: 1px solid #555555;
                border-radius: 12px;
                padding: 12px;
                font-size: 14px;
            }
        """)
        self.input_box.installEventFilter(self)
        input_layout.addWidget(self.input_box)
        
        self.btn_send = QPushButton("Gönder")
        self.btn_send.setFixedHeight(50)
        self.btn_send.setFixedWidth(80)
        self.btn_send.setStyleSheet("""
            QPushButton {
                background-color: #0E639C;
                color: white;
                border-radius: 5px;
                font-weight: bold;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #1177BB;
            }
            QPushButton:disabled {
                background-color: #4D4D4D;
                color: #888888;
            }
        """)
        self.btn_send.clicked.connect(self.send_message)
        input_layout.addWidget(self.btn_send)
        
        layout.addLayout(input_layout)

    def send_message(self):
        text = self.input_box.toPlainText().strip()
        if text:
            self.append_message(self.get_user_display_name(), text, is_user=True)
            self.input_box.clear()
            self.send_requested.emit(text)

    def append_message(self, sender: str, text: str, is_user: bool = False, allow_html: bool = False):
        p = self._theme
        color = p["user_color"] if is_user else p["assistant_color"]
        safe_sender = html_lib.escape(str(sender))

        if allow_html and not is_user:
            formatted_text = text.replace("\n", "<br/>")
        else:
            formatted_text = html_lib.escape(str(text)).replace("\n", "<br/>")

        html = f'<div style="margin-bottom: 10px;">'
        html += f'<b style="color: {color}; font-size: {self._ui_font_size}px;">{safe_sender}</b><br/>'
        html += f'<div style="margin-top: 5px; margin-bottom: 15px;">{formatted_text}</div>'
        html += f'</div><hr style="border: 1px solid {p["border_subtle"]};"/>'

        self.browser.append(html)
        self.scroll_to_bottom()
        
    def on_anchor_clicked(self, url):
        url_str = url.toString()
        if url_str.startswith("thought:"):
            try:
                msg_id = int(url_str.split(":")[1])
                if not hasattr(self, 'expanded_thoughts'):
                    self.expanded_thoughts = set()
                if msg_id in self.expanded_thoughts:
                    self.expanded_thoughts.remove(msg_id)
                else:
                    self.expanded_thoughts.add(msg_id)
                self.refresh_requested.emit()
            except:
                pass
        else:
            import webbrowser
            webbrowser.open(url_str)

    def append_markdown(self, sender: str, text: str, msg_id: int = -1):
        if not hasattr(self, 'expanded_thoughts'):
            self.expanded_thoughts = set()

        p = self._theme
        color = p["assistant_color"]
        code_font_css = f"font-family: '{self._code_font_family}', Consolas, monospace; font-size: {self._code_font_size}px;"

        # Gerçek zaman bilgisini (meta_time) yakala
        meta_time_match = re.search(r'<meta_time>(.*?)</meta_time>', text)
        time_str = ""
        time_display = ""
        if meta_time_match:
            try:
                seconds = float(meta_time_match.group(1))
                if seconds >= 60:
                    mins = int(seconds // 60)
                    secs = int(seconds % 60)
                    time_str = f"{mins}m {secs}s" if t("thinking_duration") == "thinking time" else f"{mins} dk {secs} sn"
                else:
                    time_str = f"{int(seconds)}s" if t("thinking_duration") == "thinking time" else f"{int(seconds)} saniye"
                safe_time = html_lib.escape(time_str)
                time_display = f' <span style="color:{p["text_muted"]}; font-size:12px;">({t("thinking_duration")}: {safe_time})</span>'
            except Exception:
                pass
            text = text.replace(meta_time_match.group(0), "")

        # Thinking (Claude, DeepSeek-R1 ve Antigravity) bloğunu yakala
        thinking_match = re.search(r'<(?:thinking|think|reasoning)>(.*?)</(?:thinking|think|reasoning)>', text, re.DOTALL)
        thinking_html = ""
        if thinking_match:
            thought_content = thinking_match.group(1).strip()
            safe_content = html_lib.escape(thought_content).replace("\n", "<br/>")

            time_suffix = f' ({html_lib.escape(time_str)})' if time_str else ''
            if msg_id in self.expanded_thoughts:
                thinking_html = f'''
                <div style="margin-bottom: 12px; background-color: {p['bg_thinking']}; border: 1px solid {p['assistant_color']}; border-radius: 6px; padding: 8px 12px;">
                    <a href="thought:{msg_id}" style="color: {p['assistant_color']}; text-decoration: none; font-size: 12px; font-weight: bold;">
                        {t("thinking_collapse")}{time_suffix}
                    </a>
                    <div style="border-left: 2px solid {p['assistant_color']}; padding-left: 10px; margin-top: 8px; color: {p['text_primary']}; font-style: italic; font-size: 12px; line-height: 1.5;">
                        {safe_content}
                    </div>
                </div>
                '''
            else:
                thinking_html = f'''
                <div style="margin-bottom: 12px; background-color: {p['bg_thinking']}; border: 1px solid {p['border']}; border-radius: 6px; padding: 6px 12px;">
                    <a href="thought:{msg_id}" style="color: {p['assistant_color']}; text-decoration: none; font-size: 12px; font-weight: bold;">
                        {t("thinking_expand")}{time_suffix}
                    </a>
                </div>
                '''
            text = text.replace(thinking_match.group(0), "")

        try:
            from pygments import highlight
            from pygments.lexers import get_lexer_by_name, guess_lexer
            from pygments.formatters import HtmlFormatter
            has_pygments = True
        except ImportError:
            has_pygments = False

        # Metni kod blokları ve normal metin olarak ayır
        parts = re.split(r'(```.*?\n.*?```)', text, flags=re.DOTALL)

        formatted_text = ""
        for part in parts:
            if part.startswith("```") and part.endswith("```"):
                match = re.match(r'```(.*?)\n(.*)```', part, re.DOTALL)
                if match:
                    lang = match.group(1).strip()
                    safe_lang = html_lib.escape(lang or "code")
                    code = match.group(2).strip()

                    if has_pygments:
                        try:
                            if lang:
                                lexer = get_lexer_by_name(lang, stripall=True)
                            else:
                                lexer = guess_lexer(code)
                        except Exception:
                            from pygments.lexers import get_lexer_by_name
                            lexer = get_lexer_by_name("text", stripall=True)

                        pyg_style = p.get("pygments_style", "monokai")
                        try:
                            formatter = HtmlFormatter(style=pyg_style, noclasses=True)
                        except Exception:
                            formatter = HtmlFormatter(style="monokai", noclasses=True)
                        highlighted_code = highlight(code, lexer, formatter)

                        header = f'<div style="background-color: {p["bg_code_header"]}; padding: 4px 10px; font-size: 11px; color: {p["text_muted"]}; border-bottom: 1px solid {p["border"]}; {code_font_css}">{safe_lang}</div>'
                        formatted_text += f'<div style="background-color: {p["bg_code"]}; border: 1px solid {p["border"]}; border-radius: 4px; margin: 15px 0;">{header}<div style="padding: 10px; overflow-x: auto; {code_font_css}">{highlighted_code}</div></div>'
                    else:
                        code_html = html_lib.escape(code)
                        formatted_text += f'<div style="background-color: {p["bg_code"]}; border: 1px solid {p["border"]}; padding: 10px; border-radius: 5px; margin: 15px 0;"><pre style="color: {p["text_primary"]}; {code_font_css}">{code_html}</pre></div>'
            else:
                normal_text = html_lib.escape(part)
                normal_text = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', normal_text)
                normal_text = re.sub(r'\*(.*?)\*', r'<i>\1</i>', normal_text)
                normal_text = normal_text.replace("\n", "<br/>")
                formatted_text += normal_text

        safe_sender = html_lib.escape(str(sender))
        html = f'<div style="margin-bottom: 15px;">'
        html += f'<b style="color: {color}; font-size: {self._ui_font_size}px;">{safe_sender}</b>{time_display}<br/>'
        if thinking_html:
            html += thinking_html
        html += f'<div style="margin-top: 5px; margin-bottom: 15px;">{formatted_text}</div>'
        html += f'</div><hr style="border: 1px solid {p["border_subtle"]};"/>'

        self.browser.append(html)
        self.scroll_to_bottom()

    def scroll_to_bottom(self):
        scroll_bar = self.browser.verticalScrollBar()
        scroll_bar.setValue(scroll_bar.maximum())

    def eventFilter(self, obj, event):
        if obj == self.input_box and event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key_Return or event.key() == Qt.Key_Enter:
                if event.modifiers() & Qt.ShiftModifier:
                    return False # QTextEdit standart newline eklesin
                else:
                    self.send_message()
                    return True # Olayı tüket, yeni satır eklenmesin
        return super().eventFilter(obj, event)
