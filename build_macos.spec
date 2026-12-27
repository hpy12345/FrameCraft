# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for native macOS .app bundle (影框印记_FrameCraft.app)."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve()
ICNS_PATH = ROOT / "assets" / "icons" / "app_icon.icns"

a = Analysis(
    [str(ROOT / "src" / "framecraft" / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[
        (str(ROOT / "assets" / "fonts"), "assets/fonts"),
        (str(ROOT / "assets" / "logos"), "assets/logos"),
        (str(ROOT / "assets" / "icons"), "assets/icons"),
        (str(ROOT / "assets" / "i18n"), "assets/i18n"),
    ],
    hiddenimports=[
        "PIL.ImageCms",
        "exifread",
        "piexif",
        "tifffile",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQuick",
        "PySide6.QtQml",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtBluetooth",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "tkinter",
        "pytest",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FrameCraft",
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

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="FrameCraft",
)

app = BUNDLE(
    coll,
    name="影框印记_FrameCraft.app",
    icon=str(ICNS_PATH) if ICNS_PATH.is_file() else None,
    bundle_identifier="com.framecraft.app",
    info_plist={
        "CFBundleName": "影框印记",
        "CFBundleDisplayName": "影框印记 · FrameCraft",
        "CFBundleShortVersionString": "2.1.0",
        "CFBundleVersion": "2.1.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "12.0",
    },
)
