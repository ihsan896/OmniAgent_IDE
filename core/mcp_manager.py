"""
OmniAgent_İDE - MCP Sunucu & Dinamik Araç Havuzu Yöneticisi (core/mcp_manager.py)
Sürüm: 1.0
Tanım:
- cache/mcp_servers.json dosyasında MCP sunucularını atomik olarak yönetir.
- Ghidra MCP, Frida MCP, Radare2 MCP, HexStrike AI ve WireMCP için tek tık hazır şablonlar sunar.
- Keşfedilen MCP araçlarını `mcp__<server>__<tool>` ad alanıyla sunar ve her aracı
  `read_only` veya `mutating` olarak sınıflandırır (belirsiz durumda güvenli varsayılan: `mutating`).
- Aktif stdio/HTTP-SSE oturumlarını yönetir ve kapanışta (`shutdown_all`) temiz sonlandırır.
"""

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.mcp_client import (
    BaseMCPClient,
    HttpSseMCPClient,
    MCPCancelledError,
    MCPProtocolError,
    MCPTimeoutError,
    StdioMCPClient,
)
from core.paths import CACHE_DIR

MCP_SERVERS_FILE = CACHE_DIR / "mcp_servers.json"
SUPPORTED_TRANSPORTS = ("stdio", "http")
VALID_TOOL_PERMISSIONS = ("auto", "read_only", "mutating", "disabled")

# Tek tıkla eklenebilen Siber Güvenlik & Tersine Mühendislik MCP şablonları
MCP_SERVER_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "ghidra_mcp": {
        "name": "Ghidra MCP",
        "slug": "ghidra",
        "transport": "stdio",
        "command": "python3",
        "args": ["bridge_mcp_ghidra.py", "--ghidra-server", "http://127.0.0.1:8080/"],
        "cwd": "",
        "env": {},
        "url": "",
        "headers": {},
        "timeout": 45,
        "enabled": True,
        "description": "Ghidra decompiler MCP köprüsü. Not: bridge_mcp_ghidra.py için tam yol veya 'cwd' (çalışma dizini) belirtin.",
    },
    "frida_mcp": {
        "name": "Frida MCP",
        "slug": "frida",
        "transport": "stdio",
        "command": "uvx",
        "args": ["frida-mcp"],
        "cwd": "",
        "env": {},
        "url": "",
        "headers": {},
        "timeout": 45,
        "enabled": True,
        "description": "Dinamik enstrümantasyon, süreç bağlama (attach/spawn), bellek ve hook analizi.",
    },
    "radare2_mcp": {
        "name": "Radare2 MCP",
        "slug": "radare2",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "r2mcp"],
        "cwd": "",
        "env": {},
        "url": "",
        "headers": {},
        "timeout": 45,
        "enabled": True,
        "description": "Radare2 disassembly, kontrol akış grafiği ve ikili yama (binary analysis) MCP sunucusu.",
    },
    "hexstrike_ai": {
        "name": "HexStrike AI",
        "slug": "hexstrike",
        "transport": "stdio",
        "command": "python3",
        "args": ["hexstrike_mcp.py", "--server", "http://127.0.0.1:8888"],
        "cwd": "",
        "env": {},
        "url": "",
        "headers": {},
        "timeout": 60,
        "enabled": True,
        "description": "Otomatik sızma testi ve keşif MCP orkestratörü. Not: hexstrike_mcp.py için tam yol veya 'cwd' girin.",
    },
    "wiremcp": {
        "name": "WireMCP",
        "slug": "wiremcp",
        "transport": "stdio",
        "command": "node",
        "args": ["WireMCP/index.js"],
        "cwd": "",
        "env": {},
        "url": "",
        "headers": {},
        "timeout": 45,
        "enabled": True,
        "description": "Wireshark / tshark PCAP analizi MCP sunucusu. Not: WireMCP/index.js için tam yol veya 'cwd' girin.",
    },
}


def slugify_mcp_part(value: str, fallback: str = "server") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", str(value or "").strip().lower()).strip("_")
    cleaned = re.sub(r"_{2,}", "_", cleaned)
    return cleaned[:32] or fallback


