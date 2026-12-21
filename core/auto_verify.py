"""Conservative post-edit lint/test runner discovery & feedback loop (`AutoVerify`)."""

import json
import shutil
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.privilege_bridge import run_popen_interruptible


def discover_verifiers(workspace_dir: Union[str, Path]) -> List[Dict[str, Any]]:
    """
    Conservatively discovers available test/lint runners for `workspace_dir`.
    Never invents arbitrary shell commands; checks explicit project markers and binaries.
    """
    ws = Path(workspace_dir).expanduser().resolve(strict=False)
    if not ws.exists() or not ws.is_dir():
        return []

    runners: List[Dict[str, Any]] = []

    # 1. Python: ruff / flake8 / pytest
    has_pyproject = (ws / "pyproject.toml").exists()
    has_tests_dir = (ws / "tests").is_dir()
    has_pytest_ini = (ws / "pytest.ini").exists() or (ws / "setup.cfg").exists()
    has_ruff_cfg = (ws / "ruff.toml").exists() or (ws / ".ruff.toml").exists()

    if has_ruff_cfg or has_pyproject:
        ruff_bin = shutil.which("ruff")
        if ruff_bin:
            runners.append({"name": "ruff", "argv": [ruff_bin, "check", "."]})

    if (ws / ".flake8").exists():
        flake_bin = shutil.which("flake8")
        if flake_bin:
            runners.append({"name": "flake8", "argv": [flake_bin]})

    if has_tests_dir or has_pytest_ini:
        pytest_bin = shutil.which("pytest")
        if pytest_bin:
            runners.append({"name": "pytest", "argv": [pytest_bin, "-q"]})
        else:
            try:
                import pytest  # noqa: F401
                runners.append({"name": "pytest", "argv": [sys.executable, "-m", "pytest", "-q"]})
            except Exception:
                pass

    # 2. Node.js: npm test (only if package.json defines a real test script)
    pkg_json = ws / "package.json"
    if pkg_json.exists() and pkg_json.is_file():
        npm_bin = shutil.which("npm")
        if npm_bin:
            try:
                pkg = json.loads(pkg_json.read_text(encoding="utf-8", errors="ignore"))
                test_script = str(((pkg.get("scripts") or {}).get("test") or "")).strip()
                if test_script and "no test specified" not in test_script.lower():
                    runners.append({"name": "npm_test", "argv": [npm_bin, "test", "--silent"]})
            except Exception:
                pass

    # 3. Rust: cargo test
    if (ws / "Cargo.toml").exists():
        cargo_bin = shutil.which("cargo")
        if cargo_bin:
            runners.append({"name": "cargo_test", "argv": [cargo_bin, "test", "--quiet"]})

    # 4. Go: go test
    if (ws / "go.mod").exists():
        go_bin = shutil.which("go")
        if go_bin:
            runners.append({"name": "go_test", "argv": [go_bin, "test", "./..."]})

    return runners


def run_auto_verify(
    workspace_dir: Union[str, Path],
    *,
    cancel_event: Optional[threading.Event] = None,
    timeout: int = 30,
    max_runners: int = 2,
    runners: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Runs up to `max_runners` discovered verifiers with `shell=False` and returns feedback."""
    ws = Path(workspace_dir).expanduser().resolve(strict=False)
    selected = (runners if runners is not None else discover_verifiers(ws))[: max(1, int(max_runners))]
    if not selected:
        return {
            "success": True,
            "ran": 0,
            "passed": [],
            "failed": [],
            "results": [],
            "feedback": "",
        }

    results: List[Dict[str, Any]] = []
    passed: List[str] = []
    failed: List[str] = []
    feedback_lines: List[str] = []

    for r in selected:
        if cancel_event is not None and cancel_event.is_set():
            break
        name = str(r.get("name") or "verifier")
        argv = list(r.get("argv") or [])
        if not argv:
            continue
        res = run_popen_interruptible(
            argv,
            shell=False,
            cwd=str(ws),
            timeout=timeout,
            cancel_event=cancel_event,
            stdout_limit=2500,
            stderr_limit=1500,
        )
        entry = {
            "name": name,
            "argv": argv,
            "success": bool(res.get("success")),
            "returncode": res.get("returncode"),
            "stdout": str(res.get("stdout") or ""),
            "stderr": str(res.get("stderr") or ""),
            "error": str(res.get("error") or ""),
        }
        results.append(entry)
        if entry["success"]:
            passed.append(name)
        else:
            failed.append(name)
            detail = (entry["stderr"] or entry["stdout"] or entry["error"]).strip()[:800]
            feedback_lines.append(f"[{name} FAILED (rc={entry['returncode']})]\n{detail}")

    return {
        "success": len(failed) == 0,
        "ran": len(results),
        "passed": passed,
        "failed": failed,
        "results": results,
        "feedback": "\n\n".join(feedback_lines),
    }
