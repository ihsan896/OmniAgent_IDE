"""Atomic 0o600 durable task state & bounded task history stores."""

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.atomic_io import atomic_write_json
from core.paths import CACHE_DIR

TASK_STATE_FILE = CACHE_DIR / "task_state.json"
TASK_HISTORY_FILE = CACHE_DIR / "task_history.json"

VALID_TASK_STATUSES = (
    "queued",
    "running",
    "waiting_for_user",
    "completed",
    "failed",
    "stopped",
)

MAX_TASK_EVENTS = 50


class TaskStateStore:
    """Persists the active/latest agent task state atomically with 0o600 permissions."""

    def __init__(self, state_path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self.state_path = Path(state_path) if state_path else TASK_STATE_FILE
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state: Optional[Dict[str, Any]] = self._load_locked()

    def _load_locked(self) -> Optional[Dict[str, Any]]:
        if not self.state_path.exists():
            return None
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _save_locked(self) -> None:
        if self._state is None:
            return
        atomic_write_json(self.state_path, self._state, mode=0o600)

    def create_task(
        self,
        chat_id: str,
        prompt: str,
        *,
        model: str = "",
        provider: str = "",
        mode: str = "Turbo",
    ) -> Dict[str, Any]:
        now = time.time()
        task: Dict[str, Any] = {
            "task_id": f"task-{uuid.uuid4().hex[:12]}",
            "chat_id": str(chat_id or ""),
            "prompt_preview": str(prompt or "")[:300],
            "model": str(model or ""),
            "provider": str(provider or ""),
            "mode": str(mode or "Turbo"),
            "status": "queued",
            "detail": "",
            "error": "",
            "result_preview": "",
            "created_at": now,
            "updated_at": now,
            "events": [{"ts": now, "kind": "queued", "detail": ""}],
        }
        with self._lock:
            self._state = task
            self._save_locked()
            return dict(task)

    def update_status(
        self,
        task_id: str,
        status: str,
        *,
        detail: str = "",
        error: str = "",
        result_preview: str = "",
    ) -> Dict[str, Any]:
        if status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status: {status!r}. Expected one of {VALID_TASK_STATUSES}")
        now = time.time()
        with self._lock:
            if self._state is None or self._state.get("task_id") != task_id:
                raise KeyError(f"Active task not found: {task_id}")
            self._state["status"] = status
            self._state["updated_at"] = now
            if detail:
                self._state["detail"] = str(detail)[:400]
            if error:
                self._state["error"] = str(error)[:1000]
            if result_preview:
                self._state["result_preview"] = str(result_preview)[:500]
            events = self._state.setdefault("events", [])
            events.append({"ts": now, "kind": status, "detail": str(detail or error)[:200]})
            if len(events) > MAX_TASK_EVENTS:
                del events[:-MAX_TASK_EVENTS]
            self._save_locked()
            return dict(self._state)

    def add_event(self, task_id: str, kind: str, detail: str = "") -> None:
        now = time.time()
        with self._lock:
            if self._state is None or self._state.get("task_id") != task_id:
                return
            events = self._state.setdefault("events", [])
            events.append({"ts": now, "kind": str(kind)[:64], "detail": str(detail)[:240]})
            if len(events) > MAX_TASK_EVENTS:
                del events[:-MAX_TASK_EVENTS]
            self._state["updated_at"] = now
            self._save_locked()

    def get_state(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._state is None:
                return None
            copy = dict(self._state)
            copy["events"] = [dict(e) for e in self._state.get("events", [])]
            return copy

    def clear(self) -> None:
        with self._lock:
            self._state = None
            try:
                if self.state_path.exists():
                    self.state_path.unlink()
            except OSError:
                pass


class TaskHistoryStore:
    """Persists bounded history of completed/failed/stopped tasks atomically (0o600)."""

    def __init__(self, history_path: Optional[Path] = None, max_entries: int = 100) -> None:
        self._lock = threading.RLock()
        self.history_path = Path(history_path) if history_path else TASK_HISTORY_FILE
        self.max_entries = max(1, int(max_entries))
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self._entries: List[Dict[str, Any]] = self._load_locked()

    def _load_locked(self) -> List[Dict[str, Any]]:
        if not self.history_path.exists():
            return []
        try:
            with open(self.history_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
        except Exception:
            pass
        return []

    def _save_locked(self) -> None:
        atomic_write_json(self.history_path, self._entries, mode=0o600)

    def record(self, task: Dict[str, Any]) -> Dict[str, Any]:
        task_id = str(task.get("task_id") or f"task-{uuid.uuid4().hex[:12]}")
        entry = dict(task)
        entry["task_id"] = task_id
        entry["events"] = list(entry.get("events") or [])[-MAX_TASK_EVENTS:]
        with self._lock:
            self._entries = [e for e in self._entries if e.get("task_id") != task_id]
            self._entries.append(entry)
            if len(self._entries) > self.max_entries:
                del self._entries[:-self.max_entries]
            self._save_locked()
            return dict(entry)

    def list_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            lim = max(1, int(limit))
            return [dict(e) for e in reversed(self._entries[-lim:])]

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for e in reversed(self._entries):
                if e.get("task_id") == task_id:
                    return dict(e)
            return None

    def clear(self) -> None:
        with self._lock:
            self._entries = []
            try:
                if self.history_path.exists():
                    self.history_path.unlink()
            except OSError:
                pass