def make_qualified_tool_name(server_slug: str, tool_name: str) -> str:
    srv = slugify_mcp_part(server_slug, "srv")
    tl = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(tool_name or "").strip()).strip("_") or "tool"
    return f"mcp__{srv}__{tl}"


def parse_qualified_tool_name(qualified_name: str) -> Optional[Tuple[str, str]]:
    text = str(qualified_name or "").strip()
    if not text.startswith("mcp__"):
        return None
    rest = text[len("mcp__"):]
    if "__" not in rest:
        return None
    server_slug, tool_name = rest.split("__", 1)
    if not server_slug or not tool_name:
        return None
    return server_slug, tool_name


def classify_mcp_tool_access(tool_meta: Dict[str, Any], user_override: str = "auto") -> str:
    """
    Bir MCP aracını 'read_only', 'mutating' veya 'disabled' olarak sınıflandırır.
    Öncelik:
    1. Kullanıcı kuralı ('disabled', 'read_only' veya 'mutating')
    2. Sunucu annotations.readOnlyHint == True (ve destructiveHint True değilse) -> 'read_only'
    3. Belirsiz durumda güvenli varsayılan -> 'mutating'
    """
    override = str(user_override or "auto").strip().lower()
    if override in ("disabled", "read_only", "mutating"):
        return override

    annotations = tool_meta.get("annotations")
    if isinstance(annotations, dict):
        if annotations.get("destructiveHint") is True:
            return "mutating"
        if annotations.get("readOnlyHint") is True:
            return "read_only"

    return "mutating"


def _normalize_server_entry(raw: Dict[str, Any]) -> Dict[str, Any]:
    name = str(raw.get("name", "")).strip()
    if not name:
        raise ValueError("MCP sunucu adı boş olamaz.")

    transport = str(raw.get("transport", "stdio")).strip().lower()
    if transport in ("http-sse", "sse", "streamable_http", "streamable-http"):
        transport = "http"
    if transport not in SUPPORTED_TRANSPORTS:
        raise ValueError(f"Desteklenmeyen taşıma türü: {transport}")

    command = str(raw.get("command", "")).strip()
    raw_args = raw.get("args", [])
    if isinstance(raw_args, str):
        args = [a for a in raw_args.split() if a]
    elif isinstance(raw_args, list):
        args = [str(a) for a in raw_args if str(a).strip()]
    else:
        args = []

    url = str(raw.get("url", "")).strip()
    if transport == "stdio" and not command:
        raise ValueError("stdio MCP sunucusu için 'command' zorunludur.")
    if transport == "http" and not url.startswith(("http://", "https://")):
        raise ValueError("HTTP-SSE MCP sunucusu için geçerli bir http(s):// URL zorunludur.")

    env_raw = raw.get("env", {})
    env = {str(k).strip(): str(v) for k, v in env_raw.items() if str(k).strip()} if isinstance(env_raw, dict) else {}

    hdr_raw = raw.get("headers", {})
    headers = {str(k).strip(): str(v) for k, v in hdr_raw.items() if str(k).strip()} if isinstance(hdr_raw, dict) else {}

    try:
        timeout = max(2, min(int(raw.get("timeout", 30)), 600))
    except (TypeError, ValueError):
        timeout = 30

    perms_raw = raw.get("tool_permissions", {})
    tool_permissions: Dict[str, str] = {}
    if isinstance(perms_raw, dict):
        for tk, tv in perms_raw.items():
            mode = str(tv or "auto").strip().lower()
            if str(tk).strip() and mode in VALID_TOOL_PERMISSIONS:
                tool_permissions[str(tk).strip()] = mode

    tools_cache_raw = raw.get("tools_cache", [])
    tools_cache = [dict(t) for t in tools_cache_raw if isinstance(t, dict) and t.get("name")] if isinstance(tools_cache_raw, list) else []

    slug = slugify_mcp_part(raw.get("slug") or name, "mcp")
    entry_id = str(raw.get("id") or f"mcp-{uuid.uuid4().hex[:10]}").strip()
    cwd = str(raw.get("cwd", "") or "").strip()

    return {
        "id": entry_id,
        "name": name,
        "slug": slug,
        "transport": transport,
        "command": command,
        "args": args,
        "cwd": cwd,
        "env": env,
        "url": url,
        "headers": headers,
        "timeout": timeout,
        "enabled": bool(raw.get("enabled", True)),
        "description": str(raw.get("description", "")).strip(),
        "tool_permissions": tool_permissions,
        "tools_cache": tools_cache,
    }


