"""Thread-safe agent-to-GUI clarification broker (AskUserBroker)."""

import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional


class AskUserBroker:
    """
    Coordinates interactive clarification questions between background agent
    threads and the GUI main thread without locking the Qt event loop.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._listener: Optional[Callable[[Dict[str, Any]], None]] = None

    def set_listener(self, callback: Optional[Callable[[Dict[str, Any]], None]]) -> None:
        with self._lock:
            self._listener = callback

    def clear_listener(self) -> None:
        with self._lock:
            self._listener = None

    def has_listener(self) -> bool:
        with self._lock:
            return self._listener is not None

    def ask(
        self,
        question: str,
        *,
        options: Optional[List[str]] = None,
        default: str = "",
        timeout: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
        on_request: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        request_id = f"ask-{uuid.uuid4().hex[:12]}"
        clean_options = [str(o) for o in (options or []) if str(o).strip()]
        payload = {
            "request_id": request_id,
            "question": str(question or "").strip(),
            "options": clean_options,
            "default": str(default or ""),
        }
        entry: Dict[str, Any] = {
            **payload,
            "answered": False,
            "cancelled": False,
            "answer": "",
            "created_at": time.time(),
        }

        if cancel_event is not None and cancel_event.is_set():
            return {
                "success": False,
                "answered": False,
                "cancelled": True,
                "timed_out": False,
                "answer": "",
                "request_id": request_id,
            }

        with self._lock:
            self._pending[request_id] = entry
            callback = on_request if on_request is not None else self._listener

        # Dispatch outside lock so GUI listeners cannot deadlock
        if callback is not None:
            try:
                callback(dict(payload))
            except Exception as exc:
                with self._lock:
                    self._pending.pop(request_id, None)
                return {
                    "success": False,
                    "answered": False,
                    "cancelled": True,
                    "timed_out": False,
                    "answer": "",
                    "request_id": request_id,
                    "error": f"AskUserBroker listener failed: {exc}",
                }

        deadline = (time.monotonic() + float(timeout)) if timeout is not None else None
        timed_out = False
        try:
            with self._cond:
                while True:
                    if entry["answered"] or entry["cancelled"]:
                        break
                    if cancel_event is not None and cancel_event.is_set():
                        entry["cancelled"] = True
                        break
                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            timed_out = True
                            entry["cancelled"] = True
                            break
                        wait_slice = min(0.1, remaining)
                    else:
                        wait_slice = 0.1
                    self._cond.wait(timeout=wait_slice)

            answered = bool(entry["answered"])
            cancelled = bool(entry["cancelled"])
            answer = str(entry["answer"])
            return {
                "success": answered and not cancelled,
                "answered": answered,
                "cancelled": cancelled,
                "timed_out": timed_out,
                "answer": answer,
                "request_id": request_id,
            }
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def submit_answer(self, request_id: str, answer: str) -> bool:
        with self._cond:
            entry = self._pending.get(request_id)
            if entry is None or entry["cancelled"] or entry["answered"]:
                return False
            entry["answer"] = str(answer if answer is not None else "")
            entry["answered"] = True
            self._cond.notify_all()
            return True

    def cancel_request(self, request_id: str) -> bool:
        with self._cond:
            entry = self._pending.get(request_id)
            if entry is None or entry["answered"]:
                return False
            entry["cancelled"] = True
            self._cond.notify_all()
            return True

    def cancel_all(self) -> int:
        count = 0
        with self._cond:
            for entry in self._pending.values():
                if not entry["answered"] and not entry["cancelled"]:
                    entry["cancelled"] = True
                    count += 1
            self._cond.notify_all()
        return count

    def list_pending(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                {
                    "request_id": e["request_id"],
                    "question": e["question"],
                    "options": list(e["options"]),
                    "default": e["default"],
                    "created_at": e["created_at"],
                }
                for e in self._pending.values()
                if not e["answered"] and not e["cancelled"]
            ]
