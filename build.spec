# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build spec for TikFollow Manager (Windows desktop application).

Build:
    .\\.venv\\Scripts\\pyinstaller.exe --noconfirm --clean build.spec

Output:
    dist/TikFollowManager/TikFollowManager.exe
"""

from pathlib import Path

project_root = Path(SPECPATH).resolve()  # noqa: F821

a = Analysis(  # noqa: F821
    [str(project_root / "app" / "main.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TikFollowManager",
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
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TikFollowManager",
)
