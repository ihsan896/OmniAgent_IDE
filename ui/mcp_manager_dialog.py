"""
OmniAgent_İDE - Evrensel MCP Sunucu ve Araç Yönetim Penceresi (ui/mcp_manager_dialog.py)
Sürüm: 1.0
Özellikler:
- Aktif tema ve TR/EN dil desteğiyle MCP sunucu ekleme/düzenleme/silme, aktif/pasif yapma.
- Tek tık Siber Güvenlik & Tersine Mühendislik şablonları:
  Ghidra MCP, Frida MCP, Radare2 MCP, HexStrike AI, WireMCP.
- Arka planda canlı bağlantı & araç keşfi (`🔍 Araçları Keşfet`) ve araç başına
  `auto` / `read_only` / `mutating` izin sınıfı yapılandırması.
"""

import json
import shlex
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.i18n import t
from core.mcp_manager import (
    MCPManager,
    MCP_SERVER_TEMPLATES,
    classify_mcp_tool_access,
    make_qualified_tool_name,
)
from ui.theme_manager import get_theme

_RETIRED_MCP_WORKERS: List[QThread] = []


def _retire_mcp_worker(worker: Optional[QThread]) -> None:
    if worker is None:
        return
    try:
        worker.setParent(None)
    except Exception:
        pass
    if worker not in _RETIRED_MCP_WORKERS:
        _RETIRED_MCP_WORKERS.append(worker)

    def _cleanup(w=worker):
        if w in _RETIRED_MCP_WORKERS:
            _RETIRED_MCP_WORKERS.remove(w)
        try:
            w.deleteLater()
        except Exception:
            pass

    try:
        worker.finished.connect(_cleanup)
    except Exception:
        pass
    if not worker.isRunning():
        _cleanup()


class MCPDiscoverWorker(QThread):
    """MCP sunucusuna bağlanıp initialize + tools/list keşfini arka planda yürütür."""

    discovered = Signal(dict)

    def __init__(self, manager: MCPManager, server_id: str, cwd: Optional[str] = None):
        super().__init__()
        self.manager = manager
        self.server_id = server_id
        self.cwd = cwd
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        res = self.manager.discover_server_tools(
            self.server_id,
            cwd=self.cwd,
            cancel_event=self.cancel_event,
        )
        self.discovered.emit(res)


