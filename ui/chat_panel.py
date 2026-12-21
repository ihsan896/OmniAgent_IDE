import html as html_lib
import re
from typing import Any, Dict, Optional
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QTextBrowser, 
                               QTextEdit, QPlainTextEdit, QPushButton, QHBoxLayout)
from PySide6.QtGui import QTextCursor
from PySide6.QtCore import Signal, Qt

from core.i18n import t
from ui.theme_manager import get_theme

class ChatPanel(QWidget):
    send_requested = Signal(str)
    stop_requested = Signal()
    refresh_requested = Signal()

    def __init__(self):
        super().__init__()
        self._theme: Dict[str, str] = get_theme("dark_obsidian")
        self._ui_font_family: str = "Segoe UI"
        self._ui_font_size: int = 13
        self._code_font_family: str = "Consolas"
        self._code_font_size: int = 12
        self._user_name: str = ""
        self._busy: bool = False
        self._stream_phase: str = ""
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
        if hasattr(self, "stream_preview"):
            self.stream_preview.setStyleSheet(f"""
                QPlainTextEdit {{
                    background-color: {p['bg_code']};
                    color: {p['text_primary']};
                    border: 1px solid {p['border']};
                    border-radius: 6px;
                    padding: 6px;
                    font-family: "{self._code_font_family}", Consolas, monospace;
                    font-size: {max(10, self._code_font_size - 1)}px;
                }}
            """)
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
        if hasattr(self, "btn_stop"):
            self.btn_stop.setText(t("btn_stop"))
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
        if hasattr(self, "btn_stop"):
            self.btn_stop.setText(t("btn_stop"))
            self.btn_stop.setStyleSheet(f"""
                QPushButton {{
                    background-color: #C62828;
                    color: #FFFFFF;
                    border-radius: 5px;
                    font-weight: bold;
                    font-size: {max(11, self._ui_font_size - 1)}px;
                }}
                QPushButton:hover {{
                    background-color: #E53935;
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

        # Live token streaming preview (hidden when idle, cleared on finish/stop)
        self.stream_preview = QPlainTextEdit()
        self.stream_preview.setReadOnly(True)
        self.stream_preview.setMaximumHeight(160)
        self.stream_preview.setStyleSheet(
            "QPlainTextEdit { background-color: #1B1E23; color: #D4D4D4; border: 1px solid #3C3C3C; "
            "border-radius: 6px; padding: 6px; font-family: Consolas, monospace; font-size: 12px; }"
        )
        self.stream_preview.hide()
        layout.addWidget(self.stream_preview)

        # Canlı Düşünme Göstergesi (Live Timer)
        from PySide6.QtWidgets import QLabel
        self.lbl_thinking = QLabel(t("thinking_default"))
        self.lbl_thinking.setStyleSheet("color: #4EC9B0; font-style: italic; font-size: 13px; font-weight: bold; margin-bottom: 2px;")
        self.lbl_thinking.hide()
        layout.addWidget(self.lbl_thinking)
        
        # Input Area
        input_layout = QHBoxLayout()
        self.input_box = QTextEdit()
        self.input_box.setFixedHeight(50)
        self.input_box.setPlaceholderText(t("input_placeholder"))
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
        
        self.btn_send = QPushButton(t("btn_send"))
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

        self.btn_stop = QPushButton(t("btn_stop"))
        self.btn_stop.setFixedHeight(50)
        self.btn_stop.setFixedWidth(80)
        self.btn_stop.setStyleSheet("""
            QPushButton {
                background-color: #C62828;
                color: white;
                border-radius: 5px;
                font-weight: bold;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #E53935;
            }
            QPushButton:disabled {
                background-color: #4D4D4D;
                color: #888888;
            }
        """)
        self.btn_stop.clicked.connect(self.stop_requested.emit)
        self.btn_stop.hide()
        input_layout.addWidget(self.btn_stop)

        layout.addLayout(input_layout)

    def begin_stream(self):
        self._stream_phase = ""
        self.stream_preview.clear()
        self.stream_preview.show()

    def append_stream_delta(self, kind: str, delta: str):
        if not delta:
            return
        if not self.stream_preview.isVisible():
            self.stream_preview.show()
        cursor = self.stream_preview.textCursor()
        cursor.movePosition(QTextCursor.End)
        if kind == "thinking_delta":
            if self._stream_phase != "thinking":
                prefix = "\n\n[thinking]\n" if self.stream_preview.toPlainText() else "[thinking]\n"
                cursor.insertText(prefix)
                self._stream_phase = "thinking"
        elif kind == "text_delta":
            if self._stream_phase == "thinking":
                cursor.insertText("\n\n─── [answer] ───\n")
            self._stream_phase = "text"
        cursor.insertText(str(delta))
        self.stream_preview.setTextCursor(cursor)
        self.stream_preview.ensureCursorVisible()

    def end_stream(self):
        self._stream_phase = ""
        self.stream_preview.clear()
        self.stream_preview.hide()

    def set_busy(self, busy: bool):
        """Toggles between active Send button and active Stop button while a request runs."""
        self._busy = bool(busy)
        if self._busy:
            self.btn_send.setEnabled(False)
            self.btn_send.hide()
            self.btn_stop.setEnabled(True)
            self.btn_stop.show()
            self.begin_stream()
        else:
            self.end_stream()
            self.btn_stop.setEnabled(False)
            self.btn_stop.hide()
            self.btn_send.setEnabled(True)
            self.btn_send.show()

    def send_message(self):
        if self._busy:
            return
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
            except Exception:
                pass
        else:
            from urllib.parse import urlparse
            import webbrowser

            parsed = urlparse(url_str)
            if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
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

        # Split text on dynamic backtick fences (``` or ````+ matching opening length)
        fence_re = re.compile(r'(?P<fence>`{3,})(?P<lang>[^\n]*)\n(?P<code>.*?)\n?(?P=fence)', re.DOTALL)
        formatted_text = ""
        cursor = 0
        for m in list(fence_re.finditer(text)) + [None]:
            plain_chunk = text[cursor:m.start()] if m is not None else text[cursor:]
            if plain_chunk:
                normal_text = html_lib.escape(plain_chunk)
                # Preserve inline code spans safely before bold/italic transforms
                code_spans = []
                def _stash_code(cm):
                    idx_c = len(code_spans)
                    code_spans.append(
                        f'<code style="background-color:{p["bg_code"]}; padding:1px 4px; border-radius:3px; {code_font_css}">{cm.group(1)}</code>'
                    )
                    return f"\x00CODE{idx_c}\x00"
                normal_text = re.sub(r'`([^`\n]+)`', _stash_code, normal_text)
                normal_text = re.sub(r'\*\*([^\s*](?:.*?[^\s*])?)\*\*', r'<b>\1</b>', normal_text)
                # Word-boundary-safe italic regex so *args, **kwargs, and C pointers stay intact
                normal_text = re.sub(r'(?<![\w*])\*([^\s*](?:[^*\n]*?[^\s*])?)\*(?![\w*])', r'<i>\1</i>', normal_text)
                for idx_c, span_html in enumerate(code_spans):
                    normal_text = normal_text.replace(f"\x00CODE{idx_c}\x00", span_html)
                normal_text = normal_text.replace("\n", "<br/>")
                formatted_text += normal_text

            if m is not None:
                lang = m.group("lang").strip()
                safe_lang = html_lib.escape(lang or "code")
                code = m.group("code").strip("\r\n")
                if has_pygments:
                    try:
                        lexer = get_lexer_by_name(lang, stripall=True) if lang else guess_lexer(code)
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
                cursor = m.end()

        safe_sender = html_lib.escape(str(sender))
        html = f'<div style="margin-bottom: 15px;">'
        html += f'<b style="color: {color}; font-size: {self._ui_font_size}px;">{safe_sender}</b>{time_display}<br/>'
        if thinking_html:
            html += thinking_html
        html += f'<div style="margin-top: 5px; margin-bottom: 15px;">{formatted_text}</div>'
        html += f'</div><hr style="border: 1px solid {p["border_subtle"]};"/>'

        self.browser.append(html)
        self.scroll_to_bottom()

    def reset_view_state(self):
        """Clears per-chat UI state (such as expanded <thinking> panels) on chat switch."""
        if hasattr(self, "expanded_thoughts"):
            self.expanded_thoughts.clear()

    def scroll_to_bottom(self):
        scroll_bar = self.browser.verticalScrollBar()
        scroll_bar.setValue(scroll_bar.maximum())

    def eventFilter(self, obj, event):
        if obj == self.input_box and event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key_Return or event.key() == Qt.Key_Enter:
                if event.modifiers() & Qt.ShiftModifier:
                    return False # QTextEdit standart newline eklesin
                else:
                    if not self._busy:
                        self.send_message()
                    return True # Olayı tüket, yeni satır eklenmesin
        return super().eventFilter(obj, event)
