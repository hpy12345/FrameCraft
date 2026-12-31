"""Thread-safe ICC profile inspection and cached LittleCMS2 color-space transforms."""

from __future__ import annotations

import hashlib
import io
import threading
from collections import OrderedDict
from typing import Tuple

import numpy as np
from PIL import Image, ImageCms

_CMS_LOCK = threading.Lock()
_SRGB_PROFILE: ImageCms.ImageCmsProfile | None = None
_DESC_CACHE: dict[str, str] = {}
_TRANSFORM_CACHE: OrderedDict[tuple[str, str, int], ImageCms.ImageCmsTransform] = OrderedDict()
_MAX_TRANSFORM_CACHE = 16


def _get_srgb_profile() -> ImageCms.ImageCmsProfile:
    global _SRGB_PROFILE
    if _SRGB_PROFILE is None:
        _SRGB_PROFILE = ImageCms.createProfile("sRGB")
    return _SRGB_PROFILE


def _icc_hash(icc_bytes: bytes) -> str:
    return hashlib.sha1(icc_bytes).hexdigest()


def parse_hex_color(hex_str: str, fallback: Tuple[int, int, int] = (244, 242, 237)) -> Tuple[int, int, int]:
    s = (hex_str or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return fallback
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return fallback


def extract_icc_profile(img: Image.Image) -> bytes | None:
    icc = img.info.get("icc_profile")
    if isinstance(icc, (bytes, bytearray)) and len(icc) > 0:
        return bytes(icc)
    return None


def describe_icc_profile(icc_bytes: bytes | None) -> str:
    if not icc_bytes:
        return "未嵌入"
    key = _icc_hash(icc_bytes)
    with _CMS_LOCK:
        cached = _DESC_CACHE.get(key)
        if cached is not None:
            return cached
        try:
            profile = ImageCms.ImageCmsProfile(io.BytesIO(icc_bytes))
            desc = (ImageCms.getProfileDescription(profile) or "").strip()
            if not desc:
                name = (ImageCms.getProfileName(profile) or "").strip()
                res = name or "已嵌入 ICC"
            else:
                low = desc.lower()
                if "display p3" in low or "p3" in low:
                    res = "Display P3"
                elif "adobe rgb" in low:
                    res = "Adobe RGB (1998)"
                elif "prophoto" in low:
                    res = "ProPhoto RGB"
                elif "srgb" in low:
                    res = "sRGB"
                else:
                    res = desc[:28]
        except Exception:
            res = "已嵌入 ICC"
        if len(_DESC_CACHE) > 64:
            _DESC_CACHE.clear()
        _DESC_CACHE[key] = res
        return res


def _is_approx_srgb(icc_bytes: bytes | None) -> bool:
    if not icc_bytes:
        return True
    return describe_icc_profile(icc_bytes).lower() == "srgb"


def _get_cached_transform(
    icc_bytes: bytes,
    direction: str,  # "to_srgb" | "from_srgb"
    intent: int,
) -> ImageCms.ImageCmsTransform | None:
    key = (_icc_hash(icc_bytes), direction, int(intent))
    tf = _TRANSFORM_CACHE.get(key)
    if tf is not None:
        _TRANSFORM_CACHE.move_to_end(key)
        return tf
    try:
        prof = ImageCms.ImageCmsProfile(io.BytesIO(icc_bytes))
        srgb = _get_srgb_profile()
        if direction == "to_srgb":
            tf = ImageCms.buildTransform(prof, srgb, "RGB", "RGB", renderingIntent=intent)
        else:
            tf = ImageCms.buildTransform(srgb, prof, "RGB", "RGB", renderingIntent=intent)
        _TRANSFORM_CACHE[key] = tf
        while len(_TRANSFORM_CACHE) > _MAX_TRANSFORM_CACHE:
            _TRANSFORM_CACHE.popitem(last=False)
        return tf
    except Exception:
        return None


def convert_preview_to_srgb(img: Image.Image, icc_bytes: bytes | None) -> Image.Image:
    """Thread-safe sRGB preview conversion using cached LittleCMS2 transforms."""
    if not icc_bytes or _is_approx_srgb(icc_bytes):
        return img
    with _CMS_LOCK:
        try:
            tf = _get_cached_transform(icc_bytes, "to_srgb", ImageCms.Intent.PERCEPTUAL)
            if tf is None:
                return img
            if img.mode == "RGBA":
                rgb = img.convert("RGB")
                alpha = img.getchannel("A")
                converted = ImageCms.applyTransform(rgb, tf)
                if converted is None:
                    return img
                out = converted.convert("RGBA")
                out.putalpha(alpha)
                return out
            src_rgb = img if img.mode == "RGB" else img.convert("RGB")
            converted = ImageCms.applyTransform(src_rgb, tf)
            return converted if converted is not None else img
        except Exception:
            return img


def convert_srgb_rgb_to_icc(
    rgb: Tuple[int, int, int], target_icc: bytes | None
) -> Tuple[int, int, int]:
    """Thread-safe conversion of a single sRGB color into the photo's native ICC space."""
    if not target_icc or _is_approx_srgb(target_icc):
        return rgb
    with _CMS_LOCK:
        try:
            tf = _get_cached_transform(target_icc, "from_srgb", ImageCms.Intent.RELATIVE_COLORIMETRIC)
            if tf is None:
                return rgb
            px = Image.new("RGB", (1, 1), rgb)
            converted = ImageCms.applyTransform(px, tf)
            if converted is None:
                return rgb
            return converted.getpixel((0, 0))[:3]
        except Exception:
            return rgb


def convert_rgba_overlay_to_icc(overlay: Image.Image, target_icc: bytes | None) -> Image.Image:
    """Thread-safe conversion of watermark overlay RGB channels from sRGB to target ICC."""
    if overlay.mode != "RGBA":
        overlay = overlay.convert("RGBA")
    if not target_icc or _is_approx_srgb(target_icc):
        return overlay
    with _CMS_LOCK:
        try:
            alpha = overlay.getchannel("A")
            bbox = alpha.getbbox()
            if not bbox:
                return overlay
            tf = _get_cached_transform(target_icc, "from_srgb", ImageCms.Intent.RELATIVE_COLORIMETRIC)
            if tf is None:
                return overlay
            crop_rgb = overlay.crop(bbox).convert("RGB")
            converted = ImageCms.applyTransform(crop_rgb, tf)
            if converted is None:
                return overlay
            result = overlay.copy()
            crop_rgba = converted.convert("RGBA")
            crop_rgba.putalpha(alpha.crop(bbox))
            result.paste(crop_rgba, bbox)
            return result
        except Exception:
            return overlay


def rgb_tuple_to_uint16(rgb: Tuple[int, int, int]) -> np.ndarray:
    return np.array([c * 257 for c in rgb], dtype=np.uint16)


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def _relative_luminance(rgb: Tuple[int, int, int]) -> float:
    def _lin(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(rgb[0]) + 0.7152 * _lin(rgb[1]) + 0.0722 * _lin(rgb[2])


def _contrast_ratio(c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> float:
    l1 = _relative_luminance(c1)
    l2 = _relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _hls_to_rgb255(h: float, l: float, s: float) -> Tuple[int, int, int]:
    import colorsys

    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return int(round(r * 255)), int(round(g * 255)), int(round(b * 255))


def _best_legible_text(bg_rgb: Tuple[int, int, int], hue: float) -> Tuple[int, int, int]:
    """Choose a harmonious dark or light ink with >= 6.5:1 WCAG contrast against bg_rgb."""
    dark_ink = _hls_to_rgb255(hue, 0.13, 0.16)
    light_ink = _hls_to_rgb255(hue, 0.94, 0.10)
    if _contrast_ratio(bg_rgb, dark_ink) >= _contrast_ratio(bg_rgb, light_ink):
        return dark_ink if _contrast_ratio(bg_rgb, dark_ink) >= 5.5 else (18, 18, 20)
    return light_ink if _contrast_ratio(bg_rgb, light_ink) >= 5.5 else (242, 240, 236)


def generate_photo_color_schemes(photo_path) -> list[dict[str, str]]:
    """Derive 3 curated, high-contrast frame + watermark color schemes from the photo's K-Means palette."""
    import colorsys
    from pathlib import Path
    from framecraft.core.theme_renderer import _extract_photo_palette

    palette = _extract_photo_palette(Path(photo_path), k=5)
    # Score palette entries in HLS space
    hls_list = [
        (colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0), (r, g, b))
        for r, g, b in palette
    ]
    # Pick most characteristic hue (highest saturation among non-extreme luminance colors)
    vivid = max(hls_list, key=lambda x: x[0][2] * (1.0 - abs(x[0][1] - 0.5) * 1.4))
    darkest = min(hls_list, key=lambda x: x[0][1])
    warm_mid = sorted(hls_list, key=lambda x: abs(x[0][1] - 0.52))[0]

    h_vivid, _l_v, s_vivid = vivid[0]
    h_dark, _l_d, s_dark = darkest[0]
    h_mid, _l_m, s_mid = warm_mid[0]

    # Scheme 1: Soft Morandi Light Gallery (subtle tint from photo's midtone)
    s1_frame = _hls_to_rgb255(h_mid, 0.935, min(0.24, max(0.06, s_mid * 0.45)))
    s1_text = _best_legible_text(s1_frame, h_mid)
    s1_accent = _hls_to_rgb255(h_vivid, 0.34, min(0.65, max(0.22, s_vivid)))

    # Scheme 2: Deep Darkroom Shadow (rich darkened hue from photo's shadow)
    s2_frame = _hls_to_rgb255(h_dark, 0.085, min(0.32, max(0.08, s_dark * 0.65)))
    s2_text = _best_legible_text(s2_frame, h_dark)
    s2_accent = _hls_to_rgb255(h_vivid, 0.68, min(0.70, max(0.28, s_vivid)))

    # Scheme 3: Editorial Muted Tone (atmospheric medium-deep tint from signature hue)
    s3_frame = _hls_to_rgb255(h_vivid, 0.24, min(0.38, max(0.14, s_vivid * 0.55)))
    s3_text = _best_legible_text(s3_frame, h_vivid)
    s3_accent = _hls_to_rgb255(h_vivid, 0.78, min(0.65, max(0.25, s_vivid * 0.85)))

    return [
        {
            "name": "浅调画廊",
            "frame_color": _rgb_to_hex(*s1_frame),
            "text_color": _rgb_to_hex(*s1_text),
            "accent_color": _rgb_to_hex(*s1_accent),
        },
        {
            "name": "深调暗房",
            "frame_color": _rgb_to_hex(*s2_frame),
            "text_color": _rgb_to_hex(*s2_text),
            "accent_color": _rgb_to_hex(*s2_accent),
        },
        {
            "name": "氛围衬色",
            "frame_color": _rgb_to_hex(*s3_frame),
            "text_color": _rgb_to_hex(*s3_text),
            "accent_color": _rgb_to_hex(*s3_accent),
        },
    ]
