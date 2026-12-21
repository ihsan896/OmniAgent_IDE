"""ReAct loop throttling & unchanged read_file caching guard."""

import json
import os
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional


class AgentLoopGuard:
    """
    Prevents infinite identical failing/repeating tool calls within a single
    ReAct turn and caches unchanged `read_file` results keyed by mtime & size.
    """

    def __init__(
        self,
        max_identical_failures: int = 2,
        max_identical_calls: int = 3,
        max_cached_reads: int = 32,
    ) -> None:
        self.max_identical_failures = max(1, int(max_identical_failures))
        self.max_identical_calls = max(1, int(max_identical_calls))
        self.max_cached_reads = max(1, int(max_cached_reads))
        self._call_counts: Dict[str, int] = {}
        self._failure_counts: Dict[str, int] = {}
        self._read_cache: "OrderedDict[Tuple[str, str, Any, Any], Tuple[Tuple[int, int], Dict[str, Any]]]" = OrderedDict()

    @staticmethod
    def _canonical_signature(tool_name: str, parameters: Optional[Dict[str, Any]]) -> str:
        try:
            payload = json.dumps(parameters or {}, sort_keys=True, ensure_ascii=False, default=str)
        except Exception:
            payload = repr(parameters or {})
        return f"{tool_name}::{payload}"

    @staticmethod
    def _resolve_read_path(parameters: Optional[Dict[str, Any]], workspace_dir: Optional[str]) -> Optional[Path]:
        if not isinstance(parameters, dict):
            return None
        raw_path = parameters.get("file_path") or parameters.get("path")
        if not raw_path:
            return None
        p = Path(str(raw_path)).expanduser()
        if not p.is_absolute() and workspace_dir:
            p = Path(workspace_dir) / p
        try:
            return p.resolve()
        except Exception:
            return Path(os.path.normpath(str(p)))

    def check_before_call(self, tool_name: str, parameters: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if tool_name == "ask_user":
            return None
        sig = self._canonical_signature(tool_name, parameters)
        fails = self._failure_counts.get(sig, 0)
        if fails >= self.max_identical_failures:
            return {
                "success": False,
                "loop_blocked": True,
                "error": (
                    f"Loop guard blocked repeated failing call to '{tool_name}' "
                    f"({fails} identical failures). Adjust parameters or try another approach."
                ),
            }
        calls = self._call_counts.get(sig, 0)
        if calls >= self.max_identical_calls:
            return {
                "success": False,
                "loop_blocked": True,
                "error": (
                    f"Loop guard blocked repeated identical call to '{tool_name}' "
                    f"({calls} calls). Use the previous result or change strategy."
                ),
            }
        return None

    def get_cached_read(
        self,
        parameters: Optional[Dict[str, Any]],
        workspace_dir: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        target = self._resolve_read_path(parameters, workspace_dir)
        if target is None or not target.exists() or not target.is_file():
            return None
        params = parameters or {}
        key = (
            str(target),
            str(params.get("encoding", "utf-8")),
            params.get("start_line"),
            params.get("end_line"),
        )
        entry = self._read_cache.get(key)
        if entry is None:
            return None
        saved_sig, saved_result = entry
        try:
            st = target.stat()
            cur_sig = (int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            self._read_cache.pop(key, None)
            return None
        if cur_sig != saved_sig:
            self._read_cache.pop(key, None)
            return None
        self._read_cache.move_to_end(key)
        cached = dict(saved_result)
        cached["cached_read"] = True
        return cached

    def _invalidate_path(self, target: Optional[Path]) -> None:
        if target is None:
            return
        t_str = str(target)
        stale_keys = [k for k in self._read_cache if k[0] == t_str]
        for k in stale_keys:
            self._read_cache.pop(k, None)

    def record_result(
        self,
        tool_name: str,
        parameters: Optional[Dict[str, Any]],
        result: Any,
        workspace_dir: Optional[str] = None,
    ) -> None:
        if tool_name == "ask_user":
            return
        sig = self._canonical_signature(tool_name, parameters)
        self._call_counts[sig] = self._call_counts.get(sig, 0) + 1
        is_err = isinstance(result, dict) and result.get("success") is False
        if is_err:
            self._failure_counts[sig] = self._failure_counts.get(sig, 0) + 1
            return

        if tool_name == "read_file" and isinstance(result, dict) and result.get("success") is True:
            if not result.get("cached_read"):
                target = self._resolve_read_path(parameters, workspace_dir)
                if target is not None and target.exists() and target.is_file():
                    try:
                        st = target.stat()
                        params = parameters or {}
                        key = (
                            str(target),
                            str(params.get("encoding", "utf-8")),
                            params.get("start_line"),
                            params.get("end_line"),
                        )
                        self._read_cache[key] = ((int(st.st_mtime_ns), int(st.st_size)), dict(result))
                        self._read_cache.move_to_end(key)
                        while len(self._read_cache) > self.max_cached_reads:
                            self._read_cache.popitem(last=False)
                    except OSError:
                        pass
        elif tool_name in ("write_file", "patch_file"):
            self._invalidate_path(self._resolve_read_path(parameters, workspace_dir))
        elif tool_name == "execute_terminal":
            # Terminal commands may mutate arbitrary workspace files
            self._read_cache.clear()

    def reset(self) -> None:
        self._call_counts.clear()
        self._failure_counts.clear()
        self._read_cache.clear()