class MCPManagerDialog(QDialog):
    """Evrensel MCP sunucuları, hazır siber güvenlik şablonları ve araç izin yönetim penceresi."""

    mcp_updated = Signal()

    def __init__(
        self,
        mcp_manager: MCPManager,
        theme_id: str = "dark_obsidian",
        workspace_dir: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.mcp_manager = mcp_manager
        self.theme = get_theme(theme_id)
        self.workspace_dir = workspace_dir
        self._editing_id: Optional[str] = None
        self._discover_worker: Optional[MCPDiscoverWorker] = None

        self.setWindowTitle(t("mcp_dialog_title"))
        self.resize(980, 640)
        self._apply_theme_styles()
        self._init_ui()
        self._load_servers_list()

    def _apply_theme_styles(self):
        p = self.theme
        self.setStyleSheet(f"""
            QDialog {{ background-color: {p['bg_main']}; color: {p['text_primary']}; }}
            QListWidget, QTableWidget {{
                background-color: {p['bg_sidebar']};
                color: {p['text_primary']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                gridline-color: {p['border_subtle']};
            }}
            QListWidget::item {{ padding: 6px 8px; border-radius: 4px; }}
            QListWidget::item:selected {{ background-color: {p['accent']}; color: #FFFFFF; }}
            QHeaderView::section {{
                background-color: {p['bg_surface']};
                color: {p['text_strong']};
                padding: 5px;
                border: 1px solid {p['border_subtle']};
                font-weight: bold;
            }}
            QLineEdit, QComboBox, QSpinBox {{
                background-color: {p['bg_surface']};
                color: {p['text_strong']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                padding: 4px 8px;
            }}
            QPushButton {{
                background-color: {p['bg_button']};
                color: {p['text_strong']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
            }}
            QPushButton:hover {{ background-color: {p['bg_button_hover']}; }}
        """)

    def _init_ui(self):
        p = self.theme
        root = QVBoxLayout(self)
        root.setSpacing(8)

        lbl_head = QLabel(t("mcp_header"))
        lbl_head.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {p['text_strong']};")
        root.addWidget(lbl_head)

        lbl_sub = QLabel(t("mcp_subtitle"))
        lbl_sub.setWordWrap(True)
        lbl_sub.setStyleSheet(f"font-size: 12px; color: {p['text_muted']};")
        root.addWidget(lbl_sub)

        splitter = QSplitter(Qt.Horizontal)

        # Sol Panel: Sunucu Listesi + Tek Tık Siber Güvenlik Şablonları
        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 6, 0)

        lbl_list = QLabel(t("mcp_servers_list"))
        lbl_list.setStyleSheet("font-weight: bold;")
        left_lay.addWidget(lbl_list)

        self.list_servers = QListWidget()
        self.list_servers.currentItemChanged.connect(self._on_server_selected)
        left_lay.addWidget(self.list_servers, 1)

        crud_row = QHBoxLayout()
        self.btn_new = QPushButton(t("mcp_new_server"))
        self.btn_new.setStyleSheet(f"background-color: {p['accent']}; color: #FFFFFF;")
        self.btn_new.clicked.connect(self._prepare_new_server)

        self.btn_delete = QPushButton(t("mcp_delete_server"))
        self.btn_delete.setStyleSheet("background-color: #8B2626; color: #FFFFFF;")
        self.btn_delete.clicked.connect(self._delete_selected_server)
        crud_row.addWidget(self.btn_new)
        crud_row.addWidget(self.btn_delete)
        left_lay.addLayout(crud_row)

        lbl_tpl = QLabel(t("mcp_templates_lbl"))
        lbl_tpl.setStyleSheet(f"margin-top: 8px; font-weight: bold; color: {p['assistant_color']};")
        left_lay.addWidget(lbl_tpl)

        tpl_row = QHBoxLayout()
        self.cmb_template = QComboBox()
        for key, tpl in MCP_SERVER_TEMPLATES.items():
            self.cmb_template.addItem(tpl["name"], key)
        self.btn_add_template = QPushButton(t("mcp_add_template"))
        self.btn_add_template.clicked.connect(self._add_selected_template)
        tpl_row.addWidget(self.cmb_template, 2)
        tpl_row.addWidget(self.btn_add_template, 1)
        left_lay.addLayout(tpl_row)

        splitter.addWidget(left)

        # Sağ Panel: Sunucu Yapılandırma Formu + Keşfedilen Araçlar & İzin Tablosu
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(8, 0, 0, 0)

        self.lbl_form_mode = QLabel(t("mcp_form_new"))
        self.lbl_form_mode.setStyleSheet(f"font-weight: bold; color: {p['assistant_color']}; font-size: 13px;")
        right_lay.addWidget(self.lbl_form_mode)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        self.inp_name = QLineEdit()
        self.inp_name.setPlaceholderText("Ghidra MCP / Frida MCP / Custom")
        form.addRow(t("mcp_lbl_name"), self.inp_name)

        self.cb_enabled = QCheckBox(t("mcp_lbl_enabled"))
        self.cb_enabled.setChecked(True)
        form.addRow("", self.cb_enabled)

        self.cmb_transport = QComboBox()
        self.cmb_transport.addItem("stdio (Local Subprocess)", "stdio")
        self.cmb_transport.addItem("HTTP-SSE / Streamable HTTP", "http")
        self.cmb_transport.currentIndexChanged.connect(self._on_transport_changed)
        form.addRow(t("mcp_lbl_transport"), self.cmb_transport)

        self.inp_command = QLineEdit()
        self.inp_command.setPlaceholderText("python3 / uvx / npx / node")
        form.addRow(t("mcp_lbl_command"), self.inp_command)

        self.inp_args = QLineEdit()
        self.inp_args.setPlaceholderText("bridge_mcp_ghidra.py --ghidra-server http://127.0.0.1:8080/")
        form.addRow(t("mcp_lbl_args"), self.inp_args)

        self.inp_cwd = QLineEdit()
        self.inp_cwd.setPlaceholderText("Opsiyonel: MCP betiğinin bulunduğu klasör (boşsa aktif workspace)")
        form.addRow(t("mcp_lbl_cwd"), self.inp_cwd)

        self.inp_env = QLineEdit()
        self.inp_env.setPlaceholderText('{"TOKEN": "..."}')
        form.addRow(t("mcp_lbl_env"), self.inp_env)

        self.inp_url = QLineEdit()
        self.inp_url.setPlaceholderText("http://127.0.0.1:8080/mcp")
        form.addRow(t("mcp_lbl_url"), self.inp_url)

        self.inp_headers = QLineEdit()
        self.inp_headers.setPlaceholderText('{"Authorization": "Bearer ..."}')
        form.addRow(t("mcp_lbl_headers"), self.inp_headers)

        self.spn_timeout = QSpinBox()
        self.spn_timeout.setRange(2, 600)
        self.spn_timeout.setValue(45)
        form.addRow(t("mcp_lbl_timeout"), self.spn_timeout)

        right_lay.addLayout(form)

        action_row = QHBoxLayout()
        self.btn_save = QPushButton(t("mcp_btn_save"))
        self.btn_save.setStyleSheet("background-color: #1B7A43; color: #FFFFFF;")
        self.btn_save.clicked.connect(self._save_server_form)

        self.btn_discover = QPushButton(t("mcp_btn_discover"))
        self.btn_discover.setStyleSheet(f"background-color: {p['accent']}; color: #FFFFFF;")
        self.btn_discover.clicked.connect(self._discover_selected_server)

        action_row.addWidget(self.btn_save)
        action_row.addWidget(self.btn_discover)
        action_row.addStretch()
        right_lay.addLayout(action_row)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"color: {p['assistant_color']}; font-size: 12px;")
        right_lay.addWidget(self.lbl_status)

        lbl_tools = QLabel(t("mcp_tools_header"))
        lbl_tools.setStyleSheet("font-weight: bold; margin-top: 4px;")
        right_lay.addWidget(lbl_tools)

        self.tools_table = QTableWidget(0, 4)
        self.tools_table.setHorizontalHeaderLabels([
            t("mcp_col_tool"),
            t("mcp_col_desc"),
            t("mcp_col_hint"),
            t("mcp_col_perm"),
        ])
        self.tools_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tools_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tools_table.verticalHeader().setVisible(False)
        hdr = self.tools_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        right_lay.addWidget(self.tools_table, 1)

        splitter.addWidget(right)
        splitter.setSizes([310, 650])
        root.addWidget(splitter, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_close = QPushButton(t("hw_close"))
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_close)
        root.addLayout(footer)

        self._on_transport_changed()

    def _on_transport_changed(self):
        is_stdio = (self.cmb_transport.currentData() or "stdio") == "stdio"
        self.inp_command.setEnabled(is_stdio)
        self.inp_args.setEnabled(is_stdio)
        self.inp_cwd.setEnabled(is_stdio)
        self.inp_env.setEnabled(is_stdio)
        self.inp_url.setEnabled(not is_stdio)
        self.inp_headers.setEnabled(not is_stdio)

    def _load_servers_list(self, select_id: Optional[str] = None):
        self.list_servers.blockSignals(True)
        self.list_servers.clear()
        servers = self.mcp_manager.list_servers()
        selected_row = -1
        for idx, srv in enumerate(servers):
            badge = "🟢" if srv.get("enabled", True) else "⚪"
            tr = srv.get("transport", "stdio").upper()
            cnt = len(srv.get("tools_cache") or [])
            item = QListWidgetItem(f"{badge} [{tr}] {srv['name']} ({cnt})")
            item.setData(Qt.UserRole, srv["id"])
            self.list_servers.addItem(item)
            if select_id and srv["id"] == select_id:
                selected_row = idx
        self.list_servers.blockSignals(False)

        if selected_row >= 0:
            self.list_servers.setCurrentRow(selected_row)
        elif self.list_servers.count() > 0:
            self.list_servers.setCurrentRow(0)
        else:
            self._prepare_new_server()

    def _on_server_selected(self, current: Optional[QListWidgetItem], _prev=None):
        if current is None:
            return
        sid = current.data(Qt.UserRole)
        srv = self.mcp_manager.get_server(sid)
        if not srv:
            return
        self._editing_id = srv["id"]
        self.lbl_form_mode.setText(t("mcp_form_edit", name=srv["name"]))
        self.inp_name.setText(srv["name"])
        self.cb_enabled.setChecked(bool(srv.get("enabled", True)))
        t_idx = self.cmb_transport.findData(srv.get("transport", "stdio"))
        self.cmb_transport.setCurrentIndex(t_idx if t_idx >= 0 else 0)
        self.inp_command.setText(srv.get("command", ""))
        self.inp_args.setText(" ".join(shlex.quote(a) for a in (srv.get("args") or [])))
        self.inp_cwd.setText(srv.get("cwd", ""))
        self.inp_env.setText(json.dumps(srv.get("env") or {}, ensure_ascii=False) if srv.get("env") else "")
        self.inp_url.setText(srv.get("url", ""))
        self.inp_headers.setText(json.dumps(srv.get("headers") or {}, ensure_ascii=False) if srv.get("headers") else "")
        self.spn_timeout.setValue(int(srv.get("timeout", 45)))
        self._on_transport_changed()
        self._populate_tools_table(srv)

    def _prepare_new_server(self):
        self._editing_id = None
        self.list_servers.clearSelection()
        self.lbl_form_mode.setText(t("mcp_form_new"))
        self.inp_name.clear()
        self.cb_enabled.setChecked(True)
        self.cmb_transport.setCurrentIndex(0)
        self.inp_command.clear()
        self.inp_args.clear()
        self.inp_cwd.clear()
        self.inp_env.clear()
        self.inp_url.clear()
        self.inp_headers.clear()
        self.spn_timeout.setValue(45)
        self.tools_table.setRowCount(0)
        self._on_transport_changed()
        self.inp_name.setFocus()

    def _parse_json_dict(self, text: str, label: str) -> Dict[str, str]:
        raw = text.strip()
        if not raw:
            return {}
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{label} geçerli JSON değil: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"{label} bir JSON nesnesi ({{...}}) olmalıdır.")
        return {str(k): str(v) for k, v in obj.items()}

    def _collect_form_payload(self) -> Dict[str, Any]:
        args_text = self.inp_args.text().strip()
        try:
            args = shlex.split(args_text) if args_text else []
        except ValueError:
            args = args_text.split()
        return {
            "name": self.inp_name.text().strip(),
            "enabled": self.cb_enabled.isChecked(),
            "transport": self.cmb_transport.currentData() or "stdio",
            "command": self.inp_command.text().strip(),
            "args": args,
            "cwd": self.inp_cwd.text().strip(),
            "env": self._parse_json_dict(self.inp_env.text(), "Env"),
            "url": self.inp_url.text().strip(),
            "headers": self._parse_json_dict(self.inp_headers.text(), "Headers"),
            "timeout": self.spn_timeout.value(),
        }

    def _save_server_form(self) -> Optional[Dict[str, Any]]:
        try:
            payload = self._collect_form_payload()
            if self._editing_id:
                saved = self.mcp_manager.update_server(self._editing_id, payload)
            else:
                saved = self.mcp_manager.add_server(payload)
        except Exception as exc:
            QMessageBox.warning(self, t("mcp_dialog_title"), str(exc))
            return None

        self._load_servers_list(select_id=saved["id"])
        self.mcp_updated.emit()
        return saved

    def _delete_selected_server(self):
        item = self.list_servers.currentItem()
        if not item:
            return
        sid = item.data(Qt.UserRole)
        if self.mcp_manager.delete_server(sid):
            self._editing_id = None
            self._load_servers_list()
            self.mcp_updated.emit()

    def _add_selected_template(self):
        key = self.cmb_template.currentData()
        if not key:
            return
        try:
            saved = self.mcp_manager.add_from_template(key)
        except Exception as exc:
            QMessageBox.warning(self, t("mcp_dialog_title"), str(exc))
            return
        self._load_servers_list(select_id=saved["id"])
        self.mcp_updated.emit()

    def _populate_tools_table(self, server: Dict[str, Any]):
        tools = server.get("tools_cache") or []
        perms = server.get("tool_permissions") or {}
        srv_id = server["id"]
        srv_slug = server["slug"]

        self.tools_table.setRowCount(len(tools))
        for row_idx, tmeta in enumerate(tools):
            tname = str(tmeta.get("name", ""))
            qname = make_qualified_tool_name(srv_slug, tname)
            desc = str(tmeta.get("description", ""))
            ann = tmeta.get("annotations") if isinstance(tmeta.get("annotations"), dict) else {}
            if ann.get("destructiveHint") is True:
                hint_str = "destructiveHint=true"
            elif ann.get("readOnlyHint") is True:
                hint_str = "readOnlyHint=true"
            else:
                hint_str = "unspecified (mutating)"

            cur_override = perms.get(tname, "auto")
            eff = classify_mcp_tool_access(tmeta, user_override=cur_override)

            self.tools_table.setItem(row_idx, 0, QTableWidgetItem(qname))
            self.tools_table.setItem(row_idx, 1, QTableWidgetItem(desc))
            self.tools_table.setItem(row_idx, 2, QTableWidgetItem(f"{hint_str} -> {eff}"))

            cmb = QComboBox()
            cmb.addItem(t("mcp_perm_auto"), "auto")
            cmb.addItem(t("mcp_perm_ro"), "read_only")
            cmb.addItem(t("mcp_perm_mut"), "mutating")
            cmb.addItem(t("mcp_perm_disabled"), "disabled")
            idx = cmb.findData(cur_override)
            cmb.setCurrentIndex(idx if idx >= 0 else 0)
            cmb.currentIndexChanged.connect(
                lambda _i, s_id=srv_id, tool_n=tname, combo=cmb: self._on_tool_perm_changed(
                    s_id, tool_n, combo.currentData()
                )
            )
            self.tools_table.setCellWidget(row_idx, 3, cmb)

    def _on_tool_perm_changed(self, server_id: str, tool_name: str, mode: str):
        if self.mcp_manager.set_tool_permission(server_id, tool_name, mode):
            srv = self.mcp_manager.get_server(server_id)
            if srv and srv["id"] == self._editing_id:
                self._populate_tools_table(srv)
            self.mcp_updated.emit()

    def _discover_selected_server(self):
        if self._discover_worker is not None and self._discover_worker.isRunning():
            return
        saved = self._save_server_form()
        if not saved:
            return
        self.btn_discover.setEnabled(False)
        self.lbl_status.setText(t("mcp_discovering"))
        worker = MCPDiscoverWorker(self.mcp_manager, saved["id"], cwd=self.workspace_dir)
        self._discover_worker = worker
        worker.discovered.connect(self._on_discovered)
        worker.start()

    def _on_discovered(self, res: dict):
        self.btn_discover.setEnabled(True)
        if res.get("success"):
            self.lbl_status.setText(
                t("mcp_discover_ok", count=res.get("count", 0), name=res.get("server_name", ""))
            )
            self._load_servers_list(select_id=res.get("server_id"))
            self.mcp_updated.emit()
        else:
            self.lbl_status.setText(t("mcp_discover_fail", error=res.get("error", "")))

    def closeEvent(self, event):
        if self._discover_worker is not None:
            dw = self._discover_worker
            self._discover_worker = None
            try:
                dw.discovered.disconnect(self._on_discovered)
            except Exception:
                pass
            if dw.isRunning():
                dw.cancel()
                dw.wait(1000)
            if dw.isRunning():
                _retire_mcp_worker(dw)
            else:
                dw.deleteLater()
        super().closeEvent(event)
