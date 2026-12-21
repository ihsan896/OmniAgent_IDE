"""Atomic 0o600 Schema v1 BlueprintStore for long-running project planning."""

import hashlib
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.atomic_io import atomic_write_json
from core.checkpoint_store import validate_workspace_path
from core.paths import BLUEPRINTS_DIR

BLUEPRINT_SCHEMA_VERSION = 1
VALID_MILESTONE_STATUSES = ("pending", "in_progress", "done", "blocked")


def _workspace_key(workspace_dir: Union[str, Path]) -> str:
    resolved = str(Path(workspace_dir).expanduser().resolve(strict=False))
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]
    return f"bp-{digest}"


class BlueprintStore:
    """Stores per-workspace project blueprints isolated under DATA_ROOT/blueprints/ (0o600)."""

    def __init__(self, blueprints_dir: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self.blueprints_dir = Path(blueprints_dir) if blueprints_dir else BLUEPRINTS_DIR
        self.blueprints_dir.mkdir(parents=True, exist_ok=True)

    def _blueprint_path(self, workspace_dir: Union[str, Path]) -> Path:
        return self.blueprints_dir / _workspace_key(workspace_dir) / "blueprint.json"

    @staticmethod
    def _default_doc(workspace_dir: Union[str, Path]) -> Dict[str, Any]:
        now = time.time()
        return {
            "schema_version": BLUEPRINT_SCHEMA_VERSION,
            "workspace_dir": str(Path(workspace_dir).expanduser().resolve(strict=False)),
            "goal": "",
            "architecture": [],
            "constraints": [],
            "milestones": [],
            "created_at": now,
            "updated_at": now,
        }

    def load(self, workspace_dir: Union[str, Path]) -> Dict[str, Any]:
        path = self._blueprint_path(workspace_dir)
        with self._lock:
            if not path.exists():
                return self._default_doc(workspace_dir)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    doc = self._default_doc(workspace_dir)
                    doc.update(data)
                    doc["schema_version"] = BLUEPRINT_SCHEMA_VERSION
                    return doc
            except Exception:
                pass
            return self._default_doc(workspace_dir)

    def save(
        self,
        workspace_dir: Union[str, Path],
        *,
        goal: Optional[str] = None,
        architecture: Optional[List[str]] = None,
        constraints: Optional[List[str]] = None,
        milestones: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            doc = self.load(workspace_dir)
            if goal is not None:
                doc["goal"] = str(goal).strip()
            if architecture is not None:
                doc["architecture"] = [str(item).strip() for item in architecture if str(item).strip()]
            if constraints is not None:
                doc["constraints"] = [str(item).strip() for item in constraints if str(item).strip()]
            if milestones is not None:
                cleaned_ms: List[Dict[str, Any]] = []
                for m in milestones:
                    if not isinstance(m, dict):
                        continue
                    title = str(m.get("title", "")).strip()
                    if not title:
                        continue
                    status = str(m.get("status", "pending")).strip().lower()
                    if status not in VALID_MILESTONE_STATUSES:
                        status = "pending"
                    cleaned_ms.append({
                        "id": str(m.get("id") or f"ms-{uuid.uuid4().hex[:8]}"),
                        "title": title,
                        "status": status,
                    })
                doc["milestones"] = cleaned_ms
            doc["schema_version"] = BLUEPRINT_SCHEMA_VERSION
            doc["updated_at"] = time.time()
            bp_path = self._blueprint_path(workspace_dir)
            bp_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(bp_path, doc, mode=0o600)
            return dict(doc)

    def add_milestone(
        self,
        workspace_dir: Union[str, Path],
        title: str,
        status: str = "pending",
    ) -> Dict[str, Any]:
        clean_title = str(title or "").strip()
        if not clean_title:
            raise ValueError("Milestone title cannot be empty.")
        st = str(status or "pending").strip().lower()
        if st not in VALID_MILESTONE_STATUSES:
            st = "pending"
        with self._lock:
            doc = self.load(workspace_dir)
            ms = list(doc.get("milestones") or [])
            entry = {"id": f"ms-{uuid.uuid4().hex[:8]}", "title": clean_title, "status": st}
            ms.append(entry)
            self.save(workspace_dir, milestones=ms)
            return dict(entry)

    def update_milestone(
        self,
        workspace_dir: Union[str, Path],
        milestone_id: str,
        status: str,
    ) -> Dict[str, Any]:
        st = str(status or "").strip().lower()
        if st not in VALID_MILESTONE_STATUSES:
            raise ValueError(f"Invalid milestone status: {status!r}")
        with self._lock:
            doc = self.load(workspace_dir)
            ms = list(doc.get("milestones") or [])
            updated = None
            for item in ms:
                if item.get("id") == milestone_id:
                    item["status"] = st
                    updated = dict(item)
                    break
            if updated is None:
                raise KeyError(f"Milestone not found: {milestone_id}")
            self.save(workspace_dir, milestones=ms)
            return updated

    def export_to_workspace(
        self,
        workspace_dir: Union[str, Path],
        relative_path: str = ".omniagent/blueprint.json",
    ) -> Dict[str, Any]:
        check = validate_workspace_path(relative_path, workspace_dir, allow_missing=True)
        if not check["ok"]:
            return {"success": False, "error": check["error"], "reason": check.get("reason", "")}
        doc = self.load(workspace_dir)
        target: Path = check["path"]
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(target, doc, mode=0o600)
            return {"success": True, "path": str(target), "rel_path": check["rel_path"]}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def format_for_prompt(self, workspace_dir: Union[str, Path], max_chars: int = 1200) -> str:
        doc = self.load(workspace_dir)
        goal = str(doc.get("goal") or "").strip()
        arch = list(doc.get("architecture") or [])
        constraints = list(doc.get("constraints") or [])
        milestones = list(doc.get("milestones") or [])
        if not (goal or arch or constraints or milestones):
            return ""
        lines: List[str] = ["[PROJECT BLUEPRINT v1]"]
        if goal:
            lines.append(f"Goal: {goal}")
        if arch:
            lines.append("Architecture: " + "; ".join(str(x) for x in arch[:6]))
        if constraints:
            lines.append("Constraints: " + "; ".join(str(x) for x in constraints[:6]))
        if milestones:
            ms_txt = ", ".join(f"[{m.get('status', 'pending')}] {m.get('title', '')}" for m in milestones[:8])
            lines.append("Milestones: " + ms_txt)
        rendered = "\n".join(lines)
        if len(rendered) > max_chars:
            return rendered[: max_chars - 3] + "..."
        return rendered
