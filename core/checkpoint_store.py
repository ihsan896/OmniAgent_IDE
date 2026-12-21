"""Task-scoped CheckpointStore with workspace confinement, diffing & conflict-aware rollback."""

import difflib
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.atomic_io import atomic_write_bytes, atomic_write_json
from core.paths import CHECKPOINTS_DIR

MAX_CHECKPOINT_FILE_BYTES = 500 * 1024

SENSITIVE_NAMES = frozenset({
    ".env",
    "keys.json",
    "keys.json.bak",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    ".netrc",
    ".npmrc",
    "credentials.json",
})
SENSITIVE_PREFIXES = (".env.",)
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_id(raw_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(raw_id or "").strip())[:64]
    return cleaned or "default"


def is_sensitive_path(path: Union[str, Path]) -> bool:
    name = Path(path).name.lower()
    if name in SENSITIVE_NAMES:
        return True
    if any(name.startswith(p) for p in SENSITIVE_PREFIXES):
        return True
    if any(name.endswith(s) for s in SENSITIVE_SUFFIXES):
        return True
    return False


def _has_symlink_component(raw_path: Path, ws_root: Path) -> bool:
    """Checks target and every path segment between ws_root and raw_path for symlinks."""
    try:
        # Check target itself if absolute
        if raw_path.is_symlink():
            return True
        abs_raw = Path(os.path.abspath(str(raw_path)))
        abs_ws = Path(os.path.abspath(str(ws_root)))
        try:
            rel = abs_raw.relative_to(abs_ws)
        except ValueError:
            return False
        cur = abs_ws
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                return True
    except OSError:
        return False
    return False


def validate_workspace_path(
    file_path: Union[str, Path],
    workspace_dir: Union[str, Path],
    *,
    allow_missing: bool = False,
    allow_sensitive: bool = False,
    max_bytes: int = MAX_CHECKPOINT_FILE_BYTES,
) -> Dict[str, Any]:
    """
    Validates that `file_path` resolves strictly inside `workspace_dir`, has no symlink
    segments inside the workspace, is not sensitive (unless allowed), and respects `max_bytes`.
    """
    try:
        ws_root = Path(workspace_dir).resolve(strict=False)
    except Exception as exc:
        return {"ok": False, "error": f"Invalid workspace directory: {exc}", "reason": "invalid_workspace"}

    raw_str = str(file_path or "").strip()
    if not raw_str:
        return {"ok": False, "error": "Empty file path.", "reason": "empty_path"}

    raw_candidate = Path(raw_str).expanduser()
    joined = raw_candidate if raw_candidate.is_absolute() else (ws_root / raw_candidate)

    # Reject symlink BEFORE resolving so symlink escapes are caught explicitly
    if _has_symlink_component(joined, ws_root):
        return {
            "ok": False,
            "error": f"Symlink paths are blocked for safety: {raw_str}",
            "reason": "symlink",
        }

    try:
        resolved = joined.resolve(strict=False)
    except Exception as exc:
        return {"ok": False, "error": f"Invalid file path: {exc}", "reason": "invalid_path"}

    try:
        rel_path = resolved.relative_to(ws_root)
    except ValueError:
        return {
            "ok": False,
            "error": f"Path escapes active workspace: {raw_str}",
            "reason": "outside_workspace",
        }

    if not allow_sensitive and is_sensitive_path(resolved):
        return {
            "ok": False,
            "error": f"Sensitive file blocked for safety: {rel_path.as_posix()}",
            "reason": "sensitive",
        }

    if resolved.exists():
        if not resolved.is_file():
            return {"ok": False, "error": f"Path is not a regular file: {rel_path.as_posix()}", "reason": "not_file"}
        try:
            size = resolved.stat().st_size
        except OSError as exc:
            return {"ok": False, "error": f"Cannot stat file: {exc}", "reason": "stat_error"}
        if size > max_bytes:
            return {
                "ok": False,
                "error": f"File exceeds {max_bytes // 1024} KB safety limit ({size} bytes).",
                "reason": "too_large",
            }
    elif not allow_missing:
        return {"ok": False, "error": f"File not found: {rel_path.as_posix()}", "reason": "missing"}

    return {
        "ok": True,
        "workspace_dir": str(ws_root),
        "path": resolved,
        "rel_path": rel_path.as_posix(),
        "exists": resolved.exists(),
    }


