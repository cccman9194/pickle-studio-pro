# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Pickle Studio Pro — Standalone Windows x64 Distribution."""

from pathlib import Path

block_cipher = None
ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "assets" / "pickle_studio_pro.ico"), "assets"),
    (str(ROOT / "assets" / "pickle_studio_pro.png"), "assets"),
    (str(ROOT / "ui" / "index.html"), "ui"),
]

hiddenimports = [
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebChannel",
    "PyQt6.QtPrintSupport",
    "pywinauto",
    "pywinauto.uia_defines",
    "pywinauto.controls.uiawrapper",
    "psutil",
    "comtypes",
    "comtypes.gen",
    "comtypes.stream",
    "sqlite3",
    "pickle_resource_engine",
    "pickle_uia_driver",
    "pickle_agent_orchestrator",
    "pickle_api_gateway",
    "pickle_dev_workbench",
    "pickle_app_factory",
]

excludes = [
    "torch", "torchvision", "torchaudio", "tensorflow", "keras",
    "scipy", "numpy", "pandas", "matplotlib", "cv2", "sklearn",
    "transformers", "chromadb", "lancedb", "onnxruntime",
    "PySide6", "tkinter", "customtkinter", "wx", "pygame",
    "IPython", "jupyter", "notebook", "pytest", "ruff",
]

a = Analysis(
    [str(ROOT / "pickle_super_agent.py")],
    pathex=[str(ROOT), str(ROOT / "Tools")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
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
    name="PickleStudioPro",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "pickle_studio_pro.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PickleStudioPro",
)
