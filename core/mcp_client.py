"""
OmniAgent_İDE - Evrensel MCP (Model Context Protocol) İstemci Motoru (core/mcp_client.py)
Sürüm: 1.0
Tanım:
- JSON-RPC 2.0 üzerinden MCP protokol yaşam döngüsünü uygular:
  initialize -> notifications/initialized -> tools/list -> tools/call.
- İki taşıma katmanı destekler:
  1. StdioMCPClient   : shell=False alt süreç, NDJSON + Content-Length ayrıştırma,
                        cancel_event iptali, zaman aşımı ve temiz süreç kapatma.
  2. HttpSseMCPClient : Streamable HTTP + SSE (text/event-stream) yanıt ayrıştırma,
                        Mcp-Session-Id takibi ve cancel_event desteği.
"""

import json
import os
import subprocess
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.version import APP_NAME, __version__

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_CLIENT_INFO = {"name": APP_NAME, "version": __version__}


class MCPProtocolError(RuntimeError):
    """MCP JSON-RPC 2.0 protokol veya sunucu hatası."""


class MCPCancelledError(RuntimeError):
    """Kullanıcı/cancel_event tarafından iptal edilen MCP çağrısı."""


class MCPTimeoutError(TimeoutError):
    """MCP sunucusundan zaman aşımı içinde yanıt alınamadı."""


def _read_exact(stream: Any, length: int) -> bytes:
    """
    Unbuffered (bufsize=0) stdio akışlarında 64 KB üzeri Content-Length yüklerinde
    kısa okuma (short read) yaşanmasını önlemek için tam `length` bayt okur.
    """
    if length <= 0:
        return b""
    chunks: List[bytes] = []
    remaining = int(length)
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def normalize_mcp_tool_result(raw_result: Dict[str, Any]) -> Dict[str, Any]:
    """MCP tools/call yanıtını OmniAgent araç sonuç sözlüğüne dönüştürür."""
    if not isinstance(raw_result, dict):
        return {"success": True, "output": str(raw_result), "raw": raw_result}

    is_error = bool(raw_result.get("isError", False))
    content_blocks = raw_result.get("content")
    text_parts: List[str] = []

    if isinstance(content_blocks, list):
        for block in content_blocks:
            if not isinstance(block, dict):
                text_parts.append(str(block))
                continue
            btype = str(block.get("type", "text")).lower()
            if btype == "text":
                text_parts.append(str(block.get("text", "")))
            elif btype == "resource":
                res = block.get("resource") if isinstance(block.get("resource"), dict) else {}
                text_parts.append(str(res.get("text") or res.get("uri") or json.dumps(res, ensure_ascii=False)))
            elif btype == "image":
                mime = block.get("mimeType", "image/*")
                text_parts.append(f"[MCP Image: {mime}, {len(str(block.get('data', '')))} chars base64]")
            else:
                text_parts.append(json.dumps(block, ensure_ascii=False))
    elif content_blocks is not None:
        text_parts.append(str(content_blocks))

    structured = raw_result.get("structuredContent")
    output = "\n".join(p for p in text_parts if p is not None).strip()
    if not output and structured is not None:
        output = json.dumps(structured, ensure_ascii=False, indent=2)

    out: Dict[str, Any] = {
        "success": not is_error,
        "output": output,
    }
    if structured is not None:
        out["structured_content"] = structured
    if is_error:
        out["error"] = output or "MCP aracı isError=true döndürdü."
    return out


