# -*- mode: python ; coding: utf-8 -*-
# OmniAgent_IDE - PyInstaller Windows Standalone .exe Spec (windows/OmniAgent_IDE.spec)
# Builds with embedded assets/omniagent_ide.ico icon and UAC administrator elevation (uac_admin=True).

from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None
ROOT = Path(SPECPATH).resolve().parent
ICON_ICO = ROOT / "assets" / "omniagent_ide.ico"

hidden_imports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSvg",
    "ollama",
    "psutil",
    "requests",
    "bs4",
    "duckduckgo_search",
    "rapidocr_onnxruntime",
    "pygments",
    "pygments.lexers",
    "pygments.formatters",
    "tenacity",
    "openai",
    "google.genai",
] + collect_submodules("pygments.lexers")

datas = [
    (str(ROOT / "modelfiles" / "omni_base.Modelfile"), "modelfiles"),
    (str(ROOT / "assets" / "omniagent_ide.svg"), "assets"),
    (str(ROOT / "assets" / "omniagent_ide.png"), "assets"),
    (str(ROOT / "assets" / "omniagent_ide.ico"), "assets"),
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OmniAgent_IDE",
    icon=str(ICON_ICO) if ICON_ICO.exists() else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    uac_admin=True,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="OmniAgent_IDE",
)
