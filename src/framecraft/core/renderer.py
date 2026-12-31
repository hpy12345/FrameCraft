"""Hybrid high-fidelity renderer: ultra-fast Qt scene-graph preview stamps + pure-Pillow/numpy full-res compositing."""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import tifffile
from PIL import Image, ImageFilter
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from framecraft.core.blueprint_renderer import compute_blueprint_element_rects
from framecraft.core.canvas_elements import CanvasElement
from framecraft.core.color_mgmt import (
    convert_preview_to_srgb,
    convert_rgba_overlay_to_icc,
    convert_srgb_rgb_to_icc,
    describe_icc_profile,
    extract_icc_profile,
    parse_hex_color,
    rgb_tuple_to_uint16,
)
from framecraft.core.exif_reader import (
    _read_via_exifread_fast,
    build_exif_info_from_raw,
    extract_exif_from_pil,
    format_exif_text,
    normalize_brand,
)
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import FrameLayout, compute_frame_margins, match_standard_ratio
from framecraft.core.logo_manager import (
    get_dark_adapted_svg_bytes,
    is_dark_hex_color,
    resolve_brand_logo,
)
from framecraft.core.theme_renderer import (
    compute_theme_interactive_elements,
    render_theme_pil_stamps,
    render_theme_qimage_stamps,
)
from framecraft.models.config import AppConfig, FrameConfig, normalize_watermark_order
from framecraft.models.photo_item import PhotoItem


@dataclass
class WatermarkStamp:
    """Small transparent RGBA watermark bitmap rendered on Qt's main thread for full-res export."""

    image: Image.Image  # RGBA PIL image (pure Python/numpy, safe to pass across threads)
    x: int
    y: int


@dataclass
class PreviewPixmapStamp:
    """Direct GPU/Qt QPixmap stamp for <1ms 120-FPS scene-graph slider updates."""

    pixmap: QPixmap
    x: float
    y: float
    scale: float = 1.0


@dataclass
class RenderedFullImage:
    pil_image: Image.Image | None  # Set for 8-bit images
    array_u16: np.ndarray | None   # Set for 16-bit TIFF (H, W, C) uint16
    bit_depth: int
    icc_bytes: bytes | None
    layout: FrameLayout
    is_rgba: bool = False


@dataclass
class _LayerItem:
    kind: str  # "logo_svg" | "logo_png" | "text" | "sig_image"
    width: float
    height: float
    payload: dict[str, Any]
    layer_key: str = ""  # "brand" | "exif" | "signature"
    anchor: str = ""


def find_brand_logo(brand_key: str, logo_choice: str = "auto") -> Path | None:
    entry = resolve_brand_logo(brand_key, logo_choice)
    return entry.path if entry is not None else None


def _qimage_to_pil_rgba(qimg: QImage) -> Image.Image:
    """Convert QImage safely to Pillow RGBA respecting bytesPerLine() stride."""
    conv = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
    w = conv.width()
    h = conv.height()
    bpl = conv.bytesPerLine()
    raw = bytes(conv.constBits())
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, bpl))
    rgba = arr[:, : w * 4].reshape((h, w, 4)).copy()
    return Image.fromarray(rgba, mode="RGBA")


def _make_hq_font(
    family: str,
    pixel_size: float,
    bold: bool = False,
    letter_spacing_pct: float = 100.0,
) -> QFont:
    font = QFont(family)
    font.setPixelSize(max(1, int(round(pixel_size))))
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    elif "montserrat" in (family or "").lower():
        font.setWeight(QFont.Weight.Medium)
    if abs(letter_spacing_pct - 100.0) > 0.1:
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, letter_spacing_pct)
    font.setStyleStrategy(
        QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias
    )
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


_SVG_RENDERER_CACHE: dict[str, QSvgRenderer] = {}
_PNG_QIMAGE_CACHE: OrderedDict[tuple[str, int], QImage] = OrderedDict()
_MAX_PNG_QIMAGE_CACHE = 32

_EXIF_TRANSPOSE_MAP: dict[int, Image.Transpose] = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def invalidate_asset_caches() -> None:
    """Clear cached SVG renderers and PNG QImages (e.g. after importing/replacing a logo)."""
    _SVG_RENDERER_CACHE.clear()
    _PNG_QIMAGE_CACHE.clear()


def _apply_exif_orientation(img: Image.Image, orient: int) -> Image.Image:
    """Apply EXIF orientation explicitly so Pillow mode conversions never lose rotation."""
    op = _EXIF_TRANSPOSE_MAP.get(orient)
    return img.transpose(op) if op is not None else img


def _get_cached_png_qimage(path: Path) -> QImage | None:
    """LRU-cached QImage loader keyed by (resolved_path, mtime_ns) for 0-disk-I/O 120-FPS slider updates."""
    try:
        resolved = str(path.resolve()).lower()
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return None
    key = (resolved, mtime_ns)
    cached = _PNG_QIMAGE_CACHE.get(key)
    if cached is not None:
        _PNG_QIMAGE_CACHE.move_to_end(key)
        return cached
    src = QImage(str(path))
    if src.isNull():
        return None
    _PNG_QIMAGE_CACHE[key] = src
    while len(_PNG_QIMAGE_CACHE) > _MAX_PNG_QIMAGE_CACHE:
        _PNG_QIMAGE_CACHE.popitem(last=False)
    return src


def is_frame_dark(frame_cfg: FrameConfig) -> bool:
    """Return True when the frame background is perceptually dark (solid dark or darkened blur)."""
    if frame_cfg.style == "blur":
        return frame_cfg.blur_dim_pct <= -5.0
    return is_dark_hex_color(frame_cfg.color)


def _get_cached_svg_renderer(svg_path: Path, dark_bg: bool = False) -> QSvgRenderer | None:
    key = f"{svg_path.resolve()}::{'dark' if dark_bg else 'light'}".lower()
    cached = _SVG_RENDERER_CACHE.get(key)
    if cached is not None and cached.isValid():
        return cached
    if dark_bg:
        adapted = get_dark_adapted_svg_bytes(svg_path)
        if adapted is not None:
            renderer = QSvgRenderer(QByteArray(adapted))
            if renderer.isValid():
                _SVG_RENDERER_CACHE[key] = renderer
                return renderer
    renderer = QSvgRenderer(str(svg_path))
    if not renderer.isValid():
        return None
    _SVG_RENDERER_CACHE[key] = renderer
    return renderer


def _measure_text_metrics(font: QFont, text: str) -> tuple[float, float, QRectF]:
    """Return conservative (width, height, tight_rect) guaranteeing zero glyph clipping."""
    fm = QFontMetricsF(font)
    tight = fm.tightBoundingRect(text)
    br = fm.boundingRect(text)
    adv = fm.horizontalAdvance(text)
    right_extent = max(tight.right(), br.right(), adv) - min(tight.left(), br.left(), 0.0)
    w = max(tight.width(), br.width(), adv, right_extent) + max(2.0, font.pixelSize() * 0.14)
    h = max(tight.height(), br.height(), font.pixelSize() * 0.95)
    return float(w), float(h), tight


