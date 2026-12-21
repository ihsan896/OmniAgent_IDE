"""
OmniAgent_İDE - Workspace Ağacı ve Sohbet Geçmişi Paneli (WorkspaceTree)
Sürüm: 3.0 (Manual Host PC Workspace & Multi-Mode Edition)
Özellikler:
- Açılışta otomatik dizin yükleme KAPALIDIR (Workspace başlangıçta boştur).
- Kullanıcı '📂 Open' butonuyla geçerli bir dizin seçene kadar dosya listelenmez.
- Yürütme modu (Turbo / Full Ask / Read-Only) bağımsızlığı: Workspace boş olsa dahi izinli araçlar çalışır.
"""

import os
import json
from typing import Optional

from PySide6.QtWidgets import (QSizePolicy, 
    QWidget, QVBoxLayout, QTreeView, QLabel,
    QPushButton, QHBoxLayout, QListWidget, QListWidgetItem, QMenu
)
from PySide6.QtWidgets import QFileSystemModel
from PySide6.QtCore import Qt, Signal, QModelIndex

from core.i18n import t
from core.paths import CHATS_DIR as _CHATS_PATH

# Mutlak ve PyInstaller frozen-uyumlu chats dizini
CHATS_DIR = str(_CHATS_PATH)


class WorkspaceTree(QWidget):
    # Sohbet silme isteğini MainWindow'a iletmek için sinyal
    delete_chat_requested = Signal(str)   # chat_id

    def __init__(self, root_path: Optional[str] = None):
        super().__init__()
        # Başlangıçta self.root = None (Manuel dizin seçilene kadar boş)
        self.root: Optional[str] = None
        self.root_path: Optional[str] = None
        
        self.init_ui()

        # Eğer dışarıdan geçerli bir dizin argümanı gelirse yükle, yoksa boş bırak
        if root_path and os.path.exists(root_path) and os.path.isdir(root_path):
            self.set_root(root_path)
        else:
            self.clear_workspace()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self.setStyleSheet("background-color: #161616; color: #D4D4D4; border: none;")

        # New Chat Butonu
        self.btn_new_chat = QPushButton(t("new_chat"))
        self.btn_new_chat.setStyleSheet("""
            QPushButton {
                background-color: #2F3336;
                color: #FFFFFF;
                border-radius: 6px;
                padding: 8px;
                font-size: 13px;
                font-weight: bold;
                text-align: left;
                padding-left: 10px;
            }
            QPushButton:hover { background-color: #3C4043; }
        """)
        layout.addWidget(self.btn_new_chat)
        layout.addSpacing(15)

        # Recent Chats Bölümü
        self.chat_title = QLabel(t("recent_chats"))
        self.chat_title.setStyleSheet(
            "font-weight: bold; font-size: 11px; padding: 2px; color: #888888; letter-spacing: 1px;"
        )
        layout.addWidget(self.chat_title)

        self.chat_list = QListWidget()
        self.chat_list.setStyleSheet("""
            QListWidget { background-color: #161616; color: #D4D4D4; border: none; outline: none; }
            QListWidget::item { padding: 6px; border-radius: 4px; margin-bottom: 2px; }
            QListWidget::item:selected { background-color: #2A2D2E; }
            QListWidget::item:hover { background-color: #202020; }
        """)
        self.chat_list.setFixedHeight(160)
        
        # Sağ tık menüsü
        self.chat_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.chat_list.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.chat_list)
        layout.addSpacing(10)

        # Workspace Başlık + Open Folder
        top_layout = QHBoxLayout()
        self.workspace_title = QLabel(t("workspace_title"))
        self.workspace_title.setStyleSheet(
            "font-weight: bold; font-size: 11px; padding: 2px; color: #888888; letter-spacing: 1px;"
        )
        self.btn_open_folder = QPushButton(t("open_folder"))
        self.btn_open_folder.setToolTip(t("open_folder_tooltip"))
        self.btn_open_folder.setStyleSheet("""
            QPushButton { background-color: transparent; color: #CCCCCC; border: none; padding: 2px 5px; }
            QPushButton:hover { background-color: #333333; border-radius: 4px; }
        """)
        top_layout.addWidget(self.workspace_title)
        top_layout.addStretch()
        top_layout.addWidget(self.btn_open_folder)
        layout.addLayout(top_layout)

        # Boş Workspace Durum Bilgilendirme Etiketi (Açılışta gösterilir)
        self.lbl_empty_workspace = QLabel(t("empty_workspace"))
        self.lbl_empty_workspace.setAlignment(Qt.AlignCenter)
        self.lbl_empty_workspace.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.lbl_empty_workspace.setStyleSheet("""
            QLabel {
                color: #666666;
                font-size: 11px;
                font-style: italic;
                padding: 30px 10px;
                background-color: #1A1A1A;
                border: 1px dashed #333333;
                border-radius: 6px;
            }
        """)
        layout.addWidget(self.lbl_empty_workspace)

        # File System Model & Tree View
        self.model = QFileSystemModel()
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setStyleSheet("""
            QTreeView { background-color: #161616; color: #D4D4D4; border: none; outline: none; }
            QTreeView::item { padding: 4px; border-radius: 4px; }
            QTreeView::item:selected { background-color: #2A2D2E; }
            QTreeView::item:hover { background-color: #202020; }
            QHeaderView::section { background-color: #161616; color: #888888; border: none; }
        """)
        self.tree.setColumnHidden(1, True)
        self.tree.setColumnHidden(2, True)
        self.tree.setColumnHidden(3, True)
        self.tree.setHeaderHidden(True)
        self.tree.setVisible(False)  # Başlangıçta gizli
        layout.addWidget(self.tree)

        
        # Compact Quick Actions dropdown (replaces 4 bottom buttons)
        self.btn_quick_actions = QPushButton(t("btn_quick_actions"))
        self.btn_quick_actions.setToolTip(t("btn_quick_actions_tooltip"))
        self.btn_quick_actions.setStyleSheet(self._btn_style())

        self.quick_actions_menu = QMenu(self)
        self.act_web = self.quick_actions_menu.addAction(f"🌐 {t('btn_web')}")
        self.act_reverse = self.quick_actions_menu.addAction(f"🔬 {t('btn_rev_eng')}")
        self.act_ocr = self.quick_actions_menu.addAction(f"🖼️ {t('btn_ocr')}")
        self.act_git = self.quick_actions_menu.addAction(f"📦 {t('btn_git')}")
        self.btn_quick_actions.setMenu(self.quick_actions_menu)
        layout.addWidget(self.btn_quick_actions)

    def apply_personalization(self, settings: dict, theme: dict):
        """Dil ve tema değişikliklerini sol panele yeniden başlatmadan anında uygular."""
        from core.i18n import t

        p = theme
        self.setStyleSheet(f"background-color: {p['bg_sidebar']}; color: {p['text_primary']}; border: none;")
        self.btn_new_chat.setText(t("new_chat"))
        self.btn_new_chat.setStyleSheet(f"""
            QPushButton {{
                background-color: {p['bg_button']};
                color: {p['text_strong']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                padding: 8px;
                font-size: 13px;
                font-weight: bold;
                text-align: left;
                padding-left: 10px;
            }}
            QPushButton:hover {{ background-color: {p['bg_button_hover']}; }}
        """)
        self.chat_title.setText(t("recent_chats"))
        self.chat_title.setStyleSheet(
            f"font-weight: bold; font-size: 11px; padding: 2px; color: {p['text_muted']}; letter-spacing: 1px;"
        )
        self.workspace_title.setText(t("workspace_title"))
        self.workspace_title.setStyleSheet(
            f"font-weight: bold; font-size: 11px; padding: 2px; color: {p['text_muted']}; letter-spacing: 1px;"
        )
        self.btn_open_folder.setText(t("open_folder"))
        self.btn_open_folder.setToolTip(t("open_folder_tooltip"))
        self.btn_open_folder.setStyleSheet(f"""
            QPushButton {{ background-color: transparent; color: {p['text_primary']}; border: none; padding: 2px 5px; }}
            QPushButton:hover {{ background-color: {p['bg_button_hover']}; border-radius: 4px; }}
        """)
        self.lbl_empty_workspace.setText(t("empty_workspace"))
        self.lbl_empty_workspace.setStyleSheet(f"""
            QLabel {{
                color: {p['text_muted']};
                font-size: 11px;
                font-style: italic;
                padding: 30px 10px;
                background-color: {p['bg_surface']};
                border: 1px dashed {p['border']};
                border-radius: 6px;
            }}
        """)
        self.chat_list.setStyleSheet(f"""
            QListWidget {{ background-color: {p['bg_sidebar']}; color: {p['text_primary']}; border: none; outline: none; }}
            QListWidget::item {{ padding: 6px; border-radius: 4px; margin-bottom: 2px; }}
            QListWidget::item:selected {{ background-color: {p['bg_selection']}; }}
            QListWidget::item:hover {{ background-color: {p['bg_surface']}; }}
        """)
        self.tree.setStyleSheet(f"""
            QTreeView {{ background-color: {p['bg_sidebar']}; color: {p['text_primary']}; border: none; outline: none; }}
            QTreeView::item {{ padding: 4px; border-radius: 4px; }}
            QTreeView::item:selected {{ background-color: {p['bg_selection']}; }}
            QTreeView::item:hover {{ background-color: {p['bg_surface']}; }}
            QHeaderView::section {{ background-color: {p['bg_sidebar']}; color: {p['text_muted']}; border: none; }}
        """)
        btn_qss = f"""
            QPushButton {{
                background-color: {p['bg_button']}; color: {p['text_primary']};
                border: 1px solid {p['border']}; border-radius: 4px; padding: 6px 8px;
                font-weight: bold; text-align: left;
            }}
            QPushButton:hover {{ background-color: {p['bg_button_hover']}; }}
        """
        menu_qss = f"""
            QMenu {{
                background-color: {p['bg_surface']}; color: {p['text_primary']};
                border: 1px solid {p['border']}; padding: 4px;
            }}
            QMenu::item {{ padding: 5px 12px; border-radius: 3px; }}
            QMenu::item:selected {{ background-color: {p['bg_selection']}; }}
        """
        self.btn_quick_actions.setText(t("btn_quick_actions"))
        self.btn_quick_actions.setToolTip(t("btn_quick_actions_tooltip"))
        self.btn_quick_actions.setStyleSheet(btn_qss)
        self.quick_actions_menu.setStyleSheet(menu_qss)
        self.act_web.setText(f"🌐 {t('btn_web')}")
        self.act_reverse.setText(f"🔬 {t('btn_rev_eng')}")
        self.act_ocr.setText(f"🖼️ {t('btn_ocr')}")
        self.act_git.setText(f"📦 {t('btn_git')}")
        self.refresh_chat_list()

    def _btn_style(self):
        return """
            QPushButton {
                background-color: #333333; color: #CCCCCC;
                border: 1px solid #444444; border-radius: 3px; padding: 5px;
            }
            QPushButton:hover { background-color: #444444; }
        """

    # ──────────────────────────────────────────
    # WORKSPACE VE DİZİN YÖNETİMİ
    # ──────────────────────────────────────────
    def set_root(self, path: str):
        """
        Sadece geçerli ve mevcut bir dizin verildiğinde workspace ağacını yükler.
        Geçersiz yollarda workspace'i boşaltır.
        """
        if path and os.path.exists(path) and os.path.isdir(path):
            abs_path = os.path.abspath(path)
            self.root = abs_path
            self.root_path = abs_path
            self.model.setRootPath(abs_path)
            self.tree.setRootIndex(self.model.index(abs_path))
            self.tree.setVisible(True)
            self.lbl_empty_workspace.setVisible(False)
            print(f"[WorkspaceTree] Çalışma dizini yüklendi: {self.root}")
        else:
            self.clear_workspace()

    def clear_workspace(self):
        """Workspace'i tamamen boşaltır, hiçbir dosya göstermez."""
        self.root = None
        self.root_path = None
        self.tree.setRootIndex(QModelIndex())
        self.tree.setVisible(False)
        self.lbl_empty_workspace.setVisible(True)
        print("[WorkspaceTree] Workspace alanı temizlendi (boş mod).")

    def refresh(self):
        """Workspace'i tazeler. Eğer self.root boşsa hiçbir şey göstermez."""
        if not self.root or not os.path.exists(self.root) or not os.path.isdir(self.root):
            self.clear_workspace()
            return
        self.set_root(self.root)

    # ──────────────────────────────────────────
    # SOHBET LİSTESİ
    # ──────────────────────────────────────────
    def refresh_chat_list(self):
        """cache/chats klasöründen sohbetleri yükle (mutlak yol)."""
        self.chat_list.clear()
        if not os.path.exists(CHATS_DIR):
            os.makedirs(CHATS_DIR, exist_ok=True)

        files = [f for f in os.listdir(CHATS_DIR) if f.endswith(".json")]
        files.sort(key=lambda x: os.path.getmtime(os.path.join(CHATS_DIR, x)), reverse=True)

        for f_name in files:
            path = os.path.join(CHATS_DIR, f_name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                chat_id = data.get("chat_id", "")
                title   = data.get("title") or t("new_chat_title")
                if not chat_id:
                    continue
                item = QListWidgetItem(f"💬 {title}")
                item.setData(100, chat_id)
                self.chat_list.addItem(item)
            except Exception:
                pass

        if self.chat_list.count() == 0:
            from core.i18n import t
            placeholder = QListWidgetItem(t("no_chats"))
            placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable & ~Qt.ItemIsEnabled)
            placeholder.setForeground(Qt.darkGray)
            self.chat_list.addItem(placeholder)

    def _show_context_menu(self, position):
        from core.i18n import t
        item = self.chat_list.itemAt(position)
        if not item:
            return
        chat_id = item.data(100)
        if not chat_id:
            return

        menu = QMenu(self)
        delete_action = menu.addAction(t("delete_chat"))
        action = menu.exec(self.chat_list.mapToGlobal(position))
        if action == delete_action:
            self.delete_chat_requested.emit(chat_id)
