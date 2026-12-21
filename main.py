import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

# Add source root to sys.path (PyInstaller frozen compatible)
if not getattr(sys, "frozen", False):
    _SRC_ROOT = Path(__file__).resolve().parent
    if str(_SRC_ROOT) not in sys.path:
        sys.path.insert(0, str(_SRC_ROOT))

from core.doctor import run_doctor
from core.factory_reset import factory_reset, reset_onboarding
from core.logger import setup_runtime_logging
from core.paths import CACHE_DIR, ensure_runtime_dirs
from tools import TOOLS


def run_stress_test():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print("=== OMNIAGENT_IDE STRESS TEST STARTING ===")

    ensure_runtime_dirs()
    cache_dir = CACHE_DIR
    test_results_file = cache_dir / "test_results.txt"

    results = []

    # Scenario 1: File Write Benchmark
    start_time = time.time()
    for i in range(10):
        TOOLS["write_file"](str(cache_dir / f"test_{i}.txt"), f"Test data {i}")
    write_time = time.time() - start_time
    results.append(f"10 File Writes: {write_time:.2f}s")

    # Scenario 2: Terminal Command Benchmark
    start_time = time.time()
    for i in range(5):
        TOOLS["execute_terminal"]("echo test", timeout=2, shell=True)
    term_time = time.time() - start_time
    results.append(f"5 Terminal Commands: {term_time:.2f}s")

    try:
        import psutil
        ram_usage = psutil.virtual_memory().percent
        results.append(f"RAM Usage at End: {ram_usage}%")
    except ImportError:
        results.append("psutil not installed; RAM unavailable.")

    with open(test_results_file, "w", encoding="utf-8") as f:
        f.write("\n".join(results))

    print("\n".join(results))
    print(f"\nTest complete. Results saved: {test_results_file}")
    sys.exit(0)


def parse_cli_args(argv=None):
    parser = argparse.ArgumentParser(description="OmniAgent_IDE Launcher")
    parser.add_argument(
        "target_dir",
        nargs="?",
        default=None,
        help="Optional target Host PC project directory to attach on launch",
    )
    parser.add_argument(
        "--workspace",
        "-w",
        dest="workspace",
        default=None,
        help="Target Host PC workspace directory to attach on launch",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Run headless smoke/stress test",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Run secret-safe system health diagnostics",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON output (used with --doctor)",
    )
    parser.add_argument(
        "--mock-ai",
        action="store_true",
        help="Run with deterministic offline mock LLM responses (no API keys required)",
    )
    parser.add_argument(
        "--reset-onboarding",
        action="store_true",
        help="Soft reset: re-open OOBE setup wizard (preserves API keys and chats)",
    )
    parser.add_argument(
        "--factory-reset",
        action="store_true",
        help="Full factory reset: clears settings and cache (backs up keys.json.bak)",
    )
    parser.add_argument(
        "--no-backup-keys",
        action="store_true",
        help="Skip keys.json backup when used with --factory-reset",
    )
    return parser.parse_args(argv)


def resolve_initial_workspace(args) -> str | None:
    candidate = args.workspace or args.target_dir
    if not candidate:
        return None
    p = Path(candidate).expanduser().resolve()
    if p.exists() and p.is_dir():
        return str(p)
    print(f"[WARNING] Specified workspace directory not found or not a folder: {candidate}")
    return None


def has_existing_user_data(cache_dir: Optional[Path] = None) -> bool:
    """Returns True if keys.json, non-empty models.json, or chats/*.json already exist."""
    cdir = Path(cache_dir) if cache_dir is not None else CACHE_DIR
    keys_file = cdir / "keys.json"
    if keys_file.exists():
        try:
            raw_keys = json.loads(keys_file.read_text(encoding="utf-8"))
            if isinstance(raw_keys, dict):
                if raw_keys.get("__storage__") == "keyring":
                    return True
                if any(
                    not str(k).startswith("__") and str(v or "").strip()
                    for k, v in raw_keys.items()
                ):
                    return True
        except Exception:
            pass

    models_file = cdir / "models.json"
    if models_file.exists():
        try:
            raw_models = json.loads(models_file.read_text(encoding="utf-8"))
            if isinstance(raw_models, list) and len(raw_models) > 0:
                return True
        except Exception:
            pass

    chats_dir = cdir / "chats"
    if chats_dir.exists() and chats_dir.is_dir():
        try:
            if any(chats_dir.glob("*.json")):
                return True
        except Exception:
            pass
    return False


def should_run_oobe(
    settings_mgr,
    *,
    mock_ai: bool = False,
    force_oobe: bool = False,
    cache_dir: Optional[Path] = None,
) -> bool:
    """Decides whether to display the first-run OOBE wizard."""
    if mock_ai:
        return False
    if force_oobe:
        return True
    if settings_mgr.is_onboarding_completed():
        return False
    if has_existing_user_data(cache_dir):
        settings_mgr.complete_onboarding()
        return False
    return True


def main():
    args = parse_cli_args()

    # Headless commands run BEFORE importing PySide6 / creating QApplication
    if args.doctor:
        ensure_runtime_dirs()
        setup_runtime_logging(install_hooks=False)
        run_doctor(as_json=bool(args.json))
        sys.exit(0)

    if args.test:
        ensure_runtime_dirs()
        setup_runtime_logging(install_hooks=False)
        run_stress_test()
        return

    ensure_runtime_dirs()
    runtime_log = setup_runtime_logging(install_hooks=True)

    force_oobe = bool(args.reset_onboarding or args.factory_reset)
    if args.factory_reset:
        res = factory_reset(backup_keys=not args.no_backup_keys)
        runtime_log.info("Factory reset executed (backup=%s)", bool(res.get("backed_up_keys_path")))
        print(f"[Factory Reset] Completed. Backed up keys: {res.get('backed_up_keys_path') or 'none'}")
    elif args.reset_onboarding:
        reset_onboarding()
        runtime_log.info("Onboarding reset requested via CLI.")
        print("[Reset Onboarding] First-run setup reset (API keys preserved).")

    if args.mock_ai:
        os.environ["OMNIAGENT_MOCK_AI"] = "1"

    initial_workspace = resolve_initial_workspace(args)
    runtime_log.info("Starting GUI (mock_ai=%s, workspace=%s)", bool(args.mock_ai), initial_workspace or "none")

    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        runtime_log.error("PySide6 is not installed.")
        print("ERROR: PySide6 is not installed! Please run 'pip install PySide6'.")
        sys.exit(1)

    from core.catalog import CatalogManager
    from core.model_registry import ModelRegistry
    from core.settings import SettingsManager
    from ui.main_window import MainWindow
    from ui.oobe_wizard import OOBEWizard
    from ui.theme_manager import apply_settings_to_app

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)

    settings_mgr = SettingsManager()
    apply_settings_to_app(app, settings_mgr.get_all())

    if should_run_oobe(settings_mgr, mock_ai=bool(args.mock_ai), force_oobe=force_oobe):
        wizard = OOBEWizard(
            settings_mgr,
            model_registry=ModelRegistry(),
            catalog_manager=CatalogManager(),
            fullscreen=False,
        )
        wizard.exec()
        apply_settings_to_app(app, settings_mgr.get_all())

    window = MainWindow(
        initial_workspace=initial_workspace,
        settings_manager=settings_mgr,
        mock_ai=bool(args.mock_ai),
    )
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