def _summarize_input_schema(schema: Any) -> str:
    """JSON Schema nesnesini sistem promptu için kompakt parametre imzasına dönüştürür."""
    if not isinstance(schema, dict):
        return ""
    props = schema.get("properties")
    if not isinstance(props, dict) or not props:
        return ""
    required = set(schema.get("required") or []) if isinstance(schema.get("required"), list) else set()
    parts: List[str] = []
    for pname, pspec in list(props.items())[:8]:
        ptype = pspec.get("type", "any") if isinstance(pspec, dict) else "any"
        opt = "" if pname in required else "?"
        parts.append(f"{pname}{opt}: {ptype}")
    return ", ".join(parts)


class MCPManager:
    """cache/mcp_servers.json deposu, canlı MCP istemci havuzu ve dinamik araç yönlendiricisi."""

    def __init__(self, servers_path: Optional[Path] = None):
        self._lock = threading.RLock()
        self.servers_path = Path(servers_path) if servers_path else MCP_SERVERS_FILE
        self.servers_path.parent.mkdir(parents=True, exist_ok=True)
        self._servers: List[Dict[str, Any]] = []
        self._clients: Dict[str, BaseMCPClient] = {}
        self._discovery_errors: Dict[str, Tuple[float, str]] = {}
        self._discovery_cooldown_sec: float = 30.0
        self.load()

    def load(self) -> List[Dict[str, Any]]:
        with self._lock:
            if self.servers_path.exists():
                try:
                    with open(self.servers_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, list):
                        normalized: List[Dict[str, Any]] = []
                        for item in data:
                            if isinstance(item, dict):
                                try:
                                    normalized.append(_normalize_server_entry(item))
                                except Exception:
                                    continue
                        self._servers = normalized
                        return [dict(s) for s in self._servers]
                except Exception as exc:
                    print(f"[MCP] mcp_servers.json okuma uyarısı: {exc}")

            self._servers = []
            self._save_locked()
            return []

    def _save_locked(self) -> None:
        self.servers_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.servers_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._servers, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.servers_path)

    def _ensure_unique_slug_locked(self, base_slug: str, exclude_id: Optional[str] = None) -> str:
        existing = {s["slug"] for s in self._servers if s["id"] != exclude_id}
        if base_slug not in existing:
            return base_slug
        idx = 2
        while f"{base_slug}_{idx}" in existing:
            idx += 1
        return f"{base_slug}_{idx}"

    def list_servers(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [json.loads(json.dumps(s)) for s in self._servers]

    def get_server(self, server_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for s in self._servers:
                if s["id"] == server_id:
                    return json.loads(json.dumps(s))
        return None

    def add_server(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            entry = _normalize_server_entry(payload)
            entry["slug"] = self._ensure_unique_slug_locked(entry["slug"])
            self._servers.append(entry)
            self._discovery_errors.pop(entry["id"], None)
            self._save_locked()
            return json.loads(json.dumps(entry))

    def add_from_template(self, template_key: str) -> Dict[str, Any]:
        tpl = MCP_SERVER_TEMPLATES.get(template_key)
        if not tpl:
            raise ValueError(f"Bilinmeyen MCP şablonu: {template_key}")
        return self.add_server(dict(tpl))

    def update_server(self, server_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for idx, cur in enumerate(self._servers):
                if cur["id"] == server_id:
                    merged = dict(cur)
                    merged.update(payload)
                    merged["id"] = server_id
                    entry = _normalize_server_entry(merged)
                    entry["slug"] = self._ensure_unique_slug_locked(entry["slug"], exclude_id=server_id)
                    self._servers[idx] = entry
                    self._discovery_errors.pop(server_id, None)
                    self._save_locked()
                    self._disconnect_locked(server_id)
                    return json.loads(json.dumps(entry))
        raise KeyError(f"MCP sunucusu bulunamadı: {server_id}")

    def delete_server(self, server_id: str) -> bool:
        with self._lock:
            before = len(self._servers)
            self._servers = [s for s in self._servers if s["id"] != server_id]
            if len(self._servers) != before:
                self._discovery_errors.pop(server_id, None)
                self._disconnect_locked(server_id)
                self._save_locked()
                return True
            return False

    def set_tool_permission(self, server_id: str, tool_name: str, mode: str) -> bool:
        norm = str(mode or "auto").strip().lower()
        if norm not in VALID_TOOL_PERMISSIONS:
            raise ValueError(f"Geçersiz MCP araç izni: {mode}")
        with self._lock:
            for s in self._servers:
                if s["id"] == server_id:
                    s.setdefault("tool_permissions", {})[str(tool_name).strip()] = norm
                    self._save_locked()
                    return True
        return False

    def _create_client(self, server: Dict[str, Any], cwd: Optional[str] = None) -> BaseMCPClient:
        if server["transport"] == "http":
            return HttpSseMCPClient(
                url=server["url"],
                headers=server.get("headers"),
                timeout=float(server.get("timeout", 30)),
            )
        configured_cwd = str(server.get("cwd", "") or "").strip()
        effective_cwd = configured_cwd if configured_cwd else cwd
        return StdioMCPClient(
            command=server["command"],
            args=server.get("args"),
            env=server.get("env"),
            cwd=effective_cwd,
            timeout=float(server.get("timeout", 30)),
        )

    def _get_or_connect_client(
        self,
        server_id: str,
        cwd: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> BaseMCPClient:
        with self._lock:
            server = next((s for s in self._servers if s["id"] == server_id), None)
            if server is None:
                raise KeyError(f"MCP sunucusu bulunamadı: {server_id}")
            existing = self._clients.get(server_id)
            if existing is not None and existing.is_connected:
                return existing
            if existing is not None:
                existing.close()
                self._clients.pop(server_id, None)
            client = self._create_client(server, cwd=cwd)

        # Bağlantı (initialize) kilidi tutmadan yürütülür ki diğer sunucular ve iptaller bloklanmasın
        client.connect(cancel_event=cancel_event)
        with self._lock:
            old = self._clients.get(server_id)
            if old is not None and old is not client:
                old.close()
            self._clients[server_id] = client
        return client

    def _disconnect_locked(self, server_id: str) -> None:
        client = self._clients.pop(server_id, None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def discover_server_tools(
        self,
        server_id: str,
        cwd: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Belirtilen MCP sunucusuna bağlanır, tools/list çağırır ve keşfedilen araçları önbelleğe kaydeder."""
        server = self.get_server(server_id)
        if not server:
            return {"success": False, "error": f"MCP sunucusu bulunamadı: {server_id}"}

        try:
            client = self._get_or_connect_client(server_id, cwd=cwd, cancel_event=cancel_event)
            raw_tools = client.list_tools(cancel_event=cancel_event)
        except (MCPProtocolError, MCPCancelledError, MCPTimeoutError, Exception) as exc:
            err_msg = str(exc)
            with self._lock:
                self._discovery_errors[server_id] = (time.monotonic(), err_msg)
            return {"success": False, "server_id": server_id, "server_name": server["name"], "error": err_msg}

        normalized_tools: List[Dict[str, Any]] = []
        for tmeta in raw_tools:
            tname = str(tmeta.get("name", "")).strip()
            if not tname:
                continue
            normalized_tools.append({
                "name": tname,
                "description": str(tmeta.get("description", "")).strip(),
                "inputSchema": tmeta.get("inputSchema") if isinstance(tmeta.get("inputSchema"), dict) else {},
                "annotations": tmeta.get("annotations") if isinstance(tmeta.get("annotations"), dict) else {},
            })

        with self._lock:
            self._discovery_errors.pop(server_id, None)
            for s in self._servers:
                if s["id"] == server_id:
                    s["tools_cache"] = normalized_tools
                    self._save_locked()
                    break

        return {
            "success": True,
            "server_id": server_id,
            "server_name": server["name"],
            "server_info": dict(client.server_info),
            "tools": normalized_tools,
            "count": len(normalized_tools),
        }

    def ensure_discovered(
        self,
        cwd: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Automatically discovers tools for enabled MCP servers whose tools_cache is empty.
        Applies a 30s cooldown to failing servers (unless force=True) so broken servers do not stall turns.
        """
        now = time.monotonic()
        pending: List[Dict[str, Any]] = []
        with self._lock:
            for s in self._servers:
                if not s.get("enabled", True):
                    continue
                if s.get("tools_cache"):
                    continue
                sid = s["id"]
                if not force and sid in self._discovery_errors:
                    failed_at, _err = self._discovery_errors[sid]
                    if (now - failed_at) < self._discovery_cooldown_sec:
                        continue
                pending.append(dict(s))

        discovered: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        for srv in pending:
            if cancel_event is not None and cancel_event.is_set():
                break
            res = self.discover_server_tools(srv["id"], cwd=cwd, cancel_event=cancel_event)
            if res.get("success"):
                discovered.append({
                    "server_id": srv["id"],
                    "server_name": srv["name"],
                    "count": res.get("count", 0),
                })
            else:
                errors.append({
                    "server_id": srv["id"],
                    "server_name": srv["name"],
                    "error": res.get("error", "Unknown discovery error"),
                })

        return {"discovered": discovered, "errors": errors}

    def get_active_tools(self, include_mutating: bool = True) -> List[Dict[str, Any]]:
        """Etkin tüm MCP sunucularındaki keşfedilmiş araçları ad alanlı (mcp__<server>__<tool>) döndürür."""
        with self._lock:
            results: List[Dict[str, Any]] = []
            for s in self._servers:
                if not s.get("enabled", True):
                    continue
                perms = s.get("tool_permissions") or {}
                for tmeta in s.get("tools_cache") or []:
                    tname = str(tmeta.get("name", "")).strip()
                    if not tname:
                        continue
                    override = perms.get(tname, "auto")
                    access_mode = classify_mcp_tool_access(tmeta, user_override=override)
                    if access_mode == "disabled":
                        continue
                    if not include_mutating and access_mode != "read_only":
                        continue
                    qname = make_qualified_tool_name(s["slug"], tname)
                    annotations = tmeta.get("annotations") if isinstance(tmeta.get("annotations"), dict) else {}
                    results.append({
                        "qualified_name": qname,
                        "server_id": s["id"],
                        "server_name": s["name"],
                        "server_slug": s["slug"],
                        "tool_name": tname,
                        "description": str(tmeta.get("description", "")).strip(),
                        "input_schema": tmeta.get("inputSchema") or {},
                        "annotations": annotations,
                        "read_only_hint": annotations.get("readOnlyHint"),
                        "permission_override": override,
                        "access_mode": access_mode,
                    })
            return results

    def get_tool_descriptor(self, qualified_name: str) -> Optional[Dict[str, Any]]:
        target = str(qualified_name or "").strip()
        for desc in self.get_active_tools(include_mutating=True):
            if desc["qualified_name"] == target:
                return desc
        return None

    def format_tools_for_prompt(
        self,
        include_mutating: bool = True,
        max_prompt_chars: Optional[int] = None,
        max_tools: Optional[int] = None,
    ) -> str:
        """
        Aktif MCP araçlarını sistem promptuna eklenecek kompakt metin bloğuna çevirir.
        Büyük MCP sunucularında (örn. 150+ araç) bağlam taşmasını önlemek için
        max_prompt_chars ve max_tools bütçesini uygular.
        """
        tools = self.get_active_tools(include_mutating=include_mutating)
        if not tools:
            return ""

        char_budget = max(400, int(max_prompt_chars)) if max_prompt_chars is not None else None
        tool_limit = max(1, int(max_tools)) if max_tools is not None else None

        lines: List[str] = []
        used_chars = 0
        omitted = 0

        for idx, desc in enumerate(tools):
            if tool_limit is not None and len(lines) >= tool_limit:
                omitted = len(tools) - idx
                break
            sig = _summarize_input_schema(desc.get("input_schema"))
            tag = desc["access_mode"]
            raw_summary = desc["description"] or f"{desc['server_name']} MCP aracı"
            summary = raw_summary if len(raw_summary) <= 140 else raw_summary[:137] + "..."
            line = f"- {desc['qualified_name']}({sig}) [MCP:{tag}] : {summary}"

            if char_budget is not None and lines and (used_chars + len(line) + 1) > char_budget:
                omitted = len(tools) - idx
                break
            lines.append(line)
            used_chars += len(line) + 1

        if omitted > 0:
            lines.append(
                f"... (+{omitted} ek MCP aracı aktif num_ctx bütçesi nedeniyle kısaltıldı; "
                "gerekmeyen araçları '⚙️ MCP' penceresinden 'disabled' yapabilirsiniz.)"
            )
        return "\n".join(lines)

    def call_qualified_tool(
        self,
        qualified_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        cwd: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        if arguments is not None and not isinstance(arguments, dict):
            return {
                "success": False,
                "error": f"Invalid MCP arguments for '{qualified_name}': expected JSON object/dict, got {type(arguments).__name__}.",
            }
        call_args = dict(arguments or {})

        desc = self.get_tool_descriptor(qualified_name)
        if desc is None:
            parsed = parse_qualified_tool_name(qualified_name)
            if parsed is not None:
                srv_slug, _raw_tool = parsed
                candidate = None
                with self._lock:
                    for s in self._servers:
                        if s.get("enabled", True) and s.get("slug") == srv_slug and not s.get("tools_cache"):
                            candidate = dict(s)
                            break
                if candidate is not None:
                    disc_res = self.discover_server_tools(candidate["id"], cwd=cwd, cancel_event=cancel_event)
                    if not disc_res.get("success"):
                        return {
                            "success": False,
                            "error": f"MCP auto-discovery failed for '{candidate['name']}': {disc_res.get('error', 'unknown error')}",
                        }
                    desc = self.get_tool_descriptor(qualified_name)

        if desc is None:
            return {
                "success": False,
                "error": f"Active MCP tool not found: '{qualified_name}' (verify server is enabled and discovered).",
            }

        input_schema = desc.get("input_schema") if isinstance(desc.get("input_schema"), dict) else {}
        required_fields = input_schema.get("required") if isinstance(input_schema.get("required"), list) else []
        missing = [str(rf) for rf in required_fields if rf not in call_args]
        if missing:
            return {
                "success": False,
                "error": f"MCP tool '{qualified_name}' missing required argument(s): {', '.join(missing)}",
            }

        server_id = desc["server_id"]
        raw_tool_name = desc["tool_name"]
        try:
            client = self._get_or_connect_client(server_id, cwd=cwd, cancel_event=cancel_event)
            result = client.call_tool(
                raw_tool_name,
                arguments=call_args,
                cancel_event=cancel_event,
            )
            result["mcp_server"] = desc["server_name"]
            result["mcp_tool"] = raw_tool_name
            return result
        except MCPCancelledError as exc:
            return {"success": False, "error": str(exc), "cancelled": True}
        except MCPTimeoutError as exc:
            return {"success": False, "error": str(exc), "timeout": True}
        except Exception as exc:
            return {"success": False, "error": f"MCP tool call failed ({qualified_name}): {exc}"}

    def shutdown_all(self) -> None:
        """Tüm açık stdio ve HTTP-SSE MCP istemcilerini temiz şekilde sonlandırır."""
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass
