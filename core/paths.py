"""
OmniAgent_İDE - Merkezi, Frozen ve Sistem Kurulumu Uyumlu Yol Çözümleyici (core/paths.py)
Sürüm: 2.0
Tanım:
- Normal Python çalışmasında ve portable `.exe` modunda `cache/` ve `loglar/` dizinlerini
  doğrudan `PROJECT_ROOT` (depo / `.exe` yanı) içinde tutar.
- `.deb` (`/opt/omniagent-ide`) veya Windows `Setup.exe` (`C:\\Program Files\\OmniAgent_IDE`)
  gibi salt-okunur sistem kurulumlarında yazılabilirlik denetimi yaparak kalıcı verileri
  otomatik olarak kullanıcı profiline (`~/.local/share/OmniAgent_IDE` veya
  `%LOCALAPPDATA%\\OmniAgent_IDE`) yönlendirir.
- Paketlenmiş salt-okunur şablon ve ikonlar için `BUNDLE_ROOT` yedeği sunar.
"""

import os
import platform
import sys
from pathlib import Path
from typing import Callable, Optional

IS_FROZEN: bool = bool(getattr(sys, "frozen", False))

if IS_FROZEN:
    PROJECT_ROOT: Path = Path(sys.executable).resolve().parent
    BUNDLE_ROOT: Path = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT)).resolve()
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
    BUNDLE_ROOT = PROJECT_ROOT

APP_ROOT: Path = PROJECT_ROOT


def get_user_data_root() -> Path:
    """İşletim sistemine uygun kullanıcı yazılabilir uygulama veri kökünü döndürür."""
    sys_name = platform.system()
    if sys_name == "Windows":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "OmniAgent_IDE"
    if sys_name == "Darwin":
        return Path.home() / "Library" / "Application Support" / "OmniAgent_IDE"
    xdg_data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg_data) / "OmniAgent_IDE"


def is_dir_writable(path: Path) -> bool:
    """Belirtilen dizinin mevcut kullanıcı tarafından yazılabilir olup olmadığını güvenli biçimde test eder."""
    try:
        if not path.exists() or not path.is_dir():
            return False
        probe = path / f".omniagent_write_probe_{os.getpid()}"
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        probe.unlink()
        return True
    except OSError:
        return False


def resolve_runtime_data_root(
    app_root: Path,
    is_writable_fn: Optional[Callable[[Path], bool]] = None,
) -> Path:
    """
    Yazılabilir veri kökünü (DATA_ROOT) belirler:
    1. OMNIAGENT_DATA_DIR ortam değişkeni tanımlıysa doğrudan onu kullanır.
    2. app_root yazılabilirse portable/geliştirme modu olarak app_root döner.
    3. app_root salt-okunursa (/opt/omniagent-ide, Program Files vb.) kullanıcı profili döner.
    """
    override = str(os.environ.get("OMNIAGENT_DATA_DIR", "") or "").strip()
    if override:
        return Path(override).expanduser().resolve()

    checker = is_writable_fn or is_dir_writable
    if checker(app_root):
        return app_root
    return get_user_data_root()


DATA_ROOT: Path = resolve_runtime_data_root(PROJECT_ROOT)
IS_SYSTEM_INSTALL: bool = DATA_ROOT.resolve() != PROJECT_ROOT.resolve()

CACHE_DIR: Path = DATA_ROOT / "cache"
CHATS_DIR: Path = CACHE_DIR / "chats"
REPOS_DIR: Path = CACHE_DIR / "repos"
CHECKPOINTS_DIR: Path = DATA_ROOT / "checkpoints"
BLUEPRINTS_DIR: Path = DATA_ROOT / "blueprints"
SKILLS_DIR: Path = DATA_ROOT / "skills"
ADDONS_DIR: Path = DATA_ROOT / "addons"
LOGS_DIR: Path = DATA_ROOT / "loglar"
MODELFILES_DIR: Path = PROJECT_ROOT / "modelfiles"
ASSETS_DIR: Path = PROJECT_ROOT / "assets"


def ensure_runtime_dirs() -> None:
    """Kalıcı çalışma zamanı dizinlerinin varlığını garantiye alır (salt-okunur sistem dizinine dokunmaz)."""
    targets = [CACHE_DIR, CHATS_DIR, CHECKPOINTS_DIR, BLUEPRINTS_DIR, SKILLS_DIR, ADDONS_DIR, LOGS_DIR]
    if not IS_SYSTEM_INSTALL:
        targets.append(MODELFILES_DIR)
    for d in targets:
        d.mkdir(parents=True, exist_ok=True)


def get_base_modelfile_path() -> Path:
    """
    Birleşik omni_base.Modelfile yolunu döndürür.
    Önce PROJECT_ROOT/modelfiles, yoksa BUNDLE_ROOT/modelfiles içine bakar.
    """
    local_candidate = MODELFILES_DIR / "omni_base.Modelfile"
    if local_candidate.exists():
        return local_candidate
    bundled_candidate = BUNDLE_ROOT / "modelfiles" / "omni_base.Modelfile"
    if bundled_candidate.exists():
        return bundled_candidate
    return local_candidate


def get_app_icon_path() -> Optional[Path]:
    """Uygulama ikonunu (PNG/SVG/ICO) PROJECT_ROOT veya BUNDLE_ROOT altından döndürür."""
    names = ("omniagent_ide.png", "omniagent_ide.svg", "omniagent_ide.ico")
    for root in (ASSETS_DIR, BUNDLE_ROOT / "assets"):
        for fname in names:
            cand = root / fname
            if cand.exists():
                return cand
    return None
