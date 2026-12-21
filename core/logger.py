"""Secret-redacting rotating runtime logger for OmniAgent_IDE (`loglar/omniagent_ide.log`)."""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from core.paths import LOGS_DIR
from core.version import APP_NAME, __version__

LOGGER_NAME = "omniagent_ide"
DEFAULT_LOG_FILENAME = "omniagent_ide.log"
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 5

_HOOKS_INSTALLED = False
_ORIG_SYS_EXCEPTHOOK = sys.excepthook
_ORIG_THREADING_EXCEPTHOOK = getattr(threading, "excepthook", None)
_LOG_LOCK = threading.RLock()

_SECRET_PATTERNS = (
    # Authorization headers / Bearer tokens
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), r"\1[REDACTED]"),
    # Provider key prefixes
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"\bsk-or-v1-[0-9A-Za-z_\-]{8,}"), "[REDACTED]"),
    (re.compile(r"\bsk-ant-[0-9A-Za-z_\-]{8,}"), "[REDACTED]"),
    (re.compile(r"\bsk-proj-[0-9A-Za-z_\-]{8,}"), "[REDACTED]"),
    (re.compile(r"\bsk-[0-9A-Za-z_\-]{12,}"), "[REDACTED]"),
    (re.compile(r"\bgsk_[0-9A-Za-z_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"\bxai-[0-9A-Za-z_\-]{10,}"), "[REDACTED]"),
    # Generic key-value secret assignments
    (
        re.compile(r"(?i)(['\"]?(?:x-api-key|api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password|token)['\"]?\s*[:=]\s*['\"]?)([^'\"\s,;\}]{6,})"),
        r"\1[REDACTED]",
    ),
)


def sanitize_log_text(text: str) -> str:
    """Masks provider API keys, Bearer tokens, and secret key-value fields before logging."""
    cleaned = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class SecretRedactingFilter(logging.Filter):
    """Formats log messages safely and scrubs secrets from message content."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = sanitize_log_text(rendered)
            record.args = ()
        except Exception:
            pass
        return True


class SecretRedactingFormatter(logging.Formatter):
    """Redacts secrets across formatted log lines and exception tracebacks."""

    def formatException(self, ei) -> str:  # noqa: N802
        return sanitize_log_text(super().formatException(ei))

    def format(self, record: logging.LogRecord) -> str:
        return sanitize_log_text(super().format(record))


def _install_exception_hooks(logger: logging.Logger) -> None:
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return

    def _sys_hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            _ORIG_SYS_EXCEPTHOOK(exc_type, exc_value, exc_tb)
            return
        logger.critical(
            "Unhandled exception captured by sys.excepthook",
            exc_info=(exc_type, exc_value, exc_tb),
        )
        _ORIG_SYS_EXCEPTHOOK(exc_type, exc_value, exc_tb)

    def _thread_hook(args):
        if args.exc_type is not None and issubclass(args.exc_type, KeyboardInterrupt):
            if _ORIG_THREADING_EXCEPTHOOK is not None:
                _ORIG_THREADING_EXCEPTHOOK(args)
            return
        thread_name = getattr(args.thread, "name", "unknown")
        logger.critical(
            "Unhandled thread exception in '%s'",
            thread_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        if _ORIG_THREADING_EXCEPTHOOK is not None:
            _ORIG_THREADING_EXCEPTHOOK(args)

    sys.excepthook = _sys_hook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_hook
    _HOOKS_INSTALLED = True


def setup_runtime_logging(
    logs_dir: Optional[Path] = None,
    *,
    log_filename: str = DEFAULT_LOG_FILENAME,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    install_hooks: bool = True,
) -> logging.Logger:
    """
    Configures a file-only secret-redacting RotatingFileHandler inside `LOGS_DIR` (`loglar/`).
    Never attaches stdout/stderr handlers so `--doctor --json` stdout stays clean.
    """
    target_dir = Path(logs_dir) if logs_dir is not None else LOGS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(target_dir, 0o700)
        except OSError:
            pass

    log_path = (target_dir / log_filename).resolve()

    with _LOG_LOCK:
        logger = logging.getLogger(LOGGER_NAME)
        logger.setLevel(logging.INFO)
        logger.propagate = False

        # Close/replace any existing handler targeting a different file
        existing_match: Optional[RotatingFileHandler] = None
        for handler in list(logger.handlers):
            if isinstance(handler, RotatingFileHandler):
                if Path(handler.baseFilename).resolve() == log_path:
                    existing_match = handler
                    continue
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass

        if existing_match is None:
            handler = RotatingFileHandler(
                filename=str(log_path),
                maxBytes=int(max_bytes),
                backupCount=int(backup_count),
                encoding="utf-8",
            )
            handler.setLevel(logging.INFO)
            handler.addFilter(SecretRedactingFilter())
            handler.setFormatter(
                SecretRedactingFormatter(
                    fmt="%(asctime)s | %(levelname)-8s | %(threadName)s | %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S",
                )
            )
            logger.addHandler(handler)

        if os.name == "posix" and log_path.exists():
            try:
                os.chmod(log_path, 0o600)
            except OSError:
                pass

        if install_hooks:
            _install_exception_hooks(logger)

        logger.info("%s v%s runtime logging initialized (%s)", APP_NAME, __version__, log_path)
        return logger


def get_runtime_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)
