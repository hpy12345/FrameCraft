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
