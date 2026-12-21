"""
OmniAgent_IDE - Kalıcı Kişiselleştirme ve Ayarlar Motoru (core/settings.py)
Sürüm: 1.0
Tanım:
- Kullanıcı adı, dil (TR/EN), tema profili, UI/Kod yazı tipleri ve ilk açılış sihirbazı
  durumunu core/paths.py üzerindeki CACHE_DIR/settings.json dosyasına atomik olarak kaydeder.
- Her zaman OmniAgent_IDE PROJECT_ROOT/cache içinde kalır (Host PC workspace'e sızmaz).
"""

import json
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from core.atomic_io import atomic_write_json
from core.paths import CACHE_DIR

SETTINGS_FILE = CACHE_DIR / "settings.json"

VALID_LANGUAGES = ("EN", "TR")
VALID_THEMES = ("dark_obsidian", "midnight_cyber", "nord_slate", "light_clean")
VALID_AI_PREFERENCES = ("cloud", "local", "hybrid")
VALID_EFFORTS = ("Low", "Medium", "High", "Max")
VALID_EXECUTION_MODES = ("Turbo", "Full Ask", "Read-Only")

DEFAULT_SETTINGS: Dict[str, Any] = {
    "user_name": "",
    "language": "EN",
    "theme": "dark_obsidian",
    "ui_font_family": "Segoe UI",
    "ui_font_size": 13,
    "code_font_family": "Consolas",
    "code_font_size": 12,
    "onboarding_completed": False,
    "ai_preference": "hybrid",
    "default_effort": "Medium",
    "default_execution_mode": "Turbo",
    "auto_verify_enabled": False,
    "auto_tuned_hardware": {
        "num_ctx": 8192,
        "num_gpu": -1,
        "num_thread": 4,
    },
}


def _normalize_settings(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Ayar sözlüğünü doğrular ve geçerli aralıklara normalize eder."""
    merged = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        merged.update(raw)

    user_name = str(merged.get("user_name", "") or "").strip()[:60]

    lang = str(merged.get("language", "EN") or "EN").strip().upper()
    if lang not in VALID_LANGUAGES:
        lang = "EN"

    theme = str(merged.get("theme", "dark_obsidian") or "dark_obsidian").strip().lower()
    if theme not in VALID_THEMES:
        theme = "dark_obsidian"

    ui_font_family = str(merged.get("ui_font_family", "Segoe UI") or "Segoe UI").strip() or "Segoe UI"
    code_font_family = str(merged.get("code_font_family", "Consolas") or "Consolas").strip() or "Consolas"

    try:
        ui_font_size = int(merged.get("ui_font_size", 13))
    except (TypeError, ValueError):
        ui_font_size = 13
    ui_font_size = max(9, min(ui_font_size, 24))

    try:
        code_font_size = int(merged.get("code_font_size", 12))
    except (TypeError, ValueError):
        code_font_size = 12
    code_font_size = max(9, min(code_font_size, 24))

    onboarding_completed = bool(merged.get("onboarding_completed", False))

    ai_pref = str(merged.get("ai_preference", "hybrid") or "hybrid").strip().lower()
    if ai_pref not in VALID_AI_PREFERENCES:
        ai_pref = "hybrid"

    eff_raw = str(merged.get("default_effort", "Medium") or "Medium").strip().capitalize()
    default_effort = eff_raw if eff_raw in VALID_EFFORTS else "Medium"

    mode_raw = str(merged.get("default_execution_mode", "Turbo") or "Turbo").strip()
    mode_map = {"turbo": "Turbo", "full ask": "Full Ask", "read-only": "Read-Only", "readonly": "Read-Only"}
    default_execution_mode = mode_map.get(mode_raw.lower(), "Turbo")

    auto_verify_enabled = bool(merged.get("auto_verify_enabled", False))

    hw_raw = merged.get("auto_tuned_hardware")
    if not isinstance(hw_raw, dict):
        hw_raw = {}
    try:
        hw_ctx = max(2048, min(int(hw_raw.get("num_ctx", 8192)), 131072))
    except (TypeError, ValueError):
        hw_ctx = 8192
    try:
        hw_gpu = int(hw_raw.get("num_gpu", -1))
    except (TypeError, ValueError):
        hw_gpu = -1
    try:
        hw_thr = max(1, min(int(hw_raw.get("num_thread", 4)), 64))
    except (TypeError, ValueError):
        hw_thr = 4

    return {
        "user_name": user_name,
        "language": lang,
        "theme": theme,
        "ui_font_family": ui_font_family,
        "ui_font_size": ui_font_size,
        "code_font_family": code_font_family,
        "code_font_size": code_font_size,
        "onboarding_completed": onboarding_completed,
        "ai_preference": ai_pref,
        "default_effort": default_effort,
        "default_execution_mode": default_execution_mode,
        "auto_verify_enabled": auto_verify_enabled,
        "auto_tuned_hardware": {
            "num_ctx": hw_ctx,
            "num_gpu": hw_gpu,
            "num_thread": hw_thr,
        },
    }


class SettingsManager:
    """Thread-safe ve atomik JSON yazımlı kalıcı ayar yöneticisi."""

    def __init__(self, settings_path: Optional[Path] = None):
        self._lock = threading.RLock()
        self.settings_path = Path(settings_path) if settings_path else SETTINGS_FILE
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self._data: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> Dict[str, Any]:
        """settings.json dosyasını diskten okur; yoksa varsayılanları belleğe yükler."""
        with self._lock:
            if not self.settings_path.exists():
                self._data = dict(DEFAULT_SETTINGS)
                return dict(self._data)
            try:
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                self._data = _normalize_settings(raw if isinstance(raw, dict) else {})
            except Exception as e:
                print(f"[Settings] settings.json okuma uyarısı: {e}")
                self._data = dict(DEFAULT_SETTINGS)
            return dict(self._data)

    def _save_locked(self) -> None:
        atomic_write_json(self.settings_path, self._data, mode=0o600)

    def get_all(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def is_onboarding_completed(self) -> bool:
        with self._lock:
            return bool(self._data.get("onboarding_completed", False))

    def update(self, changes: Dict[str, Any]) -> Dict[str, Any]:
        """Verilen alanları normalize edip atomik biçimde diske kaydeder."""
        with self._lock:
            merged = dict(self._data)
            merged.update(changes or {})
            self._data = _normalize_settings(merged)
            self._save_locked()
            return dict(self._data)

    def complete_onboarding(self, changes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """İlk açılış kurulum sihirbazını tamamlayarak ayarları kalıcı kaydeder."""
        payload = dict(changes or {})
        payload["onboarding_completed"] = True
        return self.update(payload)

    def reset_defaults(self, keep_onboarding: bool = True) -> Dict[str, Any]:
        """Görünüm ve dil ayarlarını varsayılan değerlere sıfırlar."""
        payload = dict(DEFAULT_SETTINGS)
        if keep_onboarding:
            payload["onboarding_completed"] = True
            payload["user_name"] = self.get("user_name", "")
        return self.update(payload)
