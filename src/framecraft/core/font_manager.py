"""Font discovery and ultra-clean classic font list (Wang Xizhi > ZhiMangXing, Montserrat, 华文行楷, 宋体, Segoe UI)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from PySide6.QtGui import QFontDatabase

from framecraft.paths import (
    get_bundled_fonts_dir,
    get_external_fonts_dir,
    get_user_fonts_dir,
)

WANG_XIZHI_KEYWORDS: tuple[str, ...] = (
    "王羲之",
    "兰亭",
    "圣教",
    "wangxizhi",
    "lanting",
    "xizhi",
)
FONT_EXTENSIONS: tuple[str, ...] = (".ttf", ".otf", ".ttc")

# Curated minimal classic Chinese fonts (仿宋、楷体、微软雅黑 removed as requested)
_CLASSIC_CHINESE_FONTS: list[tuple[str, str]] = [
    ("STXingkai", "华文行楷"),
    ("Xingkai SC", "华文行楷"),
    ("华文行楷", "华文行楷"),
    ("SimSun", "宋体"),
    ("Songti SC", "宋体"),
    ("宋体", "宋体"),
]

# Curated minimal classic English fonts (Segoe UI on Windows, SF Pro / Helvetica Neue on macOS)
_CLASSIC_ENGLISH_FONTS: list[tuple[str, str]] = [
    ("Segoe UI", "Segoe UI"),
    ("Helvetica Neue", "Helvetica Neue"),
]


@dataclass
class RegisteredFont:
    family: str
    path: Path
    source: str  # "external" | "bundled" | "user"
    is_wang_xizhi: bool = False
    is_montserrat: bool = False
    is_zhimangxing: bool = False


def _matches_wang_xizhi(*texts: str) -> bool:
    for text in texts:
        low = (text or "").lower()
        if any(kw in low for kw in WANG_XIZHI_KEYWORDS):
            return True
    return False


def _matches_montserrat(*texts: str) -> bool:
    for text in texts:
        low = (text or "").lower().replace(" ", "")
        if "montserrat" in low:
            return True
    return False


def _matches_zhimangxing(*texts: str) -> bool:
    for text in texts:
        low = (text or "").lower().replace(" ", "")
        if "zhimangxing" in low:
            return True
    return False


class FontManager:
    """Manages bundled (ZhiMangXing + Montserrat), external, user-imported, and minimal classic fonts."""

    def __init__(
        self,
        external_dir: Path | None = None,
        bundled_dir: Path | None = None,
        user_dir: Path | None = None,
    ) -> None:
        self.external_dir = external_dir if external_dir is not None else get_external_fonts_dir()
        self.bundled_dir = bundled_dir if bundled_dir is not None else get_bundled_fonts_dir()
        self.user_dir = user_dir if user_dir is not None else get_user_fonts_dir()
        self.registered: list[RegisteredFont] = []
        self._loaded_paths: set[str] = set()
        self._initialized = False

    def initialize(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self.rescan()

    def rescan(self) -> None:
        """Scan font directories and register any newly added TTF/OTF/TTC files."""
        self._initialized = True
        dirs: list[tuple[Path, str]] = [
            (self.external_dir, "external"),
            (self.bundled_dir, "bundled"),
            (self.user_dir, "user"),
        ]
        seen_real: set[str] = set()
        for folder, source in dirs:
            if not folder or not folder.is_dir():
                continue
            real_folder = str(folder.resolve()).lower()
            if real_folder in seen_real:
                continue
            seen_real.add(real_folder)
            self._scan_directory(folder, source)

    def _scan_directory(self, folder: Path, source: str) -> None:
        files = sorted(
            (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in FONT_EXTENSIONS),
            key=lambda p: (0 if _matches_wang_xizhi(p.name) else 1, p.name.lower()),
        )
        for path in files:
            self._register_font_file(path, source)

    def _register_font_file(self, path: Path, source: str) -> str | None:
        key = str(path.resolve()).lower()
        if key in self._loaded_paths:
            for item in self.registered:
                if str(item.path.resolve()).lower() == key:
                    return item.family
            return None

        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            return None
        families = QFontDatabase.applicationFontFamilies(font_id)
        if not families:
            return None
        family = families[0]
        self._loaded_paths.add(key)
        self.registered.append(
            RegisteredFont(
                family=family,
                path=path,
                source=source,
                is_wang_xizhi=_matches_wang_xizhi(path.name, family),
                is_montserrat=_matches_montserrat(path.name, family),
                is_zhimangxing=_matches_zhimangxing(path.name, family),
            )
        )
        return family

    def import_user_font(self, src_path: Path) -> str | None:
        self.initialize()
        if not src_path.is_file() or src_path.suffix.lower() not in FONT_EXTENSIONS:
            return None
        try:
            self.user_dir.mkdir(parents=True, exist_ok=True)
            dst = self.user_dir / src_path.name
            if dst.resolve() != src_path.resolve():
                shutil.copy2(src_path, dst)
            return self._register_font_file(dst, "user")
        except Exception:
            return self._register_font_file(src_path, "user")

    def get_default_signature_font(self) -> str:
        """Priority: Wang Xizhi > ZhiMangXing > external custom (non-Montserrat) > STXingkai > SimSun."""
        self.initialize()

        for source_rank in ("external", "bundled", "user"):
            for item in self.registered:
                if item.source == source_rank and item.is_wang_xizhi:
                    return item.family

        for item in self.registered:
            if item.is_zhimangxing:
                return item.family

        for item in self.registered:
            if item.source == "external" and not item.is_montserrat:
                return item.family

        system_families = set(QFontDatabase.families())
        for candidate in ("STXingkai", "Xingkai SC", "华文行楷", "SimSun", "Songti SC", "宋体", "PingFang SC", "Segoe UI", "Helvetica Neue"):
            if candidate in system_families:
                return candidate
        return "Segoe UI"

    def get_default_exif_font(self) -> str:
        """Priority: bundled Montserrat Medium > Segoe UI / Helvetica Neue."""
        self.initialize()
        for item in self.registered:
            if item.is_montserrat:
                return item.family
        system_families = set(QFontDatabase.families())
        for candidate in ("Montserrat", "Segoe UI", "Helvetica Neue"):
            if candidate in system_families:
                return candidate
        return "Segoe UI"

    def get_font_choices(self) -> list[tuple[str, str]]:
        """Return concise curated list: Wang Xizhi / bundled / user-imported + 华文行楷 + 宋体 + Segoe UI."""
        self.initialize()
        choices: list[tuple[str, str]] = []
        seen: set[str] = set()

        def add_choice(label: str, family: str) -> None:
            if family and family not in seen:
                seen.add(family)
                choices.append((label, family))

        # 1. External Wang Xizhi pinned first
        for item in self.registered:
            if item.is_wang_xizhi:
                add_choice(f"★ {item.family}", item.family)

        # 2. Bundled ZhiMangXing, Montserrat, and other external/user fonts
        for item in self.registered:
            if item.is_zhimangxing:
                add_choice("★ 钟齐志莽行书", item.family)
            elif item.is_montserrat:
                add_choice("★ Montserrat", item.family)
            elif item.source == "external":
                add_choice(f"★ {item.family}", item.family)
            elif item.source == "user":
                add_choice(f"● {item.family}", item.family)
            else:
                add_choice(f"★ {item.family}", item.family)

        # 3. Minimal classic Chinese fonts
        sys_set = set(QFontDatabase.families())
        added_cn_labels: set[str] = set()
        for fam, label in _CLASSIC_CHINESE_FONTS:
            if fam in sys_set and label not in added_cn_labels:
                added_cn_labels.add(label)
                add_choice(label, fam)

        # 4. Minimal classic English fonts (Segoe UI only)
        for fam, label in _CLASSIC_ENGLISH_FONTS:
            if fam in sys_set:
                add_choice(label, fam)

        if not choices and sys_set:
            fallback = sorted(sys_set)[0]
            add_choice(fallback, fallback)

        return choices

    def is_custom_font(self, family: str) -> bool:
        return any(item.family == family for item in self.registered)

    def list_registered_families(self) -> Iterable[str]:
        self.initialize()
        return [r.family for r in self.registered]
