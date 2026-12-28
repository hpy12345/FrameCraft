"""Camera brand logo discovery, color-preservation detection, and user import."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from framecraft.paths import (
    get_bundled_logos_dir,
    get_external_logos_dir,
    get_user_logos_dir,
)

LOGO_EXTENSIONS: tuple[str, ...] = (".svg", ".png")

_FRIENDLY_NAMES: dict[str, str] = {
    "nikon_yellow": "Nikon 经典黄标",
    "nikon": "Nikon 黑白标",
    "canon": "Canon",
    "sony": "SONY",
    "fujifilm": "FUJIFILM",
    "leica": "Leica",
    "hasselblad": "Hasselblad",
    "ricoh": "RICOH",
    "olympus": "OLYMPUS",
    "om_system": "OM SYSTEM",
    "lumix": "LUMIX",
    "pentax": "PENTAX",
    "sigma": "SIGMA",
    "apple": "Apple",
    "dji": "DJI",
    "xiaomi": "Xiaomi",
    "huawei": "HUAWEI",
    "generic_camera": "通用相机图标",
}

_HEX_FILL_RE = re.compile(r'#[0-9a-fA-F]{3,8}')
_DARK_FILL_ATTR_RE = re.compile(
    r'(fill\s*=\s*["\'])\s*(?:#000000|#000|black|rgb\(\s*0\s*,\s*0\s*,\s*0\s*\)|#111111|#141414|#150301)\s*(["\'])',
    re.IGNORECASE,
)
_DARK_FILL_CSS_RE = re.compile(
    r'(fill\s*:\s*)(?:#000000|#000|black|rgb\(\s*0\s*,\s*0\s*,\s*0\s*\)|#111111|#141414|#150301)(?=[;\s"\'])',
    re.IGNORECASE,
)
# Solid-background colored badges must keep their original ink inside their own colored box
_OPAQUE_BADGE_STEMS: set[str] = {"nikon_yellow", "leica", "xiaomi", "om_system"}

_LOGO_LIST_CACHE: list["LogoEntry"] | None = None
_LOGO_MAP_CACHE: dict[str, "LogoEntry"] | None = None
_DARK_SVG_CACHE: dict[str, bytes | None] = {}


def invalidate_logo_cache() -> None:
    global _LOGO_LIST_CACHE, _LOGO_MAP_CACHE
    _LOGO_LIST_CACHE = None
    _LOGO_MAP_CACHE = None
    _DARK_SVG_CACHE.clear()
    try:
        from framecraft.core.renderer import invalidate_asset_caches

        invalidate_asset_caches()
    except Exception:
        pass


def is_dark_hex_color(hex_color: str) -> bool:
    """Return True when a hex color has low perceptual luminance (dark frame)."""
    h = (hex_color or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) < 6:
        return False
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return False
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return luma < 96.0


def get_dark_adapted_svg_bytes(svg_path: Path, light_ink: str = "#F2EFE9") -> bytes | None:
    """Invert pure-black paths to gallery white on dark frames while preserving brand accent colors (e.g. Fujifilm red)."""
    key = f"{svg_path.resolve()}::{light_ink}".lower()
    if key in _DARK_SVG_CACHE:
        return _DARK_SVG_CACHE[key]
    if svg_path.stem.lower() in _OPAQUE_BADGE_STEMS:
        _DARK_SVG_CACHE[key] = None
        return None
    try:
        text = svg_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        _DARK_SVG_CACHE[key] = None
        return None

    adapted = _DARK_FILL_ATTR_RE.sub(rf"\1{light_ink}\2", text)
    adapted = _DARK_FILL_CSS_RE.sub(rf"\1{light_ink}", adapted)
    if adapted != text:
        data = adapted.encode("utf-8")
        _DARK_SVG_CACHE[key] = data
        return data
    _DARK_SVG_CACHE[key] = None
    return None


@dataclass(frozen=True)
class LogoEntry:
    key: str
    label: str
    path: Path
    source: str  # "external" | "user" | "bundled"
    is_multicolor: bool


def _is_svg_multicolor(path: Path) -> bool:
    """Detect whether an SVG uses colors other than pure black/white/transparent."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False
    low = text.lower()
    if "<lineargradient" in low or "<radialgradient" in low:
        return True
    for match in _HEX_FILL_RE.findall(text):
        h = match.lstrip("#").lower()
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) >= 6:
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            # Treat near-black as monochrome tintable, any hue saturation as multicolor
            if max(r, g, b) - min(r, g, b) > 20 or (r > 30 and r < 235 and g > 30 and b > 30):
                return True
    return False


