"""
OmniAgent_İDE - Temiz Başlangıç & Fabrika Sıfırlaması Motoru (core/factory_reset.py)
Sürüm: 1.0
Tanım:
- reset_onboarding(): Yumuşak sıfırlama — yalnızca settings.json (onboarding_completed=False)
  ve görünüm varsayılanlarını sıfırlar; cache/keys.json ve sohbetleri korur.
- factory_reset(): Tam fabrika sıfırlaması — cache/keys.json dosyasını opsiyonel chmod 600
  yedek ('keys.json.bak') alarak tüm yerel ayarları, model/katalog/MCP önbelleklerini ve
  isteğe bağlı sohbet geçmişini temiz başlangıç (OOBE) durumuna döndürür.
"""

import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.atomic_io import atomic_write_bytes
from core.paths import CACHE_DIR
from core.settings import DEFAULT_SETTINGS, SettingsManager


def _write_secret_backup(target: Path, data: bytes) -> None:
    """Creates/replaces a backup file atomically with strict 0600 permissions (no TOCTOU window)."""
    atomic_write_bytes(target, data, mode=0o600)


def reset_onboarding(cache_dir: Optional[Path] = None) -> Dict[str, Any]:
    """
    Yumuşak sıfırlama (--reset-onboarding):
    onboarding_completed=False yapar ve görünüm/dil ayarlarını global EN varsayılanına döndürür.
    API anahtarlarına (cache/keys.json) ve sohbet kayıtlarına (cache/chats/) dokunmaz.
    """
    target_cache = Path(cache_dir) if cache_dir else CACHE_DIR
    settings_path = target_cache / "settings.json"
    mgr = SettingsManager(settings_path=settings_path)
    fresh = dict(DEFAULT_SETTINGS)
    fresh["onboarding_completed"] = False
    saved = mgr.update(fresh)
    return {
        "success": True,
        "mode": "soft_reset_onboarding",
        "settings_path": str(settings_path),
        "settings": saved,
        "keys_preserved": True,
    }


def factory_reset(
    cache_dir: Optional[Path] = None,
    *,
    backup_keys: bool = True,
    delete_chats: bool = True,
) -> Dict[str, Any]:
    """
    Tam fabrika sıfırlaması (--factory-reset):
    - backup_keys=True ise cache/keys.json güvenli izinlerle (chmod 600) keys.json.bak olarak yedeklenir.
    - settings.json, models.json, catalog.json, mcp_servers.json, global_archive.json, memory_*.json
      ve isteğe bağlı olarak chats/*.json temizlenir.
    """
    target_cache = Path(cache_dir) if cache_dir else CACHE_DIR
    target_cache.mkdir(parents=True, exist_ok=True)

    backed_up_keys_path: Optional[str] = None
    keys_file = target_cache / "keys.json"
    if keys_file.exists():
        if backup_keys:
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = target_cache / f"keys.json.{ts}.bak"
            latest_backup = target_cache / "keys.json.bak"
            raw_bytes = keys_file.read_bytes()
            for bp in (backup_path, latest_backup):
                _write_secret_backup(bp, raw_bytes)
            backed_up_keys_path = str(latest_backup)
        try:
            keys_file.unlink()
        except OSError:
            pass

    removed_files: List[str] = []
    static_targets = (
        "settings.json",
        "models.json",
        "catalog.json",
        "mcp_servers.json",
        "global_archive.json",
        "memory.json",
        "test_results.txt",
    )
    for fname in static_targets:
        fp = target_cache / fname
        if fp.exists():
            try:
                fp.unlink()
                removed_files.append(fname)
            except OSError:
                pass

    for mem_fp in target_cache.glob("memory_*.json"):
        try:
            mem_fp.unlink()
            removed_files.append(mem_fp.name)
        except OSError:
            pass

    removed_chats = 0
    if delete_chats:
        chats_dir = target_cache / "chats"
        if chats_dir.exists() and chats_dir.is_dir():
            for cf in chats_dir.glob("*.json"):
                try:
                    cf.unlink()
                    removed_chats += 1
                except OSError:
                    pass

    return {
        "success": True,
        "mode": "factory_reset",
        "cache_dir": str(target_cache),
        "backed_up_keys_path": backed_up_keys_path,
        "removed_files": removed_files,
        "removed_chats": removed_chats,
    }