class BaseMCPClient:
    """Stdio ve HTTP-SSE MCP istemcileri için ortak soyut arayüz."""

    def __init__(self, timeout: float = 30.0):
        self.timeout = max(1.0, float(timeout))
        self._id_lock = threading.Lock()
        self._next_id = 0
        self._initialized = False
        self.server_info: Dict[str, Any] = {}
        self.server_capabilities: Dict[str, Any] = {}

    def _alloc_id(self) -> int:
        with self._id_lock:
            self._next_id += 1
            return self._next_id

    @property
    def is_connected(self) -> bool:
        return self._initialized

    def connect(self, cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        raise NotImplementedError

    def _request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Any:
        raise NotImplementedError

    def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        raise NotImplementedError

    def list_tools(self, cancel_event: Optional[threading.Event] = None) -> List[Dict[str, Any]]:
        if not self.is_connected:
            self.connect(cancel_event=cancel_event)

        tools: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        for _ in range(25):  # Sonsuz sayfalama koruması
            params = {"cursor": cursor} if cursor else {}
            res = self._request("tools/list", params, cancel_event=cancel_event)
            if isinstance(res, dict):
                batch = res.get("tools", [])
                if isinstance(batch, list):
                    tools.extend(t for t in batch if isinstance(t, dict))
                cursor = res.get("nextCursor")
                if not cursor:
                    break
            else:
                break
        return tools

    def call_tool(
        self,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        if not self.is_connected:
            self.connect(cancel_event=cancel_event)
        res = self._request(
            "tools/call",
            {"name": str(name), "arguments": dict(arguments or {})},
            timeout=timeout,
            cancel_event=cancel_event,
        )
        return normalize_mcp_tool_result(res)

    def close(self) -> None:
        self._initialized = False


class StdioMCPClient(BaseMCPClient):
    """
    Yerel stdio MCP sunucusu için JSON-RPC 2.0 istemcisi.
    - shell=False ile güvenli süreç başlatma
    - NDJSON ve Content-Length çerçeveleme desteği
    - Arka plan stdout/stderr okuyucu thread'leri ile pipe deadlock koruması
    - cancel_event ile işbirlikçi iptal ve kapanışta temiz terminate/kill
    """

    def __init__(
        self,
        command: str,
        args: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        timeout: float = 30.0,
    ):
        super().__init__(timeout=timeout)
        self.command = str(command or "").strip()
        self.args = [str(a) for a in (args or [])]
        self.env = {str(k): str(v) for k, v in (env or {}).items()}
        self.cwd = cwd

        self._proc: Optional[subprocess.Popen] = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: Dict[int, Tuple[threading.Event, Dict[str, Any]]] = {}
        self._stderr_tail: deque[str] = deque(maxlen=25)
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._closed = False

    @property
    def is_connected(self) -> bool:
        return self._initialized and self._proc is not None and self._proc.poll() is None

    def connect(self, cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        if not self.command:
            raise MCPProtocolError("MCP stdio sunucusu için 'command' alanı boş olamaz.")
        if self.is_connected:
            return {"serverInfo": self.server_info, "capabilities": self.server_capabilities}

        self.close()
        self._closed = False

        merged_env = dict(os.environ)
        merged_env.update(self.env)

        try:
            proc = subprocess.Popen(
                [self.command, *self.args],
                shell=False,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=merged_env,
                bufsize=0,
            )
        except FileNotFoundError as exc:
            path_hint = os.environ.get("PATH", "")[:180]
            raise MCPProtocolError(
                f"MCP stdio binary not found in PATH: '{self.command}' (PATH={path_hint}...)"
            ) from exc
        except Exception as exc:
            raise MCPProtocolError(f"MCP stdio süreci başlatılamadı: {exc}") from exc

        self._proc = proc
        self._reader_thread = threading.Thread(target=self._stdout_reader_loop, daemon=True)
        self._stderr_thread = threading.Thread(target=self._stderr_reader_loop, daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()

        try:
            init_res = self._request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "clientInfo": MCP_CLIENT_INFO,
                },
                timeout=self.timeout,
                cancel_event=cancel_event,
            )
            if isinstance(init_res, dict):
                self.server_info = init_res.get("serverInfo") or {}
                self.server_capabilities = init_res.get("capabilities") or {}
            self._notify("notifications/initialized", {})
            self._initialized = True
            return init_res if isinstance(init_res, dict) else {}
        except Exception:
            self.close()
            raise

    def _stderr_reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            while True:
                line = proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    self._stderr_tail.append(text)
        except Exception:
            pass

    def _stdout_reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        stream = proc.stdout
        try:
            while True:
                raw_line = stream.readline()
                if not raw_line:
                    break
                stripped = raw_line.strip()
                if not stripped:
                    continue

                payload_bytes: Optional[bytes] = None
                if stripped.lower().startswith(b"content-length:"):
                    try:
                        length = int(stripped.split(b":", 1)[1].strip())
                    except ValueError:
                        continue
                    # Boş başlık ayırıcı satırına kadar oku
                    while True:
                        hdr = stream.readline()
                        if not hdr or hdr in (b"\r\n", b"\n"):
                            break
                    payload_bytes = _read_exact(stream, length)
                    if len(payload_bytes) < length:
                        break
                else:
                    payload_bytes = stripped

                if not payload_bytes:
                    continue
                try:
                    msg = json.loads(payload_bytes.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and "id" in msg:
                    req_id = msg.get("id")
                    with self._pending_lock:
                        slot = self._pending.get(req_id)
                    if slot is not None:
                        ev, box = slot
                        box["message"] = msg
                        ev.set()
        except Exception:
            pass
        finally:
            self._fail_all_pending("MCP stdio sunucusu bağlantıyı beklenmedik şekilde kapattı.")

    def _fail_all_pending(self, reason: str) -> None:
        stderr_hint = " | ".join(list(self._stderr_tail)[-3:])
        full_reason = f"{reason} ({stderr_hint})" if stderr_hint else reason
        with self._pending_lock:
            for ev, box in self._pending.values():
                box.setdefault("transport_error", full_reason)
                ev.set()

    def _write_json(self, payload: Dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise MCPProtocolError("MCP stdio süreci aktif değil.")
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except OSError as exc:
                raise MCPProtocolError(f"MCP stdio yazma hatası: {exc}") from exc

    def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write_json(msg)

    def _request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Any:
        if cancel_event is not None and cancel_event.is_set():
            raise MCPCancelledError(f"MCP isteği iptal edildi: {method}")

        req_id = self._alloc_id()
        ev = threading.Event()
        box: Dict[str, Any] = {}
        with self._pending_lock:
            self._pending[req_id] = (ev, box)

        try:
            payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            self._write_json(payload)

            deadline = time.monotonic() + float(timeout or self.timeout)
            while not ev.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    try:
                        self._notify("notifications/cancelled", {"requestId": req_id, "reason": "Cancelled by user"})
                    except Exception:
                        pass
                    raise MCPCancelledError(f"MCP isteği kullanıcı tarafından iptal edildi: {method}")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MCPTimeoutError(f"MCP '{method}' isteği zaman aşımına uğradı ({timeout or self.timeout:.0f} sn).")
                ev.wait(min(0.1, remaining))

            if "transport_error" in box:
                raise MCPProtocolError(box["transport_error"])

            msg = box.get("message") or {}
            if "error" in msg and msg["error"] is not None:
                err = msg["error"]
                if isinstance(err, dict):
                    raise MCPProtocolError(f"JSON-RPC Hata {err.get('code')}: {err.get('message')}")
                raise MCPProtocolError(f"JSON-RPC Hata: {err}")
            return msg.get("result")
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)

    def close(self) -> None:
        self._initialized = False
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:
                pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
        self._fail_all_pending("MCP istemcisi kapatıldı.")


def parse_sse_jsonrpc_messages(raw_text: str) -> List[Dict[str, Any]]:
    """text/event-stream (SSE) akışındaki JSON-RPC 2.0 `data:` olaylarını ayrıştırır."""
    messages: List[Dict[str, Any]] = []
    data_buf: List[str] = []

    def _flush():
        if not data_buf:
            return
        chunk = "\n".join(data_buf).strip()
        data_buf.clear()
        if not chunk or chunk == "[DONE]":
            return
        try:
            obj = json.loads(chunk)
            if isinstance(obj, dict):
                messages.append(obj)
        except json.JSONDecodeError:
            pass

    for line in str(raw_text or "").splitlines():
        if not line.strip():
            _flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_buf.append(line[5:].lstrip())
    _flush()
    return messages


class HttpSseMCPClient(BaseMCPClient):
    """
    Streamable HTTP / HTTP-SSE MCP sunucusu için JSON-RPC 2.0 istemcisi.
    - application/json ve text/event-stream (SSE) yanıtlarını destekler
    - Mcp-Session-Id başlığını otomatik taşır
    - cancel_event ile istek öncesi ve SSE akışı sırasında iptal edilebilir
    """

    def __init__(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 30.0,
    ):
        super().__init__(timeout=timeout)
        self.url = str(url or "").strip()
        self.custom_headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self._session = requests.Session()
        self._session_id: Optional[str] = None
        self._lock = threading.RLock()

    def _build_headers(self) -> Dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        hdrs.update(self.custom_headers)
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        return hdrs

    def connect(self, cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        if not self.url:
            raise MCPProtocolError("MCP HTTP/SSE sunucusu için 'url' alanı boş olamaz.")
        if not self.url.startswith(("http://", "https://")):
            raise MCPProtocolError("MCP URL yalnızca http:// veya https:// şemasıyla başlamalıdır.")

        init_res = self._request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "clientInfo": MCP_CLIENT_INFO,
            },
            timeout=self.timeout,
            cancel_event=cancel_event,
        )
        if isinstance(init_res, dict):
            self.server_info = init_res.get("serverInfo") or {}
            self.server_capabilities = init_res.get("capabilities") or {}
        try:
            self._notify("notifications/initialized", {})
        except Exception:
            # Bazı yalın HTTP MCP sunucuları 202/204 veya notification olmadan devam eder
            pass
        self._initialized = True
        return init_res if isinstance(init_res, dict) else {}

    def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        with self._lock:
            resp = self._session.post(
                self.url,
                json=payload,
                headers=self._build_headers(),
                timeout=min(self.timeout, 10.0),
            )
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid

    def _request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Any:
        if cancel_event is not None and cancel_event.is_set():
            raise MCPCancelledError(f"MCP HTTP isteği iptal edildi: {method}")

        req_id = self._alloc_id()
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params

        eff_timeout = float(timeout or self.timeout)
        with self._lock:
            try:
                resp = self._session.post(
                    self.url,
                    json=payload,
                    headers=self._build_headers(),
                    timeout=eff_timeout,
                    stream=True,
                )
            except requests.Timeout as exc:
                raise MCPTimeoutError(f"MCP HTTP '{method}' zaman aşımına uğradı ({eff_timeout:.0f} sn).") from exc
            except requests.RequestException as exc:
                raise MCPProtocolError(f"MCP HTTP bağlantı hatası ({self.url}): {exc}") from exc

            try:
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sid:
                    self._session_id = sid

                if resp.status_code >= 400:
                    body_preview = resp.text[:400]
                    raise MCPProtocolError(f"MCP HTTP {resp.status_code}: {body_preview}")

                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/event-stream" in ctype:
                    lines: List[str] = []
                    for raw_line in resp.iter_lines(decode_unicode=True):
                        if cancel_event is not None and cancel_event.is_set():
                            raise MCPCancelledError(f"MCP SSE akışı iptal edildi: {method}")
                        if raw_line is not None:
                            lines.append(raw_line)
                    msgs = parse_sse_jsonrpc_messages("\n".join(lines))
                    matched = next((m for m in msgs if m.get("id") == req_id), msgs[-1] if msgs else None)
                    if matched is None:
                        raise MCPProtocolError("MCP SSE yanıtında geçerli JSON-RPC mesajı bulunamadı.")
                    msg = matched
                else:
                    if cancel_event is not None and cancel_event.is_set():
                        raise MCPCancelledError(f"MCP HTTP isteği iptal edildi: {method}")
                    try:
                        msg = resp.json()
                    except ValueError as exc:
                        raise MCPProtocolError(f"MCP HTTP geçersiz JSON yanıtı: {resp.text[:300]}") from exc
            finally:
                resp.close()

        if not isinstance(msg, dict):
            raise MCPProtocolError("MCP JSON-RPC yanıtı nesne biçiminde değil.")
        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            if isinstance(err, dict):
                raise MCPProtocolError(f"JSON-RPC Hata {err.get('code')}: {err.get('message')}")
            raise MCPProtocolError(f"JSON-RPC Hata: {err}")
        return msg.get("result")

    def close(self) -> None:
        self._initialized = False
        self._session_id = None
        try:
            self._session.close()
        except Exception:
            pass