def _is_png_multicolor(path: Path) -> bool:
    """Detect whether a PNG logo has noticeable non-neutral colors."""
    try:
        from PIL import Image
        import numpy as np

        with Image.open(path) as img:
            rgba = img.convert("RGBA")
            rgba.thumbnail((64, 64))
            arr = np.asarray(rgba, dtype=np.int16)
        mask = arr[..., 3] > 32
        if not mask.any():
            return False
        rgb = arr[..., :3][mask]
        sat = rgb.max(axis=-1) - rgb.min(axis=-1)
        return bool((sat > 25).mean() > 0.05)
    except Exception:
        return False


def is_logo_multicolor(path: Path) -> bool:
    if path.suffix.lower() == ".svg":
        return _is_svg_multicolor(path)
    return _is_png_multicolor(path)


def list_all_logos(force_refresh: bool = False) -> list[LogoEntry]:
    """Scan external > user > bundled logo directories once and cache in RAM (avoids disk/AV stalls)."""
    global _LOGO_LIST_CACHE, _LOGO_MAP_CACHE
    if not force_refresh and _LOGO_LIST_CACHE is not None:
        return _LOGO_LIST_CACHE

    seen: set[str] = set()
    entries: list[LogoEntry] = []
    sources = [
        (get_external_logos_dir(), "external"),
        (get_user_logos_dir(), "user"),
        (get_bundled_logos_dir(), "bundled"),
    ]
    for folder, source in sources:
        if not folder or not folder.is_dir():
            continue
        files = sorted(
            (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in LOGO_EXTENSIONS),
            key=lambda p: p.stem.lower(),
        )
        for p in files:
            key = p.stem.lower()
            if key in seen:
                continue
            seen.add(key)
            base_label = _FRIENDLY_NAMES.get(key, p.stem)
            if source == "external":
                label = f"★ {base_label}"
            elif source == "user":
                label = f"● {base_label}"
            else:
                label = base_label
            entries.append(
                LogoEntry(
                    key=key,
                    label=label,
                    path=p,
                    source=source,
                    is_multicolor=is_logo_multicolor(p),
                )
            )

    entries.sort(
        key=lambda e: (
            0 if e.source == "external" else (1 if e.source == "user" else 2),
            0 if e.key == "nikon_yellow" else (1 if e.key == "nikon" else 2),
            e.label.lower(),
        )
    )
    _LOGO_LIST_CACHE = entries
    _LOGO_MAP_CACHE = {e.key: e for e in entries}
    return entries


def get_logo_choices() -> list[tuple[str, str]]:
    """Return (label, key) items starting with 'auto'."""
    choices: list[tuple[str, str]] = [("自动匹配 EXIF", "auto")]
    for entry in list_all_logos():
        choices.append((entry.label, entry.key))
    return choices


def resolve_brand_logo(brand_key: str, logo_choice: str = "auto") -> LogoEntry | None:
    """Resolve logo entry from RAM cache (0 disk I/O after first load)."""
    if _LOGO_MAP_CACHE is None:
        list_all_logos()
    entries = _LOGO_MAP_CACHE or {}
    choice = (logo_choice or "auto").strip().lower()
    if choice and choice != "auto":
        return entries.get(choice)

    bk = (brand_key or "").strip().lower()
    if not bk:
        return None
    if bk == "nikon":
        return entries.get("nikon_yellow") or entries.get("nikon")
    if bk == "panasonic":
        return entries.get("lumix")
    if bk == "om_digital":
        return entries.get("om_system")
    return entries.get(bk)


def import_user_logo(src_path: Path) -> str | None:
    """Copy a user-selected SVG/PNG logo into the writable user logos dir and refresh RAM cache."""
    if not src_path.is_file() or src_path.suffix.lower() not in LOGO_EXTENSIONS:
        return None
    user_dir = get_user_logos_dir()
    user_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", src_path.stem).strip("_") or "custom_logo"
    dst = user_dir / f"{stem}{src_path.suffix.lower()}"
    if dst.resolve() != src_path.resolve():
        shutil.copy2(src_path, dst)
    invalidate_logo_cache()
    list_all_logos(force_refresh=True)
    return dst.stem.lower()
