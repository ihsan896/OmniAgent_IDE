"""
OmniAgent_IDE - Shared QThread Retirement & Shutdown Utilities (ui/worker_utils.py)
Prevents C++ SIGABRT crashes ("QThread: Destroyed while thread is still running")
when dialogs or windows close while background workers are still finishing.
"""

from typing import Callable, Iterable, List, Optional, Tuple

from PySide6.QtCore import QThread

# Module-level pool holding detached running workers until they emit `finished`.
_RETIRED_WORKERS: List[QThread] = []


def retire_worker(worker: Optional[QThread]) -> None:
    """Detaches a running QThread and keeps it alive until completion before deleteLater()."""
    if worker is None:
        return
    try:
        worker.setParent(None)
    except Exception:
        pass
    if worker not in _RETIRED_WORKERS:
        _RETIRED_WORKERS.append(worker)

    def _cleanup(w: QThread = worker) -> None:
        if w in _RETIRED_WORKERS:
            _RETIRED_WORKERS.remove(w)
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


def shutdown_worker(
    worker: Optional[QThread],
    *,
    disconnect_pairs: Iterable[Tuple[object, object]] = (),
    cancel_fn: Optional[Callable[[], None]] = None,
    force_cancel_fn: Optional[Callable[[], None]] = None,
    wait_ms: int = 1000,
    force_wait_ms: int = 500,
) -> None:
    """
    Safely disconnects signals, cooperatively cancels (optionally force-cancels),
    waits briefly, and either deletes or retires the QThread into `_RETIRED_WORKERS`.
    """
    if worker is None:
        return

    for sig, slot in disconnect_pairs:
        try:
            sig.disconnect(slot)  # type: ignore[attr-defined]
        except Exception:
            pass

    if worker.isRunning():
        if cancel_fn is not None:
            try:
                cancel_fn()
            except Exception:
                pass
        worker.wait(wait_ms)

    if worker.isRunning() and force_cancel_fn is not None:
        try:
            force_cancel_fn()
        except Exception:
            pass
        worker.wait(force_wait_ms)

    if worker.isRunning():
        retire_worker(worker)
    else:
        try:
            worker.deleteLater()
        except Exception:
            pass
