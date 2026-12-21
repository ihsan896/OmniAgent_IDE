"""System health & secret-safe diagnostics (`main.py --doctor [--json]`)."""

import importlib
import json
import platform
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List

from core.hardware import detect_hardware
from core.mcp_manager import MCPManager
from core.model_registry import ModelRegistry
from core.paths import CACHE_DIR, DATA_ROOT, IS_SYSTEM_INSTALL, LOGS_DIR, ensure_runtime_dirs
from core.version import __version__

CORE_DEPS = (
    "PySide6",
    "ollama",
    "requests",
    "bs4",
    "psutil",
    "pygments",
    "tenacity",
    "openai",
    "google.genai",
)

OPTIONAL_DEPS = (
    "ddgs",
    "duckduckgo_search",
    "rapidocr_onnxruntime",
    "rapidocr",
    "keyring",
    "pytest",
)


def _probe_module(mod_name: str) -> Dict[str, Any]:
    try:
        mod = importlib.import_module(mod_name)
        return {
            "installed": True,
            "version": str(getattr(mod, "__version__", "") or "unknown"),
        }
    except Exception as exc:
        return {
            "installed": False,
            "error": type(exc).__name__,
        }


def _check_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".doctor_write_{uuid.uuid4().hex[:8]}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def collect_doctor_report() -> Dict[str, Any]:
    """Collects non-sensitive runtime diagnostics. NEVER emits API keys or tokens."""
    ensure_runtime_dirs()

    py_ok = sys.version_info >= (3, 10)
    core_status = {name: _probe_module(name) for name in CORE_DEPS}
    opt_status = {name: _probe_module(name) for name in OPTIONAL_DEPS}
    has_search = opt_status["ddgs"]["installed"] or opt_status["duckduckgo_search"]["installed"]
    core_status["search_backend"] = (
        {"installed": True, "version": opt_status["ddgs"].get("version") or opt_status["duckduckgo_search"].get("version") or "unknown"}
        if has_search
        else {"installed": False, "error": "ModuleNotFoundError"}
    )
    all_core_ok = all(info["installed"] for info in core_status.values())

    data_writable = _check_writable(DATA_ROOT)
    cache_writable = _check_writable(CACHE_DIR)
    logs_writable = _check_writable(LOGS_DIR)

    # Secret storage status (key NAMES only — NEVER values or prefixes)
    registry = ModelRegistry()
    storage_info = registry.get_key_storage_info()
    raw_keys = registry.load_api_keys()
    configured_key_names: List[str] = sorted(
        k for k, v in raw_keys.items() if k and not k.startswith("__") and str(v or "").strip()
    )

    # Ollama reachability
    tags, ollama_source = ModelRegistry.list_installed_ollama_tags(timeout=1.5)
    ollama_info = {
        "reachable": tags is not None,
        "source": ollama_source,
        "installed_model_count": len(tags) if tags is not None else 0,
    }

    # Hardware summary
    try:
        hw = detect_hardware()
        hw_info: Dict[str, Any] = {
            "ram_total_gb": round(float(hw.ram_total_gb), 2),
            "ram_available_gb": round(float(hw.ram_available_gb), 2),
            "cpu_physical_cores": int(hw.cpu_physical_cores),
            "cpu_logical_cores": int(hw.cpu_logical_cores),
            "has_avx2": bool(hw.has_avx2),
            "has_neon": bool(hw.has_neon),
            "gpu_summary": hw.gpu_summary(lang="EN"),
        }
    except Exception as exc:
        hw_info = {"error": type(exc).__name__}

    # Sanitized MCP server summary (no env, headers, or URL query secrets)
    try:
        mcp_mgr = MCPManager()
        servers = mcp_mgr.list_servers()
        sanitized_servers = [
            {
                "name": str(s.get("name", "")),
                "transport": str(s.get("transport", "")),
                "enabled": bool(s.get("enabled", False)),
                "cached_tools_count": len(s.get("tools_cache") or []),
            }
            for s in servers
        ]
        mcp_info = {
            "server_count": len(sanitized_servers),
            "enabled_count": sum(1 for s in sanitized_servers if s["enabled"]),
            "servers": sanitized_servers,
        }
    except Exception as exc:
        mcp_info = {"error": type(exc).__name__, "server_count": 0, "enabled_count": 0, "servers": []}

    overall_status = "ok" if (py_ok and all_core_ok and data_writable) else "degraded"

    return {
        "version": __version__,
        "status": overall_status,
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
            "platform": platform.platform(),
            "ok": py_ok,
        },
        "dependencies": {
            "core": core_status,
            "optional": opt_status,
            "all_core_ok": all_core_ok,
        },
        "paths": {
            "data_root": str(DATA_ROOT),
            "cache_dir": str(CACHE_DIR),
            "logs_dir": str(LOGS_DIR),
            "is_system_install": bool(IS_SYSTEM_INSTALL),
            "writable": data_writable and cache_writable and logs_writable,
        },
        "secrets": {
            "storage_mode": storage_info["mode"],
            "backend": storage_info["backend"],
            "reason": storage_info["reason"],
            "keys_file_exists": bool(storage_info["keys_file_exists"]),
            "configured_key_names": configured_key_names,
            "configured_key_count": len(configured_key_names),
        },
        "ollama": ollama_info,
        "hardware": hw_info,
        "mcp": mcp_info,
    }


def format_doctor_text(report: Dict[str, Any]) -> str:
    lines = [
        f"OmniAgent_IDE v{report.get('version', __version__)} Doctor — Status: {report['status'].upper()}",
        f"Python: {report['python']['version']} ({report['python']['platform']})",
        f"Core deps OK: {report['dependencies']['all_core_ok']}",
        f"DATA_ROOT: {report['paths']['data_root']} (writable={report['paths']['writable']})",
        (
            f"Secrets storage: {report['secrets']['storage_mode']} "
            f"(backend={report['secrets']['backend']}, configured_keys={len(report['secrets']['configured_key_names'])})"
        ),
        (
            f"Ollama: reachable={report['ollama']['reachable']} "
            f"(source={report['ollama']['source']}, models={report['ollama']['installed_model_count']})"
        ),
    ]
    hw = report.get("hardware", {})
    if "ram_total_gb" in hw:
        lines.append(
            f"Hardware: RAM {hw['ram_total_gb']} GB | CPU {hw['cpu_logical_cores']} threads | GPU: {hw['gpu_summary']}"
        )
    mcp = report.get("mcp", {})
    lines.append(f"MCP: {mcp.get('enabled_count', 0)}/{mcp.get('server_count', 0)} enabled")
    return "\n".join(lines)


def run_doctor(as_json: bool = False) -> Dict[str, Any]:
    report = collect_doctor_report()
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_doctor_text(report))
    return report