def _decode_for_diff(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


class CheckpointStore:
    """Stores task-scoped pre-edit snapshots in DATA_ROOT/checkpoints/<task_id>/ (0o600)."""

    def __init__(self, checkpoints_dir: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self.checkpoints_dir = Path(checkpoints_dir) if checkpoints_dir else CHECKPOINTS_DIR
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)

    def _task_dir(self, task_id: str) -> Path:
        return self.checkpoints_dir / _safe_id(task_id)

    def _manifest_path(self, task_id: str) -> Path:
        return self._task_dir(task_id) / "manifest.json"

    def _files_dir(self, task_id: str) -> Path:
        return self._task_dir(task_id) / "files"

    def _load_manifest_locked(self, task_id: str) -> Optional[Dict[str, Any]]:
        mp = self._manifest_path(task_id)
        if not mp.exists():
            return None
        try:
            with open(mp, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _save_manifest_locked(self, task_id: str, manifest: Dict[str, Any]) -> None:
        mp = self._manifest_path(task_id)
        mp.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(mp, manifest, mode=0o600)

    def capture_before(
        self,
        task_id: str,
        file_path: Union[str, Path],
        workspace_dir: Union[str, Path],
    ) -> Dict[str, Any]:
        """Captures the first pre-edit snapshot of `file_path` for `task_id`."""
        check = validate_workspace_path(file_path, workspace_dir, allow_missing=True)
        if not check["ok"]:
            return {"captured": False, "skipped": True, "reason": check["reason"], "error": check["error"]}

        rel_path = check["rel_path"]
        abs_path: Path = check["path"]
        ws_dir = check["workspace_dir"]
        safe_tid = _safe_id(task_id)

        with self._lock:
            manifest = self._load_manifest_locked(safe_tid) or {
                "task_id": safe_tid,
                "workspace_dir": ws_dir,
                "created_at": time.time(),
                "updated_at": time.time(),
                "files": {},
            }
            files_map: Dict[str, Dict[str, Any]] = manifest.setdefault("files", {})
            if rel_path in files_map:
                return {"captured": False, "already_captured": True, "rel_path": rel_path, "task_id": safe_tid}

            existed = abs_path.exists()
            snapshot_name = ""
            before_sha = ""
            size_bytes = 0
            if existed:
                raw_bytes = abs_path.read_bytes()
                size_bytes = len(raw_bytes)
                if size_bytes > MAX_CHECKPOINT_FILE_BYTES:
                    return {
                        "captured": False,
                        "skipped": True,
                        "reason": "too_large",
                        "error": f"File exceeds {MAX_CHECKPOINT_FILE_BYTES // 1024} KB limit.",
                    }
                before_sha = _sha256_bytes(raw_bytes)
                snapshot_name = f"{hashlib.sha256(rel_path.encode('utf-8')).hexdigest()[:16]}.orig"
                snap_path = self._files_dir(safe_tid) / snapshot_name
                snap_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_bytes(snap_path, raw_bytes, mode=0o600)

            files_map[rel_path] = {
                "rel_path": rel_path,
                "existed": existed,
                "snapshot_file": snapshot_name,
                "before_sha256": before_sha,
                "after_sha256": "",
                "size_bytes": size_bytes,
                "captured_at": time.time(),
            }
            manifest["updated_at"] = time.time()
            self._save_manifest_locked(safe_tid, manifest)
            return {
                "captured": True,
                "already_captured": False,
                "task_id": safe_tid,
                "rel_path": rel_path,
                "existed": existed,
            }

    def record_after(
        self,
        task_id: str,
        file_path: Union[str, Path],
        workspace_dir: Union[str, Path],
    ) -> None:
        """Records the post-agent SHA-256 hash so external edits are detected before rollback."""
        check = validate_workspace_path(file_path, workspace_dir, allow_missing=True)
        if not check["ok"]:
            return
        safe_tid = _safe_id(task_id)
        rel_path = check["rel_path"]
        abs_path: Path = check["path"]

        with self._lock:
            manifest = self._load_manifest_locked(safe_tid)
            if not manifest:
                return
            entry = (manifest.get("files") or {}).get(rel_path)
            if entry is None:
                return
            if abs_path.exists() and abs_path.is_file():
                try:
                    entry["after_sha256"] = _sha256_bytes(abs_path.read_bytes())
                except OSError:
                    return
            else:
                entry["after_sha256"] = "__DELETED__"
            manifest["updated_at"] = time.time()
            self._save_manifest_locked(safe_tid, manifest)

    def get_manifest(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            m = self._load_manifest_locked(_safe_id(task_id))
            return json.loads(json.dumps(m)) if m is not None else None

    def list_checkpoints(self, limit: int = 30) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with self._lock:
            if not self.checkpoints_dir.exists():
                return results
            for child in self.checkpoints_dir.iterdir():
                if not child.is_dir():
                    continue
                mp = child / "manifest.json"
                if not mp.exists():
                    continue
                try:
                    with open(mp, "r", encoding="utf-8") as f:
                        m = json.load(f)
                    if not isinstance(m, dict):
                        continue
                    files = m.get("files") or {}
                    results.append({
                        "task_id": str(m.get("task_id") or child.name),
                        "workspace_dir": str(m.get("workspace_dir") or ""),
                        "file_count": len(files),
                        "files": sorted(files.keys()),
                        "created_at": float(m.get("created_at") or 0.0),
                        "updated_at": float(m.get("updated_at") or 0.0),
                    })
                except Exception:
                    continue
        results.sort(key=lambda x: x["updated_at"], reverse=True)
        return results[: max(1, int(limit))]

    def _read_before_bytes_locked(self, task_id: str, entry: Dict[str, Any]) -> Optional[bytes]:
        if not entry.get("existed"):
            return b""
        snap_name = str(entry.get("snapshot_file") or "")
        if not snap_name:
            return None
        snap_path = self._files_dir(task_id) / snap_name
        if not snap_path.exists():
            return None
        return snap_path.read_bytes()

    def unified_diff(self, task_id: str, rel_path: Optional[str] = None) -> str:
        safe_tid = _safe_id(task_id)
        chunks: List[str] = []
        with self._lock:
            manifest = self._load_manifest_locked(safe_tid)
            if not manifest:
                return ""
            ws_dir = Path(manifest.get("workspace_dir") or ".")
            files_map = manifest.get("files") or {}
            targets = [rel_path] if rel_path is not None else sorted(files_map.keys())
            for rp in targets:
                entry = files_map.get(rp)
                if entry is None:
                    continue
                before_bytes = self._read_before_bytes_locked(safe_tid, entry)
                if before_bytes is None:
                    continue
                cur_path = ws_dir / rp
                cur_bytes = cur_path.read_bytes() if (cur_path.exists() and cur_path.is_file() and not cur_path.is_symlink()) else b""
                before_lines = _decode_for_diff(before_bytes).splitlines(keepends=True)
                cur_lines = _decode_for_diff(cur_bytes).splitlines(keepends=True)
                diff = list(
                    difflib.unified_diff(
                        before_lines,
                        cur_lines,
                        fromfile=f"a/{rp} (checkpoint)",
                        tofile=f"b/{rp} (current)",
                    )
                )
                if diff:
                    chunks.append("".join(diff))
        return "\n".join(chunks)

    def preview_restore(self, task_id: str) -> Dict[str, Any]:
        safe_tid = _safe_id(task_id)
        with self._lock:
            manifest = self._load_manifest_locked(safe_tid)
            if not manifest:
                return {"success": False, "error": f"Checkpoint not found: {safe_tid}", "files": [], "has_conflicts": False, "conflict_files": [], "combined_diff": ""}
            ws_dir = Path(manifest.get("workspace_dir") or ".")
            files_map = manifest.get("files") or {}
            preview_entries: List[Dict[str, Any]] = []
            conflict_files: List[str] = []
            diff_chunks: List[str] = []

            for rp in sorted(files_map.keys()):
                entry = files_map[rp]
                target = ws_dir / rp
                cur_exists = target.exists() and target.is_file() and not target.is_symlink()
                cur_bytes = target.read_bytes() if cur_exists else b""
                cur_sha = _sha256_bytes(cur_bytes) if cur_exists else "__DELETED__"
                after_sha = str(entry.get("after_sha256") or "")
                conflict = bool(after_sha and cur_sha != after_sha)
                if conflict:
                    conflict_files.append(rp)
                action = "restore" if entry.get("existed") else "delete_created"
                preview_entries.append({
                    "rel_path": rp,
                    "action": action,
                    "existed": bool(entry.get("existed")),
                    "conflict": conflict,
                    "current_sha256": cur_sha,
                    "after_sha256": after_sha,
                })
                before_bytes = self._read_before_bytes_locked(safe_tid, entry)
                if before_bytes is not None:
                    diff = list(
                        difflib.unified_diff(
                            _decode_for_diff(cur_bytes).splitlines(keepends=True),
                            _decode_for_diff(before_bytes).splitlines(keepends=True),
                            fromfile=f"a/{rp} (current)",
                            tofile=f"b/{rp} (restore target)",
                        )
                    )
                    if diff:
                        diff_chunks.append("".join(diff))

            return {
                "success": True,
                "task_id": safe_tid,
                "workspace_dir": str(ws_dir),
                "files": preview_entries,
                "has_conflicts": bool(conflict_files),
                "conflict_files": conflict_files,
                "combined_diff": "\n".join(diff_chunks),
            }

    def restore(self, task_id: str, *, force: bool = False) -> Dict[str, Any]:
        preview = self.preview_restore(task_id)
        if not preview.get("success"):
            return preview
        if preview["has_conflicts"] and not force:
            return {
                "success": False,
                "conflict": True,
                "conflict_files": preview["conflict_files"],
                "error": (
                    "External modifications detected after checkpoint on: "
                    + ", ".join(preview["conflict_files"])
                ),
            }

        safe_tid = _safe_id(task_id)
        restored: List[str] = []
        deleted: List[str] = []
        errors: List[str] = []

        with self._lock:
            manifest = self._load_manifest_locked(safe_tid)
            if not manifest:
                return {"success": False, "error": f"Checkpoint not found: {safe_tid}"}
            ws_dir = Path(manifest.get("workspace_dir") or ".")
            files_map = manifest.get("files") or {}

            for rp in sorted(files_map.keys()):
                entry = files_map[rp]
                check = validate_workspace_path(rp, ws_dir, allow_missing=True)
                if not check["ok"]:
                    errors.append(f"{rp}: {check['error']}")
                    continue
                target: Path = check["path"]
                try:
                    if entry.get("existed"):
                        before_bytes = self._read_before_bytes_locked(safe_tid, entry)
                        if before_bytes is None:
                            errors.append(f"{rp}: snapshot bytes missing")
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        atomic_write_bytes(target, before_bytes)
                        restored.append(rp)
                    else:
                        if target.exists() and target.is_file():
                            target.unlink()
                            deleted.append(rp)
                except Exception as exc:
                    errors.append(f"{rp}: {exc}")

        return {
            "success": len(errors) == 0,
            "task_id": safe_tid,
            "restored": restored,
            "deleted": deleted,
            "errors": errors,
            "forced": bool(force and preview["has_conflicts"]),
        }
