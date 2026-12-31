"""Resource and user-config path resolution supporting dev & PyInstaller frozen builds."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_bundle_root() -> Path:
    """Return root directory containing bundled read-only assets."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[2]


def get_exe_dir() -> Path:
    """Return directory containing the executable (or project root in dev mode)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def get_bundled_fonts_dir() -> Path:
    return get_bundle_root() / "assets" / "fonts"


def get_external_fonts_dir() -> Path:
    return get_exe_dir() / "assets" / "fonts"


def get_bundled_logos_dir() -> Path:
    return get_bundle_root() / "assets" / "logos"


def get_i18n_dir() -> Path:
    ext = get_exe_dir() / "assets" / "i18n"
    if ext.is_dir():
        return ext
    return get_bundle_root() / "assets" / "i18n"


def get_external_logos_dir() -> Path:
    return get_exe_dir() / "assets" / "logos"


def get_app_icon_path() -> Path:
    ext = get_exe_dir() / "assets" / "icons" / "app_icon.ico"
    if ext.is_file():
        return ext
    return get_bundle_root() / "assets" / "icons" / "app_icon.ico"


def _is_shared_shell_folder(directory: Path) -> bool:
    """Avoid cluttering Desktop / Downloads / Temp with a portable data/ folder when .exe is copied there."""
    resolved = directory.resolve()
    low_name = resolved.name.lower()
    if low_name in ("desktop", "downloads", "temp", "tmp", "桌面", "下载"):
        return True
    home = Path.home().resolve()
    for name in ("Desktop", "Downloads", "OneDrive/Desktop"):
        try:
            if resolved == (home / name).resolve():
                return True
        except OSError:
            pass
    return False


def _get_roaming_data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "FrameCraft"


def _seed_missing_user_files(target_dir: Path, source_dir: Path) -> None:
    """Non-destructively inherit existing presets/settings when updating into a fresh folder."""
    try:
        if not source_dir.is_dir() or source_dir.resolve() == target_dir.resolve():
            return
    except OSError:
        return
    for filename in ("presets.json", "settings.json"):
        src = source_dir / filename
        dst = target_dir / filename
        if src.is_file() and not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass


def get_user_data_dir() -> Path:
    """Return user data dir: Application Support on macOS, portable data/ on Windows dedicated folders."""
    if sys.platform == "darwin":
        mac_dir = Path.home() / "Library" / "Application Support" / "FrameCraft"
        mac_dir.mkdir(parents=True, exist_ok=True)
        return mac_dir

    roaming = _get_roaming_data_dir()
    exe_dir = get_exe_dir()
    if not _is_shared_shell_folder(exe_dir):
        if exe_dir.name.lower() == "dist" and (exe_dir.parent / "data").is_dir() and not (exe_dir / "data").is_dir():
            candidate = exe_dir.parent / "data"
        else:
            candidate = exe_dir / "data"
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            _seed_missing_user_files(candidate, roaming)
            return candidate
        except OSError:
            pass

    roaming.mkdir(parents=True, exist_ok=True)
    return roaming


def get_settings_path() -> Path:
    return get_user_data_dir() / "settings.json"


def get_user_fonts_dir() -> Path:
    """Writable directory for user-imported fonts."""
    target = get_user_data_dir() / "fonts"
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_user_logos_dir() -> Path:
    """Writable directory for user-imported camera brand logos."""
    target = get_user_data_dir() / "logos"
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_presets_path() -> Path:
    return get_user_data_dir() / "presets.json"


def get_ai_config_path() -> Path:
    """Separate local file for AI API credentials so sharing presets/settings never leaks keys."""
    return get_user_data_dir() / "ai_config.json"