def _render_svg_qimage(
    svg_path: Path,
    target_w: int,
    target_h: int,
    color: QColor | None,
    opacity: float,
    dark_bg: bool = False,
) -> QImage | None:
    renderer = _get_cached_svg_renderer(svg_path, dark_bg=dark_bg)
    if renderer is None:
        return None
    w = max(1, target_w)
    h = max(1, target_h)
    img = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHints(
        QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
    )
    if color is None:
        p.setOpacity(max(0.0, min(1.0, opacity)))
        renderer.render(p, QRectF(0, 0, w, h))
    else:
        renderer.render(p, QRectF(0, 0, w, h))
        c = QColor(color)
        c.setAlphaF(max(0.0, min(1.0, opacity)))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        p.fillRect(img.rect(), c)
    p.end()
    return img


def _render_png_qimage(
    png_path: Path,
    target_w: int,
    target_h: int,
    tint_color: QColor | None,
    opacity: float,
) -> QImage | None:
    src = _get_cached_png_qimage(png_path)
    if src is None or src.isNull():
        return None
    w = max(1, target_w)
    h = max(1, target_h)
    scaled = src.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    out = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    ox = (w - scaled.width()) / 2.0
    oy = (h - scaled.height()) / 2.0
    p.setOpacity(max(0.0, min(1.0, opacity)))
    p.drawImage(QRectF(ox, oy, scaled.width(), scaled.height()), scaled)
    if tint_color is not None:
        c = QColor(tint_color)
        c.setAlphaF(max(0.0, min(1.0, opacity)))
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        p.fillRect(out.rect(), c)
    p.end()
    return out


def _is_16bit_tiff(path: Path) -> bool:
    if path.suffix.lower() not in (".tif", ".tiff"):
        return False
    try:
        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            return page.dtype == np.uint16
    except Exception:
        return False


def _read_tifffile_icc(path: Path) -> bytes | None:
    try:
        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            tag = page.tags.get(34675)
            if tag is not None and tag.value:
                val = tag.value
                return bytes(val) if isinstance(val, (bytes, bytearray)) else bytes(bytearray(val))
    except Exception:
        pass
    return None


