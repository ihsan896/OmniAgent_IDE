"""
OmniAgent_IDE - Shared Atomic File Write Helpers (core/atomic_io.py)
Stdlib-only module to avoid import cycles across core/ and tools/.
"""

import json
import os
import uuid
from pathlib import Path
from typing import Any, Optional


def _create_exclusive_temp(parent: Path, prefix: str, initial_mode: int = 0o600) -> tuple[int, Path]:
    """Creates a unique temp file in `parent` using O_CREAT|O_EXCL to prevent TOCTOU races."""
    for _ in range(32):
        tmp_path = parent / f".{prefix}.{uuid.uuid4().hex}.tmp"
        try:
            fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, initial_mode)
            return fd, tmp_path
        except FileExistsError:
            continue
    raise FileExistsError(f"Could not allocate unique temp file in {parent}")


def atomic_write_bytes(path: Path, data: bytes, *, mode: Optional[int] = None) -> None:
    """
    Atomically writes raw bytes to `path` via same-directory temp file, fsync, and os.replace.
    Preserves existing POSIX permissions when `mode` is None and the target file already exists.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    target_mode: Optional[int] = mode
    if target_mode is None and target.exists():
        try:
            target_mode = target.stat().st_mode & 0o777
        except OSError:
            target_mode = None

    create_mode = target_mode if target_mode is not None else 0o600
    fd, tmp_path = _create_exclusive_temp(target.parent, target.name, initial_mode=create_mode & 0o600 or 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if target_mode is not None:
            try:
                os.chmod(tmp_path, target_mode)
            except OSError:
                pass
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(
    path: Path,
    content: str,
    *,
    encoding: str = "utf-8",
    mode: Optional[int] = None,
) -> None:
    """Atomically writes text encoded with `encoding` to `path`."""
    atomic_write_bytes(path, content.encode(encoding), mode=mode)


def atomic_write_json(
    path: Path,
    data: Any,
    *,
    mode: Optional[int] = None,
    indent: int = 2,
) -> None:
    """Atomically serializes and writes UTF-8 JSON to `path`."""
    payload = json.dumps(data, ensure_ascii=False, indent=indent)
    atomic_write_text(path, payload, encoding="utf-8", mode=mode)