def load_source_image_8bit(path: Path, draft_max_edge: int | None = None) -> tuple[Image.Image, bytes | None, int]:
    """Thread-safe pure Pillow/tifffile loader. Never invokes Qt."""
    if _is_16bit_tiff(path):
        arr = tifffile.imread(path)
        icc_bytes = _read_tifffile_icc(path)
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        # If only loading a preview proxy, stride-subsample large 16-bit arrays before float conversion!
        if draft_max_edge and max(arr.shape[0], arr.shape[1]) > draft_max_edge * 2:
            step = max(1, max(arr.shape[0], arr.shape[1]) // (draft_max_edge * 2))
            arr = arr[::step, ::step]
        arr8 = np.clip(np.round(arr.astype(np.float32) / 257.0), 0, 255).astype(np.uint8)
        mode = "RGBA" if arr8.shape[2] == 4 else "RGB"
        work = Image.fromarray(arr8[..., : (4 if mode == "RGBA" else 3)], mode=mode)
        return work, icc_bytes, 16

    with Image.open(path) as img:
        exif = img.getexif()
        orient = exif.get(274, 1) if exif else 1
        icc_bytes = extract_icc_profile(img)
        if draft_max_edge and img.format == "JPEG":
            try:
                # Pass exact target box so libjpeg chooses 1/2, 1/4, or 1/8 DCT fast decode!
                img.draft("RGB", (draft_max_edge, draft_max_edge))
            except Exception:
                pass
        bit_depth = 16 if img.mode in ("I;16", "I;16L", "I;16B", "I") else 8
        if bit_depth == 16:
            arr = np.array(img, dtype=np.float32)
            arr8 = np.clip(arr / 257.0, 0, 255).astype(np.uint8)
            work = Image.fromarray(arr8)
            if work.mode != "RGB":
                work = work.convert("RGB")
        else:
            if img.mode == "RGBA":
                work = img.copy()
            elif img.mode == "LA":
                work = img.convert("RGBA")
            elif img.mode == "P":
                work = img.convert("RGBA" if "transparency" in img.info else "RGB")
            elif img.mode == "RGB":
                work = img.copy()
            else:
                work = img.convert("RGB")

        if orient != 1:
            work = _apply_exif_orientation(work, orient)
        else:
            work.load()
        return work, icc_bytes, bit_depth


def load_preview_base(path: Path, max_edge: int = 1200) -> tuple[Image.Image, bytes | None]:
    """Ultra-fast thread-safe preview decoder: draft + downscale BEFORE exif_transpose & ICC conversion."""
    if _is_16bit_tiff(path):
        arr = tifffile.imread(path)
        icc_bytes = _read_tifffile_icc(path)
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        step = max(1, max(arr.shape[0], arr.shape[1]) // max_edge)
        sub = arr[::step, ::step, :3]
        arr8 = np.clip(np.round(sub.astype(np.float32) / 257.0), 0, 255).astype(np.uint8)
        work = Image.fromarray(arr8, mode="RGB")
        if max(work.width, work.height) > max_edge:
            work.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
        work = convert_preview_to_srgb(work, icc_bytes)
        return (work if work.mode == "RGB" else work.convert("RGB")), icc_bytes

    with Image.open(path) as img:
        exif = img.getexif()
        orient = exif.get(274, 1) if exif else 1
        icc_bytes = extract_icc_profile(img)
        if img.format == "JPEG":
            try:
                img.draft("RGB", (max_edge, max_edge))
            except Exception:
                pass
        if img.mode in ("I;16", "I;16L", "I;16B", "I"):
            arr = np.array(img, dtype=np.float32)
            arr8 = np.clip(arr / 257.0, 0, 255).astype(np.uint8)
            work = Image.fromarray(arr8).convert("RGB")
            work.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
        else:
            # Downscale in-place BEFORE copy/transpose/ICC for ~5-10x faster photo switching!
            if max(img.width, img.height) > max_edge:
                img.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
            work = img.convert("RGB") if img.mode != "RGB" else img.copy()

        if orient != 1:
            work = _apply_exif_orientation(work, orient)

    preview_srgb = convert_preview_to_srgb(work, icc_bytes)
    if preview_srgb.mode != "RGB":
        preview_srgb = preview_srgb.convert("RGB")
    return preview_srgb, icc_bytes


def load_preview_rgb_payload(path: Path, max_edge: int = 1200) -> tuple[int, int, bytes]:
    """Worker-thread helper returning raw RGB888 bytes ready for instant QPixmap wrapping on main thread."""
    img, _ = load_preview_base(path, max_edge=max_edge)
    return img.width, img.height, img.tobytes("raw", "RGB")


def _paste_stamps_on_8bit(
    canvas: Image.Image,
    stamps: list[WatermarkStamp],
    use_icc: bytes | None,
    is_rgba: bool,
) -> None:
    cw, ch = canvas.size
    for st in stamps:
        ov = st.image
        if use_icc:
            ov = convert_rgba_overlay_to_icc(ov, use_icc)
        sw, sh = ov.size
        x0 = max(0, st.x)
        y0 = max(0, st.y)
        x1 = min(cw, st.x + sw)
        y1 = min(ch, st.y + sh)
        if x1 <= x0 or y1 <= y0:
            continue
        sx0 = x0 - st.x
        sy0 = y0 - st.y
        ov_crop = ov.crop((sx0, sy0, sx0 + (x1 - x0), sy0 + (y1 - y0)))
        if ov_crop.getchannel("A").getbbox() is None:
            continue
        region = canvas.crop((x0, y0, x1, y1))
        if is_rgba:
            comp = Image.alpha_composite(region, ov_crop)
            canvas.paste(comp, (x0, y0))
        else:
            comp = Image.alpha_composite(region.convert("RGBA"), ov_crop)
            canvas.paste(comp.convert("RGB"), (x0, y0))


def build_blur_background_pil(
    src_img: Image.Image,
    canvas_w: int,
    canvas_h: int,
    blur_radius: float = 32.0,
    dim_pct: float = -18.0,
) -> Image.Image:
    """Fast, silky ambient frosted-glass background (aspect-fill + Gaussian blur + dim/brighten)."""
    rgb = src_img.convert("RGB") if src_img.mode != "RGB" else src_img
    sw, sh = rgb.size
    target_aspect = canvas_w / max(1, canvas_h)
    src_aspect = sw / max(1, sh)
    if src_aspect > target_aspect:
        crop_w = max(1, int(round(sh * target_aspect)))
        x0 = (sw - crop_w) // 2
        cropped = rgb.crop((x0, 0, x0 + crop_w, sh))
    else:
        crop_h = max(1, int(round(sw / target_aspect)))
        y0 = (sh - crop_h) // 2
        cropped = rgb.crop((0, y0, sw, y0 + crop_h))

    proxy_max = 360
    scale = min(1.0, proxy_max / float(max(canvas_w, canvas_h)))
    pw = max(16, int(round(canvas_w * scale)))
    ph = max(16, int(round(canvas_h * scale)))
    proxy = cropped.resize((pw, ph), Image.Resampling.BILINEAR)
    eff_r = max(1.5, float(blur_radius) * 0.45)
    proxy = proxy.filter(ImageFilter.GaussianBlur(radius=eff_r))

    if abs(dim_pct) > 0.5:
        factor = min(0.85, abs(dim_pct) / 100.0)
        tint_rgb = (0, 0, 0) if dim_pct < 0 else (248, 246, 242)
        tint_layer = Image.new("RGB", (pw, ph), tint_rgb)
        proxy = Image.blend(proxy, tint_layer, factor)

    return proxy.resize((canvas_w, canvas_h), Image.Resampling.BICUBIC)


def build_blur_background_qpixmap(
    base_pm: QPixmap,
    canvas_w: int,
    canvas_h: int,
    blur_radius: float = 32.0,
    dim_pct: float = -18.0,
) -> QPixmap:
    """Fast (~3 ms) preview-resolution blurred background QPixmap matching export look."""
    if base_pm.isNull() or canvas_w <= 0 or canvas_h <= 0:
        return QPixmap()
    small = base_pm.scaled(
        280,
        280,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation,
    ).toImage().convertToFormat(QImage.Format.Format_RGB888)
    w, h = small.width(), small.height()
    bpl = small.bytesPerLine()
    raw = bytes(small.constBits())
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, bpl))[:, : w * 3].reshape((h, w, 3)).copy()
    pil_src = Image.fromarray(arr, mode="RGB")
    # Build preview proxy at max 480px (PreviewCanvas draws smoothly scaled to canvas_rect)
    p_scale = min(1.0, 480.0 / float(max(canvas_w, canvas_h)))
    tw = max(16, int(round(canvas_w * p_scale)))
    th = max(16, int(round(canvas_h * p_scale)))
    blurred = build_blur_background_pil(pil_src, tw, th, blur_radius=blur_radius, dim_pct=dim_pct)
    b_raw = blurred.tobytes("raw", "RGB")
    qimg = QImage(b_raw, blurred.width, blurred.height, blurred.width * 3, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(qimg)


def _apply_inner_style_8bit(
    canvas: Image.Image,
    layout: FrameLayout,
    frame_cfg: FrameConfig,
) -> None:
    """Apply subtle hairline or gallery drop-shadow STRICTLY outside original photo pixels."""
    style = getattr(frame_cfg, "inner_style", "none")
    if style == "none" or (layout.left == 0 and layout.right == 0 and layout.top == 0 and layout.bottom == 0):
        return

    cw, ch = canvas.size
    pw, ph = layout.photo_w, layout.photo_h
    short_side = max(1, min(pw, ph))

    if style == "hairline":
        bw = max(1, int(round(short_side * 0.0012)))
        dark = is_frame_dark(frame_cfg)
        line_rgb = np.array([255.0, 255.0, 255.0] if dark else [0.0, 0.0, 0.0], dtype=np.float32)
        alpha = 0.22 if dark else 0.18
        x0 = max(0, layout.left - bw)
        y0 = max(0, layout.top - bw)
        x1 = min(cw, layout.left + pw + bw)
        y1 = min(ch, layout.top + ph + bw)
        strips = [
            (x0, y0, x1, layout.top),                 # top border
            (x0, layout.top + ph, x1, y1),            # bottom border
            (x0, layout.top, layout.left, layout.top + ph),   # left border
            (layout.left + pw, layout.top, x1, layout.top + ph),  # right border
        ]
        for sx0, sy0, sx1, sy1 in strips:
            if sx1 <= sx0 or sy1 <= sy0:
                continue
            roi = np.asarray(canvas.crop((sx0, sy0, sx1, sy1)), dtype=np.float32)
            roi[..., :3] = roi[..., :3] * (1.0 - alpha) + line_rgb * alpha
            canvas.paste(Image.fromarray(np.clip(np.round(roi), 0, 255).astype(np.uint8), mode=canvas.mode), (sx0, sy0))
        return

    if style == "shadow":
        proxy_scale = min(1.0, 420.0 / float(max(cw, ch)))
        mw = max(16, int(round(cw * proxy_scale)))
        mh = max(16, int(round(ch * proxy_scale)))
        mask = Image.new("L", (mw, mh), 0)
        rad = max(2.0, min(mw, mh) * 0.018)
        dy = max(1, int(round(rad * 0.42)))
        rx0 = int(round(layout.left * proxy_scale))
        ry0 = int(round(layout.top * proxy_scale)) + dy
        rx1 = int(round((layout.left + pw) * proxy_scale))
        ry1 = int(round((layout.top + ph) * proxy_scale)) + dy
        mask.paste(255, (max(0, rx0), max(0, ry0), min(mw, rx1), min(mh, ry1)))
        mask = mask.filter(ImageFilter.GaussianBlur(radius=rad))
        full_mask = mask.resize((cw, ch), Image.Resampling.BILINEAR)
        strength = 0.46 if frame_cfg.style == "blur" else 0.28
        lut = [int(round(v * strength)) for v in range(256)]
        alpha_mask = full_mask.point(lut)
        fill_col = (0, 0, 0, 255) if canvas.mode == "RGBA" else (0, 0, 0)
        canvas.paste(fill_col, (0, 0, cw, ch), alpha_mask)


def _apply_inner_style_16bit(
    canvas: np.ndarray,
    layout: FrameLayout,
    frame_cfg: FrameConfig,
) -> None:
    """Apply subtle hairline or gallery drop-shadow on 16-bit canvas strictly BEFORE pasting photo."""
    style = getattr(frame_cfg, "inner_style", "none")
    if style == "none" or (layout.left == 0 and layout.right == 0 and layout.top == 0 and layout.bottom == 0):
        return

    ch, cw = canvas.shape[:2]
    pw, ph = layout.photo_w, layout.photo_h
    short_side = max(1, min(pw, ph))

    if style == "hairline":
        bw = max(1, int(round(short_side * 0.0012)))
        dark = is_frame_dark(frame_cfg)
        line_val = 65535.0 if dark else 0.0
        alpha = 0.22 if dark else 0.18
        x0 = max(0, layout.left - bw)
        y0 = max(0, layout.top - bw)
        x1 = min(cw, layout.left + pw + bw)
        y1 = min(ch, layout.top + ph + bw)
        strips = [
            (x0, y0, x1, layout.top),
            (x0, layout.top + ph, x1, y1),
            (x0, layout.top, layout.left, layout.top + ph),
            (layout.left + pw, layout.top, x1, layout.top + ph),
        ]
        for sx0, sy0, sx1, sy1 in strips:
            if sx1 <= sx0 or sy1 <= sy0:
                continue
            roi = canvas[sy0:sy1, sx0:sx1, :3].astype(np.float32)
            roi = roi * (1.0 - alpha) + line_val * alpha
            canvas[sy0:sy1, sx0:sx1, :3] = np.clip(np.round(roi), 0, 65535).astype(np.uint16)
        return

    if style == "shadow":
        proxy_scale = min(1.0, 420.0 / float(max(cw, ch)))
        mw = max(16, int(round(cw * proxy_scale)))
        mh = max(16, int(round(ch * proxy_scale)))
        mask = Image.new("L", (mw, mh), 0)
        rad = max(2.0, min(mw, mh) * 0.018)
        dy = max(1, int(round(rad * 0.42)))
        rx0 = int(round(layout.left * proxy_scale))
        ry0 = int(round(layout.top * proxy_scale)) + dy
        rx1 = int(round((layout.left + pw) * proxy_scale))
        ry1 = int(round((layout.top + ph) * proxy_scale)) + dy
        mask.paste(255, (max(0, rx0), max(0, ry0), min(mw, rx1), min(mh, ry1)))
        mask = mask.filter(ImageFilter.GaussianBlur(radius=rad))
        full_mask = mask.resize((cw, ch), Image.Resampling.BILINEAR)
        strength = 0.46 if frame_cfg.style == "blur" else 0.28
        m_full = np.asarray(full_mask, dtype=np.uint8)
        # Blend only the 4 outer border strips (skipping the interior photo rect to cut peak RAM by >80%)
        border_strips = (
            (0, 0, cw, layout.top),
            (0, layout.top + ph, cw, ch),
            (0, layout.top, layout.left, layout.top + ph),
            (layout.left + pw, layout.top, cw, layout.top + ph),
        )
        scale_f = strength / 255.0
        for sx0, sy0, sx1, sy1 in border_strips:
            if sx1 <= sx0 or sy1 <= sy0:
                continue
            m_strip = m_full[sy0:sy1, sx0:sx1].astype(np.float32) * scale_f
            roi = canvas[sy0:sy1, sx0:sx1, :3].astype(np.float32)
            roi *= 1.0 - m_strip[..., None]
            canvas[sy0:sy1, sx0:sx1, :3] = np.clip(np.round(roi), 0, 65535).astype(np.uint16)


def compose_preview_with_stamps(
    base_img: Image.Image,
    layout: FrameLayout,
    frame_color: str,
    stamps: list[WatermarkStamp],
    frame_cfg: FrameConfig | None = None,
) -> Image.Image:
    if frame_cfg is not None and frame_cfg.style == "blur" and frame_cfg.enabled:
        canvas = build_blur_background_pil(
            base_img,
            layout.canvas_w,
            layout.canvas_h,
            blur_radius=frame_cfg.blur_radius,
            dim_pct=frame_cfg.blur_dim_pct,
        )
    else:
        frame_rgb = parse_hex_color(frame_color, (244, 242, 237))
        canvas = Image.new("RGB", (layout.canvas_w, layout.canvas_h), frame_rgb)
    if frame_cfg is not None:
        _apply_inner_style_8bit(canvas, layout, frame_cfg)
    canvas.paste(base_img, (layout.left, layout.top))
    _paste_stamps_on_8bit(canvas, stamps, use_icc=None, is_rgba=False)
    return canvas


def compose_full_resolution_with_stamps(
    photo: PhotoItem,
    config: AppConfig,
    layout: FrameLayout,
    stamps: list[WatermarkStamp],
) -> RenderedFullImage:
    """100% pure Pillow/numpy full-resolution zero-loss compositing. Safe on ANY Python worker thread."""
    if _is_16bit_tiff(photo.path):
        return _compose_full_16bit_tiff_with_stamps(photo, config, layout, stamps)

    src_img, icc_bytes, bit_depth = load_source_image_8bit(photo.path)
    actual_layout = compute_frame_margins(
        src_img.width, src_img.height, config.frame, theme_style=config.theme.style
    )
    use_icc = icc_bytes if config.export.preserve_icc else None

    is_rgba = src_img.mode == "RGBA"
    if config.frame.enabled and config.frame.style == "blur":
        bg = build_blur_background_pil(
            src_img,
            actual_layout.canvas_w,
            actual_layout.canvas_h,
            blur_radius=config.frame.blur_radius,
            dim_pct=config.frame.blur_dim_pct,
        )
        canvas = bg.convert("RGBA") if is_rgba else bg
    else:
        frame_srgb = parse_hex_color(config.frame.color, (244, 242, 237))
        frame_native = convert_srgb_rgb_to_icc(frame_srgb, use_icc)
        if is_rgba:
            canvas = Image.new("RGBA", (actual_layout.canvas_w, actual_layout.canvas_h), (*frame_native, 255))
        else:
            canvas = Image.new("RGB", (actual_layout.canvas_w, actual_layout.canvas_h), frame_native)

    # Apply inner hairline / gallery shadow BEFORE pasting untouched full-res photo pixels!
    _apply_inner_style_8bit(canvas, actual_layout, config.frame)
    canvas.paste(src_img, (actual_layout.left, actual_layout.top))

    _paste_stamps_on_8bit(canvas, stamps, use_icc=use_icc, is_rgba=is_rgba)

    return RenderedFullImage(
        pil_image=canvas,
        array_u16=None,
        bit_depth=bit_depth,
        icc_bytes=icc_bytes,
        layout=actual_layout,
        is_rgba=is_rgba,
    )


def _compose_full_16bit_tiff_with_stamps(
    photo: PhotoItem,
    config: AppConfig,
    layout: FrameLayout,
    stamps: list[WatermarkStamp],
) -> RenderedFullImage:
    arr = tifffile.imread(photo.path)
    icc_bytes = _read_tifffile_icc(photo.path)
    use_icc = icc_bytes if config.export.preserve_icc else None

    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr], axis=-1)
    h, w = arr.shape[:2]
    channels = arr.shape[2]
    is_rgba = channels == 4

    actual_layout = compute_frame_margins(w, h, config.frame, theme_style=config.theme.style)
    if config.frame.enabled and config.frame.style == "blur":
        step = max(1, max(h, w) // 480)
        sub8 = np.clip(np.round(arr[::step, ::step, :3].astype(np.float32) / 257.0), 0, 255).astype(np.uint8)
        bg8 = build_blur_background_pil(
            Image.fromarray(sub8, mode="RGB"),
            actual_layout.canvas_w,
            actual_layout.canvas_h,
            blur_radius=config.frame.blur_radius,
            dim_pct=config.frame.blur_dim_pct,
        )
        bg16 = (np.asarray(bg8, dtype=np.uint16) * 257)
        if is_rgba:
            canvas = np.empty((actual_layout.canvas_h, actual_layout.canvas_w, 4), dtype=np.uint16)
            canvas[..., :3] = bg16
            canvas[..., 3] = 65535
        else:
            canvas = bg16
    else:
        frame_srgb = parse_hex_color(config.frame.color, (244, 242, 237))
        frame_native = convert_srgb_rgb_to_icc(frame_srgb, use_icc)
        bg_u16 = rgb_tuple_to_uint16(frame_native)
        if is_rgba:
            canvas = np.empty((actual_layout.canvas_h, actual_layout.canvas_w, 4), dtype=np.uint16)
            canvas[..., :3] = bg_u16
            canvas[..., 3] = 65535
        else:
            canvas = np.empty((actual_layout.canvas_h, actual_layout.canvas_w, 3), dtype=np.uint16)
            canvas[...] = bg_u16

    # Apply inner hairline / gallery shadow BEFORE copying untouched 16-bit original pixels!
    _apply_inner_style_16bit(canvas, actual_layout, config.frame)

    if is_rgba:
        canvas[
            actual_layout.top : actual_layout.top + h,
            actual_layout.left : actual_layout.left + w,
            :,
        ] = arr
    else:
        canvas[
            actual_layout.top : actual_layout.top + h,
            actual_layout.left : actual_layout.left + w,
            :,
        ] = arr[..., :3]

    cw, ch = actual_layout.canvas_w, actual_layout.canvas_h
    for st in stamps:
        ov = st.image
        if use_icc:
            ov = convert_rgba_overlay_to_icc(ov, use_icc)
        sw, sh = ov.size
        x0 = max(0, st.x)
        y0 = max(0, st.y)
        x1 = min(cw, st.x + sw)
        y1 = min(ch, st.y + sh)
        if x1 <= x0 or y1 <= y0:
            continue
        sx0 = x0 - st.x
        sy0 = y0 - st.y
        ov_arr = np.asarray(ov.crop((sx0, sy0, sx0 + (x1 - x0), sy0 + (y1 - y0))), dtype=np.float32)
        alpha = ov_arr[..., 3:4] / 255.0
        if alpha.max() <= 0:
            continue
        ov_rgb_u16 = ov_arr[..., :3] * 257.0
        roi = canvas[y0:y1, x0:x1, :3].astype(np.float32)
        blended = ov_rgb_u16 * alpha + roi * (1.0 - alpha)
        canvas[y0:y1, x0:x1, :3] = np.clip(np.round(blended), 0, 65535).astype(np.uint16)
        if is_rgba:
            dst_a = canvas[y0:y1, x0:x1, 3:4].astype(np.float32) / 65535.0
            out_a = alpha + dst_a * (1.0 - alpha)
            canvas[y0:y1, x0:x1, 3:4] = np.clip(np.round(out_a * 65535.0), 0, 65535).astype(np.uint16)

    return RenderedFullImage(
        pil_image=None,
        array_u16=canvas,
        bit_depth=16,
        icc_bytes=icc_bytes,
        layout=actual_layout,
        is_rgba=is_rgba,
    )


class PhotoRenderer:
    """Renders compact Qt vector/text watermark stamps on the MAIN THREAD."""

    def __init__(self, font_manager: FontManager) -> None:
        self.font_manager = font_manager
        self._preview_cache: OrderedDict[str, tuple[Image.Image, bytes | None]] = OrderedDict()
        self._max_cache_items = 8

    def clear_cache(self) -> None:
        self._preview_cache.clear()

    def _get_preview_base(self, photo: PhotoItem, max_edge: int) -> tuple[Image.Image, bytes | None]:
        key = f"{photo.path.resolve()}|{max_edge}"
        cached = self._preview_cache.get(key)
        if cached is not None:
            self._preview_cache.move_to_end(key)
            return cached
        preview_srgb, icc_bytes = load_preview_base(photo.path, max_edge)
        self._preview_cache[key] = (preview_srgb, icc_bytes)
        while len(self._preview_cache) > self._max_cache_items:
            self._preview_cache.popitem(last=False)
        return preview_srgb, icc_bytes

    def _compute_positioned_items(
        self,
        photo: PhotoItem,
        layout: FrameLayout,
        config: AppConfig,
    ) -> list[tuple[_LayerItem, float, float]]:
        cw = float(max(1, layout.canvas_w))
        ch = float(max(1, layout.canvas_h))
        short_side = float(min(layout.photo_w, layout.photo_h))
        if short_side <= 0:
            short_side = min(cw, ch)

        groups: dict[str, list[_LayerItem]] = {}

        for layer_key in normalize_watermark_order(getattr(config, "watermark_order", None)):
            if layer_key == "brand" and config.brand.enabled:
                brand_override = (photo.manual_brand_override or config.brand.manual_brand or "").strip()
                if brand_override:
                    b_key, b_disp = normalize_brand(brand_override, brand_override)
                    if not b_disp:
                        b_disp = brand_override
                else:
                    b_key, b_disp = photo.exif.brand_key, photo.exif.brand_display

                item = self._measure_brand_item(b_key, b_disp, config, short_side)
                if item is not None:
                    item.layer_key = "brand"
                    item.anchor = config.brand.anchor
                    groups.setdefault(config.brand.anchor, []).append(item)

            elif layer_key == "exif" and config.exif.enabled:
                text = format_exif_text(photo.exif, config.exif, photo.manual_exif_override)
                if text:
                    family = config.exif.font_family or self.font_manager.get_default_exif_font()
                    px_size = max(8.0, short_side * (config.exif.scale_pct / 100.0))
                    ls_pct = float(getattr(config.exif, "letter_spacing_pct", 110.0) or 110.0)
                    font = _make_hq_font(family, px_size, bold=False, letter_spacing_pct=ls_pct)
                    w, h, _rect = _measure_text_metrics(font, text)
                    item = _LayerItem(
                        kind="text",
                        width=w,
                        height=h,
                        payload={
                            "text": text,
                            "family": family,
                            "px_size": px_size,
                            "bold": False,
                            "letter_spacing": ls_pct,
                            "color": config.exif.color,
                            "opacity": config.exif.opacity,
                            "ox_pct": config.exif.offset_x_pct,
                            "oy_pct": config.exif.offset_y_pct,
                        },
                        layer_key="exif",
                        anchor=config.exif.anchor,
                    )
                    groups.setdefault(config.exif.anchor, []).append(item)

            elif layer_key == "signature" and config.signature.enabled:
                sig_item = self._measure_signature_item(config, short_side)
                if sig_item is not None:
                    sig_item.layer_key = "signature"
                    sig_item.anchor = config.signature.anchor
                    groups.setdefault(config.signature.anchor, []).append(sig_item)

        if not groups:
            return []

        pl = float(layout.left)
        pr = float(layout.right)
        pt = float(layout.top)
        pb = float(layout.bottom)
        pw = float(layout.photo_w)
        ph = float(layout.photo_h)
        pad_in = short_side * 0.032

        placed: list[tuple[_LayerItem, float, float]] = []
        for anchor, items in groups.items():
            gap = max(2.0, min(short_side * 0.011, max(it.height for it in items) * 0.42))
            total_h = sum(it.height for it in items) + gap * max(0, len(items) - 1)
            max_w = max(it.width for it in items)

            if anchor.startswith("frame_bottom"):
                if pb >= total_h * 1.1:
                    group_y = pt + ph + (pb - total_h) / 2.0
                elif pb > 0:
                    group_y = max(0.0, pt + ph + (pb - total_h) / 2.0)
                else:
                    group_y = ch - pad_in - total_h
                edge_x = max(pl, pad_in * 0.9) if pl > 0 else pad_in
            elif anchor.startswith("frame_top"):
                if pt >= total_h * 1.1:
                    group_y = (pt - total_h) / 2.0
                elif pt > 0:
                    group_y = max(0.0, (pt - total_h) / 2.0)
                else:
                    group_y = pad_in
                edge_x = max(pl, pad_in * 0.9) if pl > 0 else pad_in
            elif anchor.startswith("photo_top"):
                group_y = pt + pad_in
                edge_x = pl + pad_in
            else:
                group_y = pt + ph - pad_in - total_h
                edge_x = pl + pad_in

            if anchor.endswith("left"):
                group_x = edge_x
                h_align = "left"
            elif anchor.endswith("right"):
                if anchor.startswith("frame_") and pr > 0:
                    right_edge = max(pr, pad_in * 0.9)
                elif anchor.startswith("photo_"):
                    right_edge = pr + pad_in
                else:
                    right_edge = pad_in
                group_x = cw - right_edge - max_w
                h_align = "right"
            else:
                group_x = (cw - max_w) / 2.0
                h_align = "center"

            cur_y = group_y
            for it in items:
                if h_align == "left":
                    ix = group_x
                elif h_align == "right":
                    ix = group_x + (max_w - it.width)
                else:
                    ix = group_x + (max_w - it.width) / 2.0

                ox = (it.payload["ox_pct"] / 100.0) * cw
                oy = (it.payload["oy_pct"] / 100.0) * ch
                placed.append((it, ix + ox, cur_y + oy))
                cur_y += it.height + gap

        return placed

    def _rasterize_item_qimage(self, item: _LayerItem, ss: int) -> tuple[QImage | None, int, int, int]:
        """Rasterize a single watermark item directly to a premultiplied Qt QImage."""
        pad = max(8, int(math.ceil(item.height * 0.35))) if item.kind == "text" else 4
        target_w = max(1, int(math.ceil(item.width))) + 2 * pad
        target_h = max(1, int(math.ceil(item.height))) + 2 * pad

        rw = target_w * ss
        rh = target_h * ss
        opacity = max(0.0, min(1.0, float(item.payload.get("opacity", 1.0))))
        r, g, b = parse_hex_color(item.payload.get("color", "#1A1A1A"), (26, 26, 26))
        color = QColor(r, g, b)

        if item.kind == "text":
            px_size = item.payload["px_size"] * ss
            font = _make_hq_font(
                item.payload["family"],
                px_size,
                bold=bool(item.payload.get("bold", False)),
                letter_spacing_pct=float(item.payload.get("letter_spacing", 100.0)),
            )
            text = item.payload["text"]
            # Re-measure AT THE ACTUAL ss-scaled font so long lines with letter-spacing NEVER clip!
            actual_w_ss, actual_h_ss, rect = _measure_text_metrics(font, text)
            rw = max(rw, int(math.ceil(actual_w_ss)) + 2 * pad * ss + 4 * ss)
            rh = max(rh, int(math.ceil(actual_h_ss)) + 2 * pad * ss + 4 * ss)
            target_w = max(target_w, int(math.ceil(rw / ss)))
            target_h = max(target_h, int(math.ceil(rh / ss)))

            qimg = QImage(rw, rh, QImage.Format.Format_RGBA8888_Premultiplied)
            qimg.fill(Qt.GlobalColor.transparent)
            p = QPainter(qimg)
            p.setRenderHints(
                QPainter.RenderHint.Antialiasing
                | QPainter.RenderHint.TextAntialiasing
                | QPainter.RenderHint.SmoothPixmapTransform
            )
            color.setAlphaF(opacity)
            p.setFont(font)
            p.setPen(color)
            p.drawText(pad * ss - rect.left(), pad * ss - rect.top(), text)
            p.end()
            return qimg, target_w, target_h, pad

        if item.kind == "logo_svg":
            tint_color = color if item.payload.get("tint", True) else None
            raw_svg = _render_svg_qimage(
                item.payload["path"],
                max(1, int(round(item.width * ss))),
                max(1, int(round(item.height * ss))),
                tint_color,
                opacity,
                dark_bg=bool(item.payload.get("dark_bg", False)),
            )
            if raw_svg is None:
                return None, target_w, target_h, pad
            padded = QImage(rw, rh, QImage.Format.Format_RGBA8888_Premultiplied)
            padded.fill(Qt.GlobalColor.transparent)
            p = QPainter(padded)
            p.drawImage(QRectF(pad * ss, pad * ss, item.width * ss, item.height * ss), raw_svg)
            p.end()
            return padded, target_w, target_h, pad

        if item.kind in ("logo_png", "sig_image"):
            tint_color = color if item.payload.get("tint") else None
            raw_png = _render_png_qimage(
                item.payload["path"],
                max(1, int(round(item.width * ss))),
                max(1, int(round(item.height * ss))),
                tint_color,
                opacity,
            )
            if raw_png is None:
                return None, target_w, target_h, pad
            padded = QImage(rw, rh, QImage.Format.Format_RGBA8888_Premultiplied)
            padded.fill(Qt.GlobalColor.transparent)
            p = QPainter(padded)
            p.drawImage(QRectF(pad * ss, pad * ss, item.width * ss, item.height * ss), raw_png)
            p.end()
            return padded, target_w, target_h, pad

        return None, target_w, target_h, pad

    def render_preview_qpixmaps(
        self,
        photo: PhotoItem,
        layout: FrameLayout,
        config: AppConfig,
    ) -> list[PreviewPixmapStamp]:
        """Ultra-fast (<1 ms) direct Qt QPixmap stamp generator for 120-FPS slider dragging."""
        out: list[PreviewPixmapStamp] = []
        for qimg, tx, ty in render_theme_qimage_stamps(
            photo, layout, config, self.font_manager, _get_cached_png_qimage
        ):
            out.append(PreviewPixmapStamp(pixmap=QPixmap.fromImage(qimg), x=float(tx), y=float(ty), scale=1.0))

        placed = self._compute_positioned_items(photo, layout, config)
        for item, x, y in placed:
            # Render 2x crisp QPixmap so zooming into 100%-200% in QGraphicsView stays razor sharp,
            # with zero Python/PIL/numpy memory copy!
            ss = 2 if item.height < 90 else 1
            qimg, _tw, _th, pad = self._rasterize_item_qimage(item, ss=ss)
            if qimg is None:
                continue
            out.append(
                PreviewPixmapStamp(
                    pixmap=QPixmap.fromImage(qimg),
                    x=float(x) - pad,
                    y=float(y) - pad,
                    scale=1.0 / float(ss),
                )
            )
        return out

    def compute_interactive_elements(
        self,
        photo: PhotoItem,
        layout: FrameLayout,
        config: AppConfig,
    ) -> list[CanvasElement]:
        """Return all selectable/draggable watermark, built-in theme & AI elements in canvas px coordinates."""
        elements: list[CanvasElement] = []
        elements.extend(
            compute_blueprint_element_rects(
                photo, layout, config, self.font_manager, _get_cached_png_qimage
            )
        )
        elements.extend(
            compute_theme_interactive_elements(
                photo, layout, config, self.font_manager
            )
        )
        base_z = len(elements)
        cw = float(max(1, layout.canvas_w))
        ch = float(max(1, layout.canvas_h))
        pl, pt, pw, ph = float(layout.left), float(layout.top), float(layout.photo_w), float(layout.photo_h)
        pb = float(layout.bottom)
        label_map = {"brand": "相机品牌", "exif": "相机参数", "signature": "个人签名"}

        for idx, (item, x, y) in enumerate(self._compute_positioned_items(photo, layout, config)):
            if not item.layer_key:
                continue
            anc = item.anchor or ""
            if anc.startswith("frame_top") and pt > 2.0:
                reg, reg_rect = "frame_top", QRectF(pl, 0.0, pw, pt)
            elif anc.startswith("frame_bottom") and pb > 2.0:
                reg, reg_rect = "frame_bottom", QRectF(pl, pt + ph, pw, pb)
            elif anc.startswith("photo_"):
                reg, reg_rect = "photo", QRectF(pl, pt, pw, ph)
            else:
                reg, reg_rect = "canvas", QRectF(0.0, 0.0, cw, ch)

            elements.append(
                CanvasElement(
                    element_id=f"native:{item.layer_key}",
                    label=label_map.get(item.layer_key, item.layer_key),
                    kind=item.layer_key,
                    rect=QRectF(float(x), float(y), max(8.0, float(item.width)), max(8.0, float(item.height))),
                    region=reg,
                    region_rect=reg_rect,
                    movable=True,
                    z_index=base_z + idx,
                )
            )
        return elements

    def render_watermark_stamps(
        self,
        photo: PhotoItem,
        layout: FrameLayout,
        config: AppConfig,
    ) -> list[WatermarkStamp]:
        """Render tight PIL RGBA stamps on the main thread for full-resolution Pillow/numpy export."""
        stamps: list[WatermarkStamp] = []
        for pil_img, tx, ty in render_theme_pil_stamps(
            photo, layout, config, self.font_manager, _get_cached_png_qimage
        ):
            stamps.append(WatermarkStamp(image=pil_img, x=tx, y=ty))

        placed = self._compute_positioned_items(photo, layout, config)
        for item, x, y in placed:
            ss = 2 if item.height < 140 else 1
            qimg, target_w, target_h, pad = self._rasterize_item_qimage(item, ss=ss)
            if qimg is None:
                continue
            pil_stamp = _qimage_to_pil_rgba(qimg)
            if ss > 1:
                pil_stamp = pil_stamp.resize((target_w, target_h), Image.Resampling.LANCZOS)
            stamps.append(
                WatermarkStamp(
                    image=pil_stamp,
                    x=int(round(x)) - pad,
                    y=int(round(y)) - pad,
                )
            )
        return stamps

    def _measure_brand_item(
        self,
        brand_key: str,
        brand_display: str,
        config: AppConfig,
        short_side: float,
    ) -> _LayerItem | None:
        logo_choice = (config.brand.logo_choice or "auto").strip().lower()
        target_h = max(10.0, short_side * (config.brand.scale_pct / 100.0))

        if config.brand.style == "logo":
            entry = resolve_brand_logo(brand_key, logo_choice)
            if entry is not None:
                should_tint = not (config.brand.preserve_logo_color and entry.is_multicolor)
                dark_bg = (not should_tint) and is_frame_dark(config.frame)
                if entry.path.suffix.lower() == ".svg":
                    renderer = _get_cached_svg_renderer(entry.path, dark_bg=dark_bg)
                    if renderer is not None:
                        ds = renderer.defaultSize()
                        aspect = (ds.width() / ds.height()) if ds.height() > 0 else 3.0
                        eff_h = target_h * (1.75 if aspect <= 1.25 else 1.0)
                        w = max(10.0, eff_h * aspect)
                        return _LayerItem(
                            kind="logo_svg",
                            width=w,
                            height=eff_h,
                            payload={
                                "path": entry.path,
                                "color": config.brand.color,
                                "opacity": config.brand.opacity,
                                "tint": should_tint,
                                "dark_bg": dark_bg,
                                "ox_pct": config.brand.offset_x_pct,
                                "oy_pct": config.brand.offset_y_pct,
                            },
                        )
                else:
                    src = _get_cached_png_qimage(entry.path)
                    if src is not None and not src.isNull() and src.height() > 0:
                        aspect = src.width() / src.height()
                        eff_h = target_h * (1.75 if aspect <= 1.25 else 1.0)
                        w = max(10.0, eff_h * aspect)
                        return _LayerItem(
                            kind="logo_png",
                            width=w,
                            height=eff_h,
                            payload={
                                "path": entry.path,
                                "color": config.brand.color,
                                "opacity": config.brand.opacity,
                                "tint": should_tint,
                                "ox_pct": config.brand.offset_x_pct,
                                "oy_pct": config.brand.offset_y_pct,
                            },
                        )

        text = (brand_display or brand_key.upper()).strip()
        if not text:
            return None
        family = config.brand.font_family or self.font_manager.get_default_exif_font()
        font = _make_hq_font(family, target_h, bold=True, letter_spacing_pct=116.0)
        w, h, _rect = _measure_text_metrics(font, text)
        return _LayerItem(
            kind="text",
            width=w,
            height=h,
            payload={
                "text": text,
                "family": family,
                "px_size": target_h,
                "bold": True,
                "letter_spacing": 116.0,
                "color": config.brand.color,
                "opacity": config.brand.opacity,
                "ox_pct": config.brand.offset_x_pct,
                "oy_pct": config.brand.offset_y_pct,
            },
        )

    def _measure_signature_item(
        self,
        config: AppConfig,
        short_side: float,
    ) -> _LayerItem | None:
        sig = config.signature
        target_h = max(10.0, short_side * (sig.scale_pct / 100.0))

        if sig.mode == "image" and sig.image_path:
            p = Path(sig.image_path)
            if p.is_file():
                src = _get_cached_png_qimage(p)
                if src is not None and not src.isNull() and src.height() > 0:
                    img_h = target_h * 1.45
                    aspect = src.width() / src.height()
                    return _LayerItem(
                        kind="sig_image",
                        width=max(10.0, img_h * aspect),
                        height=img_h,
                        payload={
                            "path": p,
                            "color": sig.color,
                            "opacity": sig.opacity,
                            "tint": sig.tint_image,
                            "ox_pct": sig.offset_x_pct,
                            "oy_pct": sig.offset_y_pct,
                        },
                    )
            return None

        text = (sig.text or "").strip()
        if not text:
            return None
        family = sig.font_family or self.font_manager.get_default_signature_font()
        px_size = target_h * 1.25
        font = _make_hq_font(family, px_size, bold=False)
        w, h, _rect = _measure_text_metrics(font, text)
        return _LayerItem(
            kind="text",
            width=w,
            height=h,
            payload={
                "text": text,
                "family": family,
                "px_size": px_size,
                "bold": False,
                "letter_spacing": 100.0,
                "color": sig.color,
                "opacity": sig.opacity,
                "ox_pct": sig.offset_x_pct,
                "oy_pct": sig.offset_y_pct,
            },
        )

    def render_preview(
        self,
        photo: PhotoItem,
        config: AppConfig,
        max_edge: int = 1280,
    ) -> tuple[Image.Image, FrameLayout]:
        """Headless/test preview helper returning composited PIL image."""
        base_img, _ = self._get_preview_base(photo, max_edge)
        p_scale = base_img.width / float(max(1, photo.width))
        layout = compute_frame_margins(
            base_img.width,
            base_img.height,
            config.frame,
            preview_scale=p_scale,
            theme_style=config.theme.style,
        )
        stamps = self.render_watermark_stamps(photo, layout, config)
        return (
            compose_preview_with_stamps(base_img, layout, config.frame.color, stamps, frame_cfg=config.frame),
            layout,
        )

    def render_full_resolution(
        self,
        photo: PhotoItem,
        config: AppConfig,
    ) -> RenderedFullImage:
        layout = compute_frame_margins(photo.width, photo.height, config.frame, theme_style=config.theme.style)
        stamps = self.render_watermark_stamps(photo, layout, config)
        return compose_full_resolution_with_stamps(photo, config, layout, stamps)


def inspect_photo_metadata(path: Path) -> PhotoItem:
    """Fast single-open header inspection (< 1 ms per JPEG/PNG/TIFF, zero pixel decode)."""
    icc_bytes: bytes | None = None
    bit_depth = 8
    raw_exif_dict: dict[str, Any] = {}
    with Image.open(path) as img:
        w, h = img.size
        icc_bytes = extract_icc_profile(img)
        if img.mode in ("I;16", "I;16L", "I;16B", "I"):
            bit_depth = 16
        raw_exif_dict = extract_exif_from_pil(img)

    has_core = any(
        raw_exif_dict.get(k) not in (None, "", [])
        for k in ("make", "model", "focal", "aperture", "shutter", "iso")
    )
    if not has_core:
        fb = _read_via_exifread_fast(path)
        for k, v in fb.items():
            if raw_exif_dict.get(k) in (None, "", []):
                raw_exif_dict[k] = v

    exif = build_exif_info_from_raw(raw_exif_dict)
    if exif.orientation in (5, 6, 7, 8):
        w, h = h, w

    if path.suffix.lower() in (".tif", ".tiff"):
        try:
            with tifffile.TiffFile(path) as tif:
                page = tif.pages[0]
                if page.dtype == np.uint16:
                    bit_depth = 16
                if icc_bytes is None:
                    tag = page.tags.get(34675)
                    if tag is not None and tag.value:
                        val = tag.value
                        icc_bytes = bytes(val) if isinstance(val, (bytes, bytearray)) else bytes(bytearray(val))
        except Exception:
            pass

    spec = match_standard_ratio(w, h)
    return PhotoItem(
        path=path,
        width=w,
        height=h,
        exif=exif,
        icc_name=describe_icc_profile(icc_bytes),
        aspect_label=spec.name,
        bit_depth=bit_depth,
    )
