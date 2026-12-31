"""Distinctive editorial/film/museum/HUD theme watermark stamp renderer (tight strips for 120-FPS & 50MP+ export)."""

from __future__ import annotations

from collections import OrderedDict
import datetime
import math
import re
import sys
from pathlib import Path
from typing import Callable

import numpy as np
import tifffile
from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from framecraft.core.canvas_elements import CanvasElement
from framecraft.core.color_mgmt import parse_hex_color
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import FrameLayout
from framecraft.models.config import AppConfig
from framecraft.models.photo_item import PhotoItem


def _pick_available_font(candidates: tuple[str, ...]) -> str:
    """Probe QFontDatabase once and pick the first installed font family (with safe fallback)."""
    try:
        from PySide6.QtGui import QFontDatabase

        avail = {f.lower(): f for f in QFontDatabase.families()}
        for cand in candidates:
            hit = avail.get(cand.lower())
            if hit:
                return hit
    except Exception:
        pass
    return candidates[0]


_FONT_UI_CJK: str | None = None
_FONT_SERIF_CJK: str | None = None
_FONT_SERIF_LATIN: str | None = None


def _ui_cjk_font_family() -> str:
    global _FONT_UI_CJK
    if _FONT_UI_CJK is None:
        cands = (
            ("PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Microsoft YaHei UI", "Sans Serif")
            if sys.platform == "darwin"
            else ("Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "SimHei", "Sans Serif")
        )
        _FONT_UI_CJK = _pick_available_font(cands)
    return _FONT_UI_CJK


def _serif_cjk_font_family() -> str:
    global _FONT_SERIF_CJK
    if _FONT_SERIF_CJK is None:
        cands = (
            ("Songti SC", "STSong", "Noto Serif CJK SC", "SimSun", "Serif")
            if sys.platform == "darwin"
            else ("SimSun", "Noto Serif CJK SC", "Songti SC", "STSong", "Serif")
        )
        _FONT_SERIF_CJK = _pick_available_font(cands)
    return _FONT_SERIF_CJK


def _serif_latin_font_family() -> str:
    global _FONT_SERIF_LATIN
    if _FONT_SERIF_LATIN is None:
        _FONT_SERIF_LATIN = _pick_available_font(("Georgia", "Times New Roman", "Baskerville", "DejaVu Serif", "Serif"))
    return _FONT_SERIF_LATIN


def _theme_slot_offset(config: AppConfig, slot: str, layout: FrameLayout) -> tuple[float, float]:
    """Return user drag offset (dx_px, dy_px) scoped to the active theme style."""
    offsets = getattr(config.theme, "item_offsets", None)
    if not isinstance(offsets, dict):
        return 0.0, 0.0
    style = getattr(config.theme, "style", "none") or "none"
    pair = offsets.get(f"{style}:{slot}")
    if pair is None:
        # Backwards-compatible fallback for legacy un-namespaced slot keys
        pair = offsets.get(slot)
    if isinstance(pair, (list, tuple)) and len(pair) >= 2:
        return (
            float(pair[0]) / 100.0 * float(layout.canvas_w),
            float(pair[1]) / 100.0 * float(layout.canvas_h),
        )
    return 0.0, 0.0


_PALETTE_CACHE: OrderedDict[tuple[str, int, int], list[tuple[int, int, int]]] = OrderedDict()
_MAX_PALETTE_CACHE = 64


def _extract_photo_palette(path: Path, k: int = 5) -> list[tuple[int, int, int]]:
    """Fast cached k-means++ dominant color palette extractor (0 ms on repeated slider frames)."""
    fallback = [(24, 28, 34), (58, 70, 88), (104, 114, 126), (168, 152, 132), (218, 206, 188)]
    try:
        resolved = str(path.resolve()).lower()
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return fallback

    key = (resolved, mtime_ns, k)
    cached = _PALETTE_CACHE.get(key)
    if cached is not None:
        _PALETTE_CACHE.move_to_end(key)
        return cached

    try:
        pts: np.ndarray | None = None
        if path.suffix.lower() in (".tif", ".tiff"):
            try:
                with tifffile.TiffFile(path) as tif:
                    if tif.pages[0].dtype == np.uint16:
                        arr = tifffile.imread(path)
                        if arr.ndim == 2:
                            arr = np.stack([arr, arr, arr], axis=-1)
                        step = max(1, max(arr.shape[0], arr.shape[1]) // 96)
                        sub = arr[::step, ::step, :3]
                        pts = (sub.astype(np.float32) / 257.0).reshape(-1, 3)
            except Exception:
                pts = None

        if pts is None:
            with Image.open(path) as img:
                if img.format == "JPEG":
                    try:
                        img.draft("RGB", (128, 128))
                    except Exception:
                        pass
                small = img.convert("RGB")
                small.thumbnail((96, 96), Image.Resampling.BILINEAR)
                pts = np.asarray(small, dtype=np.float32).reshape(-1, 3)

        if pts is None or len(pts) < k:
            return fallback

        rng = np.random.default_rng(42)
        centers = [pts[int(rng.integers(0, len(pts)))]]
        for _ in range(k - 1):
            dists = np.min([np.sum((pts - c) ** 2, axis=1) for c in centers], axis=0)
            total = float(dists.sum())
            if total <= 1e-6:
                centers.append(pts[int(rng.integers(0, len(pts)))])
            else:
                probs = dists / total
                centers.append(pts[int(rng.choice(len(pts), p=probs))])
        c_arr = np.stack(centers, axis=0)
        for _ in range(12):
            d = np.sum((pts[:, None, :] - c_arr[None, :, :]) ** 2, axis=2)
            labels = np.argmin(d, axis=1)
            for i in range(k):
                mask = labels == i
                if mask.any():
                    c_arr[i] = pts[mask].mean(axis=0)
        cols = [tuple(max(0, min(255, int(round(v)))) for v in row) for row in c_arr]
        cols.sort(key=lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2])
    except Exception:
        cols = fallback

    _PALETTE_CACHE[key] = cols
    while len(_PALETTE_CACHE) > _MAX_PALETTE_CACHE:
        _PALETTE_CACHE.popitem(last=False)
    return cols


def _draw_barcode(p: QPainter, rect: QRectF, seed_str: str, color: QColor) -> None:
    """Draw a crisp procedural Code-128 style vector barcode."""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    text = seed_str or "FRAMECRAFT30"
    bits: list[int] = []
    for i, ch in enumerate(text * 4):
        v = (ord(ch) * 17 + i * 31) % 16
        bits.extend([1, (v >> 3) & 1, 0, (v >> 2) & 1, 1, 0, (v >> 1) & 1, 0])
    n = max(1, min(len(bits), 72))
    unit = rect.width() / float(n)
    x = rect.left()
    for i in range(n):
        if bits[i]:
            p.drawRect(QRectF(x, rect.top(), max(1.0, unit * 0.92), rect.height()))
        x += unit
    p.restore()


def _render_four_border_strips(
    layout: FrameLayout,
    opacity: float,
    draw_fn: Callable[[QPainter], None],
) -> list[tuple[QImage, int, int]]:
    """Render a full-canvas vector border onto 4 tight strips strictly OUTSIDE the photo rect."""
    cw, ch = layout.canvas_w, layout.canvas_h
    pw, ph = layout.photo_w, layout.photo_h
    strips_spec = (
        (0, 0, cw, layout.top),
        (0, layout.top + ph, cw, layout.bottom),
        (0, layout.top, layout.left, ph),
        (layout.left + pw, layout.top, layout.right, ph),
    )
    out: list[tuple[QImage, int, int]] = []
    for sx, sy, sw, sh in strips_spec:
        if sw <= 0 or sh <= 0:
            continue
        qimg = _new_transparent_qimage(sw, sh)
        p = _make_painter(qimg, opacity)
        p.translate(-float(sx), -float(sy))
        draw_fn(p)
        p.end()
        out.append((qimg, sx, sy))
    return out


def _make_theme_font(
    family: str,
    pixel_size: float,
    weight: QFont.Weight = QFont.Weight.Normal,
    letter_spacing_pct: float = 100.0,
    italic: bool = False,
) -> QFont:
    font = QFont(family)
    font.setPixelSize(max(7, int(round(pixel_size))))
    font.setWeight(weight)
    if italic:
        font.setItalic(True)
    if abs(letter_spacing_pct - 100.0) > 0.1:
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, letter_spacing_pct)
    font.setStyleStrategy(
        QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias
    )
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _qimage_to_pil_rgba(qimg: QImage) -> Image.Image:
    conv = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = conv.width(), conv.height()
    bpl = conv.bytesPerLine()
    raw = bytes(conv.constBits())
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, bpl))
    return Image.fromarray(arr[:, : w * 4].reshape((h, w, 4)).copy(), mode="RGBA")


def _pil_rgba_to_qimage(img: Image.Image) -> QImage:
    rgba = img.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    return QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()


def _qcolor_hex(hex_str: str, fallback: tuple[int, int, int], alpha: float = 1.0) -> QColor:
    r, g, b = parse_hex_color(hex_str, fallback)
    c = QColor(r, g, b)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def _build_compact_exif_parts(photo: PhotoItem) -> tuple[str, str]:
    """Return (camera_model, exposure_specs) cleanly without dangling separators."""
    ex = photo.exif
    model = (ex.model or ex.brand_display or "").strip().upper()
    specs = "   ".join(p for p in (ex.focal_length, ex.aperture, ex.shutter, ex.iso) if p)
    return model, specs


def _build_full_exif_line(photo: PhotoItem, sep: str = "   ·   ") -> str:
    ex = photo.exif
    model = (ex.model or ex.brand_display or "").strip().upper()
    specs = "   ".join(p for p in (ex.focal_length, ex.aperture, ex.shutter, ex.iso) if p)
    if model and specs:
        return f"{model}{sep}{specs}"
    return model or specs


def _format_quartz_date_text(photo: PhotoItem, override: str) -> str:
    raw = (override or "").strip()
    if raw:
        return raw
    date_str = (photo.exif.date_taken or "").strip()
    m = re.match(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", date_str)
    if m:
        yy = m.group(1)[-2:]
        return f"'{yy}  {m.group(2)}  {m.group(3)}"
    now = datetime.datetime.now()
    return f"'{now.strftime('%y')}  {now.strftime('%m')}  {now.strftime('%d')}"


def _new_transparent_qimage(w: int, h: int) -> QImage:
    qimg = QImage(max(1, w), max(1, h), QImage.Format.Format_RGBA8888_Premultiplied)
    qimg.fill(Qt.GlobalColor.transparent)
    return qimg


def _make_painter(qimg: QImage, opacity: float) -> QPainter:
    p = QPainter(qimg)
    p.setRenderHints(
        QPainter.RenderHint.Antialiasing
        | QPainter.RenderHint.TextAntialiasing
        | QPainter.RenderHint.SmoothPixmapTransform
    )
    p.setOpacity(max(0.0, min(1.0, opacity)))
    return p


def _fit_text_width(painter: QPainter, font: QFont, text: str, max_w: float) -> QFont:
    """Shrink font pixelSize gently if text exceeds max_w (keeps portrait layouts crisp & collision-free)."""
    if not text or max_w <= 10.0:
        return font
    fm = QFontMetricsF(font)
    adv = fm.horizontalAdvance(text)
    if adv <= max_w:
        return font
    ratio = max(0.45, max_w / max(1.0, adv))
    shrunk = QFont(font)
    shrunk.setPixelSize(max(7, int(math.floor(font.pixelSize() * ratio))))
    return shrunk


# ---------------------------------------------------------------------------
# 1. National Geographic — Classic Yellow Magazine Frame
# ---------------------------------------------------------------------------
def _render_natgeo_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, ch = layout.canvas_w, layout.canvas_h
    pw, ph = layout.photo_w, layout.photo_h
    side = max(layout.left, int(round(min(pw, ph) * 0.04)))
    bar_h = layout.bottom
    if bar_h < 16:
        return []

    op = float(th.opacity)
    ink = _qcolor_hex(th.accent_color, (17, 17, 17))
    ink_soft = QColor(ink)
    ink_soft.setAlpha(188)

    strip = _new_transparent_qimage(cw, bar_h)
    p = _make_painter(strip, op)

    mid_y = bar_h * 0.52
    badge_h = max(14.0, min(bar_h * 0.48, pw * 0.085))
    badge_w = badge_h * 0.70
    bx = float(side)
    by = mid_y - badge_h * 0.5

    # Classic upright rectangular border emblem + title (slot: brand)
    dx_b, dy_b = _theme_slot_offset(config, "brand", layout)
    p.save()
    p.translate(dx_b, dy_b)
    stroke = max(2.0, badge_h * 0.13)
    p.setPen(QPen(ink, stroke))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF(bx, by, badge_w, badge_h))

    raw_title = (th.title or "NATIONAL GEOGRAPHIC").strip()
    words = raw_title.split()
    if len(words) >= 2:
        mid = (len(words) + 1) // 2
        line1 = " ".join(words[:mid])
        line2 = " ".join(words[mid:])
    else:
        line1 = raw_title
        line2 = ""

    tx = bx + badge_w + badge_h * 0.34
    avail_left = max(40.0, pw * 0.44 - (tx - side))
    if line2:
        f_t = _fit_text_width(
            p,
            _make_theme_font(mont, badge_h * 0.44, QFont.Weight.Bold, 114.0),
            line1 if len(line1) >= len(line2) else line2,
            avail_left,
        )
        p.setFont(f_t)
        p.setPen(ink)
        p.drawText(QRectF(tx, by - badge_h * 0.06, avail_left + 40, badge_h * 0.56), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line1)
        p.drawText(QRectF(tx, by + badge_h * 0.47, avail_left + 40, badge_h * 0.56), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line2)
    else:
        f_t = _fit_text_width(p, _make_theme_font(mont, badge_h * 0.56, QFont.Weight.Bold, 114.0), line1, avail_left)
        p.setFont(f_t)
        p.setPen(ink)
        p.drawText(QRectF(tx, by, avail_left + 40, badge_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line1)
    p.restore()

    # Right side: location/subtitle + EXIF (slot: meta)
    dx_m, dy_m = _theme_slot_offset(config, "meta", layout)
    p.save()
    p.translate(dx_m, dy_m)
    right_w = max(60.0, pw * 0.52)
    rx = float(side + pw) - right_w
    sub = (th.subtitle or "").strip()
    if not sub and photo.exif.date_taken:
        sub = photo.exif.date_taken
    exif_line = _build_full_exif_line(photo, sep="   ·   ") if th.show_exif else ""

    if sub and exif_line:
        f_sub = _fit_text_width(p, _make_theme_font(mont, badge_h * 0.34, QFont.Weight.DemiBold, 114.0), sub, right_w)
        f_ex = _fit_text_width(p, _make_theme_font(mont, badge_h * 0.28, QFont.Weight.Medium, 108.0), exif_line, right_w)
        p.setFont(f_sub)
        p.setPen(ink)
        p.drawText(QRectF(rx, by - badge_h * 0.04, right_w, badge_h * 0.50), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sub)
        p.setFont(f_ex)
        p.setPen(ink_soft)
        p.drawText(QRectF(rx, by + badge_h * 0.50, right_w, badge_h * 0.50), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, exif_line)
    elif sub or exif_line:
        single = sub or exif_line
        f_s = _fit_text_width(p, _make_theme_font(mont, badge_h * 0.34, QFont.Weight.DemiBold, 112.0), single, right_w)
        p.setFont(f_s)
        p.setPen(ink)
        p.drawText(QRectF(rx, by, right_w, badge_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, single)
    p.restore()

    p.end()
    return [(strip, 0, layout.top + ph)]


# ---------------------------------------------------------------------------
# 2. 35mm Film Sprocket Strip (Kodak / Fujifilm / Ilford)
# ---------------------------------------------------------------------------
def _render_film35mm_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, ch = layout.canvas_w, layout.canvas_h
    pw, ph = layout.photo_w, layout.photo_h
    top_h, bot_h = layout.top, layout.bottom
    if top_h < 18 and bot_h < 18:
        return []

    op = float(th.opacity)
    amber = _qcolor_hex(th.accent_color, (231, 156, 58))
    amber_soft = QColor(amber)
    amber_soft.setAlpha(210)
    side = layout.left

    stock = (th.title or "KODAK PORTRA 400").strip().upper()
    code = (th.subtitle or "5052  EM 400").strip().upper()
    frame_no = (th.frame_number or "24A").strip().upper()
    frame_num_only = re.sub(r"[^0-9]", "", frame_no) or frame_no

    strips: list[tuple[QImage, int, int]] = []
    short_side = float(min(pw, ph))
    hole_w = max(8.0, short_side * 0.052)
    hole_pitch = hole_w * 2.45

    if top_h >= 18:
        top_img = _new_transparent_qimage(cw, top_h)
        p = _make_painter(top_img, op)
        hole_h = top_h * 0.42
        hole_y = top_h * 0.14
        p.setPen(QPen(QColor(255, 255, 255, 24), max(1.0, short_side * 0.0012)))
        p.setBrush(QColor("#242327"))
        x = side * 0.55 + hole_pitch * 0.12
        while x + hole_w < cw - side * 0.35:
            p.drawRoundedRect(QRectF(x, hole_y, hole_w, hole_h), hole_w * 0.18, hole_w * 0.18)
            x += hole_pitch

        text_y = hole_y + hole_h + top_h * 0.05
        text_h = max(8.0, top_h - text_y - top_h * 0.04)
        f_edge = _fit_text_width(p, _make_theme_font(mont, top_h * 0.19, QFont.Weight.DemiBold, 122.0), stock, pw * 0.36)
        f_mid = _make_theme_font(mont, f_edge.pixelSize(), QFont.Weight.DemiBold, 120.0)
        f_sm = _fit_text_width(p, _make_theme_font(mont, top_h * 0.165, QFont.Weight.Medium, 116.0), code, pw * 0.28)

        pad_x = max(8.0, side + pw * 0.008)
        dx1, dy1 = _theme_slot_offset(config, "top_left", layout)
        p.save()
        p.translate(dx1, dy1)
        p.setFont(f_edge)
        p.setPen(amber)
        p.drawText(QRectF(pad_x, text_y, pw * 0.42, text_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, stock)
        p.restore()

        dx2, dy2 = _theme_slot_offset(config, "top_center", layout)
        p.save()
        p.translate(dx2, dy2)
        p.setFont(f_mid)
        p.setPen(amber)
        p.drawText(QRectF(side, text_y, pw, text_h), Qt.AlignmentFlag.AlignCenter, f"◀  {frame_no}  ▶")
        p.restore()

        if code:
            dx3, dy3 = _theme_slot_offset(config, "top_right", layout)
            p.save()
            p.translate(dx3, dy3)
            p.setFont(f_sm)
            p.setPen(amber_soft)
            p.drawText(QRectF(side, text_y, pw - (pad_x - side), text_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, code)
            p.restore()
        p.end()
        strips.append((top_img, 0, 0))

    if bot_h >= 18:
        bot_img = _new_transparent_qimage(cw, bot_h)
        p = _make_painter(bot_img, op)
        hole_h = bot_h * 0.42
        hole_y = bot_h - bot_h * 0.14 - hole_h
        p.setPen(QPen(QColor(255, 255, 255, 24), max(1.0, short_side * 0.0012)))
        p.setBrush(QColor("#242327"))
        x = side * 0.55 + hole_pitch * 0.12
        while x + hole_w < cw - side * 0.35:
            p.drawRoundedRect(QRectF(x, hole_y, hole_w, hole_h), hole_w * 0.18, hole_w * 0.18)
            x += hole_pitch

        text_y = bot_h * 0.04
        text_h = max(8.0, hole_y - text_y - bot_h * 0.04)
        pad_x = max(8.0, side + pw * 0.008)
        f_edge = _make_theme_font(mont, bot_h * 0.19, QFont.Weight.DemiBold, 122.0)
        p.setFont(f_edge)
        p.setPen(amber)
        p.drawText(QRectF(pad_x, text_y, pw * 0.22, text_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, frame_num_only)
        p.drawText(QRectF(side, text_y, pw - (pad_x - side), text_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{frame_no} ▶")

        if th.show_exif:
            exif_line = _build_full_exif_line(photo, sep="   ·   ")
            if exif_line:
                dxb, dyb = _theme_slot_offset(config, "bottom_meta", layout)
                p.save()
                p.translate(dxb, dyb)
                f_ex = _fit_text_width(p, _make_theme_font(mont, bot_h * 0.165, QFont.Weight.Medium, 114.0), exif_line, pw * 0.68)
                p.setFont(f_ex)
                p.setPen(amber_soft)
                p.drawText(QRectF(side, text_y, pw, text_h), Qt.AlignmentFlag.AlignCenter, exif_line)
                p.restore()
        p.end()
        strips.append((bot_img, 0, top_h + ph))

    return strips


# ---------------------------------------------------------------------------
# 3. Cinema Letterbox — Bilingual Movie Subtitles
# ---------------------------------------------------------------------------
def _render_cinema_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, pw, ph = layout.canvas_w, layout.photo_w, layout.photo_h
    top_h, bot_h = layout.top, layout.bottom
    op = float(th.opacity)
    sub_col = _qcolor_hex(th.accent_color, (243, 232, 200))
    sub_en_col = QColor(sub_col)
    sub_en_col.setAlpha(205)

    strips: list[tuple[QImage, int, int]] = []
    pad_x = max(14.0, cw * 0.036)

    if top_h >= 16 and th.show_exif:
        top_img = _new_transparent_qimage(cw, top_h)
        p = _make_painter(top_img, op)
        tc = (th.frame_number or "00:14:28:12").strip()
        f_top = _make_theme_font(mont, top_h * 0.16, QFont.Weight.Medium, 120.0)
        dot_r = max(2.5, top_h * 0.044)
        dxr, dyr = _theme_slot_offset(config, "rec", layout)
        p.save()
        p.translate(dxr, dyr)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#D9423A"))
        p.drawEllipse(QPointF(pad_x + dot_r, top_h * 0.51), dot_r, dot_r)
        p.setFont(f_top)
        p.setPen(QColor(186, 184, 180, 180))
        p.drawText(QRectF(pad_x + dot_r * 3.2, 0, cw * 0.45, top_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"REC   {tc}")
        p.restore()

        model, specs = _build_compact_exif_parts(photo)
        right_parts = [x for x in (model, photo.exif.focal_length.upper(), photo.exif.aperture.upper(), "24FPS") if x]
        right_txt = "   ·   ".join(right_parts)
        dxe, dye = _theme_slot_offset(config, "top_exif", layout)
        p.save()
        p.translate(dxe, dye)
        f_r = _fit_text_width(p, f_top, right_txt, cw * 0.48)
        p.setFont(f_r)
        p.setPen(QColor(186, 184, 180, 180))
        p.drawText(QRectF(cw * 0.48, 0, cw * 0.52 - pad_x, top_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_txt)
        p.restore()
        p.end()
        strips.append((top_img, 0, 0))

    if bot_h >= 16:
        bot_img = _new_transparent_qimage(cw, bot_h)
        p = _make_painter(bot_img, op)
        cn = (th.title or "").strip()
        en = (th.subtitle or "").strip()
        avail = cw - pad_x * 2
        if cn and en:
            f_cn = _fit_text_width(p, _make_theme_font(_ui_cjk_font_family(), bot_h * 0.27, QFont.Weight.Normal, 114.0), cn, avail)
            f_en = _fit_text_width(p, _make_theme_font(mont, bot_h * 0.155, QFont.Weight.Medium, 122.0), en, avail)
            dx1, dy1 = _theme_slot_offset(config, "sub_zh", layout)
            p.save()
            p.translate(dx1, dy1)
            p.setFont(f_cn)
            p.setPen(sub_col)
            p.drawText(QRectF(pad_x, bot_h * 0.15, avail, bot_h * 0.42), Qt.AlignmentFlag.AlignCenter, cn)
            p.restore()
            dx2, dy2 = _theme_slot_offset(config, "sub_en", layout)
            p.save()
            p.translate(dx2, dy2)
            p.setFont(f_en)
            p.setPen(sub_en_col)
            p.drawText(QRectF(pad_x, bot_h * 0.56, avail, bot_h * 0.28), Qt.AlignmentFlag.AlignCenter, en)
            p.restore()
        elif cn or en:
            txt = cn or en
            fam = _ui_cjk_font_family() if cn else mont
            dx1, dy1 = _theme_slot_offset(config, "sub_zh" if cn else "sub_en", layout)
            p.save()
            p.translate(dx1, dy1)
            f_one = _fit_text_width(p, _make_theme_font(fam, bot_h * 0.28, QFont.Weight.Normal, 116.0), txt, avail)
            p.setFont(f_one)
            p.setPen(sub_col)
            p.drawText(QRectF(pad_x, 0, avail, bot_h), Qt.AlignmentFlag.AlignCenter, txt)
            p.restore()
        p.end()
        strips.append((bot_img, 0, top_h + ph))

    return strips


# ---------------------------------------------------------------------------
# 4. Museum Exhibition Plaque
# ---------------------------------------------------------------------------
def _render_museum_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
    mont: str,
    png_loader,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, pw, ph = layout.canvas_w, layout.photo_w, layout.photo_h
    bar_h = layout.bottom
    if bar_h < 24:
        return []

    op = float(th.opacity)
    side = max(layout.left, int(round(min(pw, ph) * 0.05)))
    accent = _qcolor_hex(th.accent_color, (154, 133, 91))
    ink = QColor("#1A1917")
    ink_sub = QColor("#56534D")
    ink_muted = QColor("#7C7870")

    strip = _new_transparent_qimage(cw, bar_h)
    p = _make_painter(strip, op)
    cy = bar_h * 0.50

    # Left: Catalog No + vertical divider + Title + Signature (slot: left)
    dxl, dyl = _theme_slot_offset(config, "left", layout)
    p.save()
    p.translate(dxl, dyl)
    cat_no = (th.frame_number or "NO. 024").strip()
    cur_x = float(side)
    if cat_no:
        f_no = _make_theme_font(mont, bar_h * 0.145, QFont.Weight.DemiBold, 114.0)
        p.setFont(f_no)
        p.setPen(accent)
        no_w = QFontMetricsF(f_no).horizontalAdvance(cat_no) + bar_h * 0.14
        p.drawText(QRectF(cur_x, cy - bar_h * 0.24, no_w, bar_h * 0.48), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, cat_no)
        div_x = cur_x + no_w + bar_h * 0.04
        p.setPen(QPen(QColor("#C6BCA8"), max(1.2, bar_h * 0.01)))
        p.drawLine(QPointF(div_x, cy - bar_h * 0.22), QPointF(div_x, cy + bar_h * 0.22))
        cur_x = div_x + bar_h * 0.18

    title = (th.title or "光影纪事 · 静谧时刻").strip()
    left_max_w = max(50.0, pw * 0.46 - (cur_x - side))

    has_sig = bool(th.show_signature)
    sig_drawn = False
    if title:
        f_t = _fit_text_width(p, _make_theme_font(_serif_cjk_font_family(), bar_h * 0.195, QFont.Weight.DemiBold, 116.0), title, left_max_w)
        p.setFont(f_t)
        p.setPen(ink)
        ty = (cy - bar_h * 0.25) if has_sig else (cy - bar_h * 0.14)
        p.drawText(QRectF(cur_x, ty, left_max_w, bar_h * 0.27), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

    if has_sig:
        sig_y = cy + bar_h * 0.02
        sig_h = bar_h * 0.26
        if config.signature.mode == "image" and config.signature.image_path:
            sig_path = Path(config.signature.image_path)
            src = png_loader(sig_path) if sig_path.is_file() else None
            if src is not None and not src.isNull() and src.height() > 0:
                aspect = src.width() / float(src.height())
                draw_h = sig_h * 1.15
                draw_w = min(left_max_w, draw_h * aspect)
                draw_h = draw_w / max(0.1, aspect)
                p.drawImage(QRectF(cur_x, sig_y + (sig_h - draw_h) * 0.5, draw_w, draw_h), src)
                sig_drawn = True
        if not sig_drawn:
            sig_text = (config.signature.text or "").strip()
            if sig_text:
                sig_fam = config.signature.font_family or font_manager.get_default_signature_font()
                f_sig = _fit_text_width(p, _make_theme_font(sig_fam, bar_h * 0.25, QFont.Weight.Normal), sig_text, left_max_w)
                p.setFont(f_sig)
                p.setPen(ink_sub)
                p.drawText(QRectF(cur_x, sig_y, left_max_w, sig_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sig_text)
    p.restore()

    # Right: Museum catalog EXIF (slot: right)
    if th.show_exif:
        dxr, dyr = _theme_slot_offset(config, "right", layout)
        p.save()
        p.translate(dxr, dyr)
        ex = photo.exif
        right_w = max(50.0, pw * 0.46)
        rx = float(side + pw) - right_w
        line1_parts = [x for x in ((ex.model or ex.brand_display).upper(), ex.lens) if x]
        line1 = "   ·   ".join(line1_parts)
        spec_parts = [x for x in (ex.focal_length, ex.aperture, ex.shutter, ex.iso) if x]
        spec_str = "   ".join(spec_parts)
        line2_parts = [x for x in (spec_str, ex.date_taken) if x]
        line2 = "   ·   ".join(line2_parts)
        if not line1 and th.subtitle:
            line1 = th.subtitle.strip()

        if line1 and line2:
            f1 = _fit_text_width(p, _make_theme_font(mont, bar_h * 0.145, QFont.Weight.DemiBold, 112.0), line1, right_w)
            f2 = _fit_text_width(p, _make_theme_font(mont, bar_h * 0.125, QFont.Weight.Medium, 108.0), line2, right_w)
            p.setFont(f1)
            p.setPen(ink)
            p.drawText(QRectF(rx, cy - bar_h * 0.22, right_w, bar_h * 0.22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, line1)
            p.setFont(f2)
            p.setPen(ink_muted)
            p.drawText(QRectF(rx, cy + bar_h * 0.03, right_w, bar_h * 0.22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, line2)
        elif line1 or line2:
            one = line1 or line2
            f1 = _fit_text_width(p, _make_theme_font(mont, bar_h * 0.145, QFont.Weight.DemiBold, 112.0), one, right_w)
            p.setFont(f1)
            p.setPen(ink)
            p.drawText(QRectF(rx, cy - bar_h * 0.12, right_w, bar_h * 0.24), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, one)
        p.restore()

    p.end()
    return [(strip, 0, layout.top + ph)]


# ---------------------------------------------------------------------------
# 5. Retro Quartz Glowing 7-Segment Date Stamp
# ---------------------------------------------------------------------------
_SEG_MAP: dict[str, str] = {
    "0": "abcdef",
    "1": "bc",
    "2": "abdeg",
    "3": "abcdg",
    "4": "bcfg",
    "5": "acdfg",
    "6": "acdefg",
    "7": "abc",
    "8": "abcdefg",
    "9": "abcdfg",
}


def _draw_7seg_digit(
    draw: ImageDraw.ImageDraw,
    ch: str,
    x: float,
    y: float,
    w: float,
    h: float,
    thick: float,
    color: tuple[int, int, int, int],
) -> None:
    tw = max(2, int(round(thick)))
    if ch == "'":
        draw.line([(x + w * 0.56, y + h * 0.03), (x + w * 0.40, y + h * 0.28)], fill=color, width=tw)
        return
    if ch in (".", "-", "/"):
        if ch == ".":
            r = max(2.0, thick * 0.72)
            draw.ellipse([x + w * 0.35 - r, y + h - r * 2, x + w * 0.35 + r, y + h], fill=color)
        elif ch == "-":
            draw.line([(x + w * 0.15, y + h * 0.5), (x + w * 0.85, y + h * 0.5)], fill=color, width=tw)
        else:
            draw.line([(x + w * 0.80, y + h * 0.08), (x + w * 0.20, y + h * 0.92)], fill=color, width=tw)
        return

    segs = _SEG_MAP.get(ch, "")
    if not segs:
        return
    slant = w * 0.12

    def pt(nx: float, ny: float) -> tuple[float, float]:
        return (x + nx * w + (1.0 - ny) * slant, y + ny * h)

    gap = 0.075
    lines = {
        "a": (pt(gap, 0.0), pt(1.0 - gap, 0.0)),
        "b": (pt(1.0, gap), pt(1.0, 0.5 - gap)),
        "c": (pt(1.0, 0.5 + gap), pt(1.0, 1.0 - gap)),
        "d": (pt(gap, 1.0), pt(1.0 - gap, 1.0)),
        "e": (pt(0.0, 0.5 + gap), pt(0.0, 1.0 - gap)),
        "f": (pt(0.0, gap), pt(0.0, 0.5 - gap)),
        "g": (pt(gap, 0.5), pt(1.0 - gap, 0.5)),
    }
    for s in segs:
        draw.line(lines[s], fill=color, width=tw)


def _render_quartz_pil_stamp(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
) -> tuple[Image.Image, int, int] | None:
    th = config.theme
    pw, ph = layout.photo_w, layout.photo_h
    short_side = float(max(1, min(pw, ph)))
    text = _format_quartz_date_text(photo, th.subtitle or th.title)
    if not text:
        return None

    dh = max(14.0, short_side * 0.046)
    dw = dh * 0.54
    thick_core = max(2.2, dh * 0.115)
    thick_glow = thick_core * 2.35

    # Advance width per character
    advances: list[float] = []
    for ch in text:
        if ch == " ":
            advances.append(dw * 0.52)
        elif ch in ("'", "."):
            advances.append(dw * 0.56)
        else:
            advances.append(dw * 1.32)
    total_w = sum(advances) + dw * 0.16

    pad = int(math.ceil(dh * 0.85))
    sw = max(8, int(math.ceil(total_w)) + pad * 2)
    sh = max(8, int(math.ceil(dh)) + pad * 2)

    r, g, b = parse_hex_color(th.accent_color, (255, 74, 28))
    # Brighter core tint + saturated glow halo
    core_col = (min(255, int(r * 0.65 + 95)), min(255, int(g * 0.72 + 88)), min(255, int(b * 0.65 + 40)), 255)
    glow_col = (r, max(0, int(g * 0.80)), max(0, int(b * 0.60)), 225)

    ov_glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    ov_core = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d_glow = ImageDraw.Draw(ov_glow)
    d_core = ImageDraw.Draw(ov_core)

    cx = float(pad)
    cy = float(pad)
    for ch, adv in zip(text, advances):
        if ch != " ":
            _draw_7seg_digit(d_glow, ch, cx, cy, dw, dh, thick_glow, glow_col)
            _draw_7seg_digit(d_core, ch, cx, cy, dw, dh, thick_core, core_col)
        cx += adv

    glow1 = ov_glow.filter(ImageFilter.GaussianBlur(radius=max(1.5, dh * 0.28)))
    glow2 = ov_glow.filter(ImageFilter.GaussianBlur(radius=max(1.0, dh * 0.11)))
    core_soft = ov_core.filter(ImageFilter.GaussianBlur(radius=max(0.4, dh * 0.02)))

    stamp = Image.alpha_composite(glow1, glow2)
    stamp = Image.alpha_composite(stamp, core_soft)

    op = max(0.0, min(1.0, float(th.opacity)))
    if op < 0.999:
        a = stamp.getchannel("A").point(lambda v: int(round(v * op)))
        stamp.putalpha(a)

    if th.quartz_on_photo or layout.bottom < dh * 1.35:
        x = int(round(layout.left + pw - short_side * 0.068 - total_w)) - pad
        y = int(round(layout.top + ph - short_side * 0.058 - dh)) - pad
    else:
        x = int(round(layout.left + pw - total_w)) - pad
        y = int(round(layout.top + ph + (layout.bottom - dh) * 0.5)) - pad
    dxq, dyq = _theme_slot_offset(config, "date", layout)
    return stamp, x + int(round(dxq)), y + int(round(dyq))


# ---------------------------------------------------------------------------
# 6. Camera Viewfinder HUD — Optical Telemetry + Corner Brackets
# ---------------------------------------------------------------------------
def _render_viewfinder_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, pw, ph = layout.canvas_w, layout.photo_w, layout.photo_h
    top_h, bot_h, side = layout.top, layout.bottom, layout.left
    op = float(th.opacity)
    accent = _qcolor_hex(th.accent_color, (212, 163, 89))

    strips: list[tuple[QImage, int, int]] = []
    short_side = float(min(pw, ph))

    # 1. Top HUD bar
    if top_h >= 14:
        top_img = _new_transparent_qimage(cw, top_h)
        p = _make_painter(top_img, op)
        left_tag = (th.title or "[ RAW 14-BIT ]  ·  AF-S").strip()
        f_top = _make_theme_font(mont, top_h * 0.25, QFont.Weight.Medium, 118.0)
        dxtl, dytl = _theme_slot_offset(config, "top_left", layout)
        p.save()
        p.translate(dxtl, dytl)
        p.setFont(_fit_text_width(p, f_top, left_tag, pw * 0.48))
        p.setPen(QColor("#8E94A0"))
        p.drawText(QRectF(side, 0, pw * 0.5, top_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, left_tag)
        p.restore()

        if th.show_exif:
            ex = photo.exif
            right_parts = [x for x in ((ex.model or ex.brand_display).upper(), ex.focal_length.upper()) if x]
            right_txt = "   ·   ".join(right_parts)
            if right_txt:
                dxtr, dytr = _theme_slot_offset(config, "top_right", layout)
                p.save()
                p.translate(dxtr, dytr)
                p.setFont(_fit_text_width(p, f_top, right_txt, pw * 0.48))
                p.setPen(QColor("#8E94A0"))
                p.drawText(QRectF(side + pw * 0.5, 0, pw * 0.5, top_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_txt)
                p.restore()
        p.end()
        strips.append((top_img, 0, 0))

    # 2. Four tiny tight L-shaped corner brackets strictly OUTSIDE the photo
    if side >= 6 and top_h >= 6 and bot_h >= 6:
        b_len = max(12.0, short_side * 0.045)
        b_gap = max(3.0, min(side * 0.24, short_side * 0.009))
        stroke = max(1.5, short_side * 0.0022)
        box = int(math.ceil(b_len + stroke * 4))
        pad = int(math.ceil(stroke * 2))

        corners = [
            ("tl", int(round(side - b_gap)) - pad, int(round(top_h - b_gap)) - pad),
            ("tr", int(round(side + pw + b_gap - b_len)) - pad, int(round(top_h - b_gap)) - pad),
            ("bl", int(round(side - b_gap)) - pad, int(round(top_h + ph + b_gap - b_len)) - pad),
            ("br", int(round(side + pw + b_gap - b_len)) - pad, int(round(top_h + ph + b_gap - b_len)) - pad),
        ]
        for which, cx0, cy0 in corners:
            ci = _new_transparent_qimage(box, box)
            p = _make_painter(ci, op)
            p.setPen(QPen(accent, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap))
            if which == "tl":
                p.drawLine(QPointF(pad, pad + b_len), QPointF(pad, pad))
                p.drawLine(QPointF(pad, pad), QPointF(pad + b_len, pad))
            elif which == "tr":
                p.drawLine(QPointF(pad, pad), QPointF(pad + b_len, pad))
                p.drawLine(QPointF(pad + b_len, pad), QPointF(pad + b_len, pad + b_len))
            elif which == "bl":
                p.drawLine(QPointF(pad, pad), QPointF(pad, pad + b_len))
                p.drawLine(QPointF(pad, pad + b_len), QPointF(pad + b_len, pad + b_len))
            else:
                p.drawLine(QPointF(pad, pad + b_len), QPointF(pad + b_len, pad + b_len))
                p.drawLine(QPointF(pad + b_len, pad + b_len), QPointF(pad + b_len, pad))
            p.end()
            strips.append((ci, cx0, cy0))

    # 3. Bottom HUD telemetry bar + exposure meter scale
    if bot_h >= 20:
        bot_img = _new_transparent_qimage(cw, bot_h)
        p = _make_painter(bot_img, op)
        cy = bot_h * 0.52

        dxbl, dybl = _theme_slot_offset(config, "bottom_left", layout)
        p.save()
        p.translate(dxbl, dybl)
        led_r = max(2.8, bot_h * 0.062)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#4CD97B"))
        p.drawEllipse(QPointF(side + led_r, cy), led_r, led_r)

        if th.show_exif:
            ex = photo.exif
            raw_sh = (ex.shutter or "").strip()
            if raw_sh.startswith("1/") and raw_sh.endswith("s"):
                evf_sh = raw_sh[:-1]
            elif raw_sh.endswith("s"):
                evf_sh = raw_sh[:-1] + '"'
            else:
                evf_sh = raw_sh
            hud_parts = [
                evf_sh,
                ex.aperture.upper().replace("/", "") if ex.aperture else "",
                ex.iso,
            ]
            hud_txt = "    ".join(x for x in hud_parts if x)
            if not hud_txt:
                hud_txt = "M  ·  EVF"
            f_hud = _fit_text_width(p, _make_theme_font(mont, bot_h * 0.23, QFont.Weight.DemiBold, 112.0), hud_txt, pw * 0.52)
            p.setFont(f_hud)
            p.setPen(QColor("#ECEEF2"))
            p.drawText(QRectF(side + led_r * 3.4, 0, pw * 0.55, bot_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hud_txt)
        p.restore()

        # Exposure meter scale (-2 .. 0 .. +2) on right
        dxbr, dybr = _theme_slot_offset(config, "bottom_right", layout)
        p.save()
        p.translate(dxbr, dybr)
        meter_w = min(pw * 0.32, short_side * 0.36)
        mx0 = float(side + pw) - meter_w
        ticks = 13
        f_scale = _make_theme_font(mont, bot_h * 0.145, QFont.Weight.Medium, 105.0)
        p.setFont(f_scale)
        major_w = max(1.5, bot_h * 0.018)
        minor_w = max(1.0, bot_h * 0.011)
        for i in range(ticks):
            tx = mx0 + (meter_w * i) / (ticks - 1)
            is_major = (i % 3) == 0
            th_len = bot_h * (0.16 if is_major else 0.09)
            p.setPen(QPen(accent if i == 6 else QColor("#6E7480"), major_w if is_major else minor_w))
            p.drawLine(QPointF(tx, cy - th_len * 0.5), QPointF(tx, cy + th_len * 0.5))
            if is_major:
                val = (i - 6) // 3
                lbl = f"{val:+d}" if val != 0 else "0"
                p.setPen(accent if val == 0 else QColor("#8A909C"))
                p.drawText(QRectF(tx - bot_h * 0.24, cy - bot_h * 0.36, bot_h * 0.48, bot_h * 0.22), Qt.AlignmentFlag.AlignCenter, lbl)

        ptr_x = mx0 + (meter_w * 6) / (ticks - 1)
        tri_r = max(3.5, bot_h * 0.055)
        tri = QPainterPath()
        tri.moveTo(ptr_x, cy + bot_h * 0.13)
        tri.lineTo(ptr_x - tri_r, cy + bot_h * 0.13 + tri_r * 1.9)
        tri.lineTo(ptr_x + tri_r, cy + bot_h * 0.13 + tri_r * 1.9)
        tri.closeSubpath()
        p.fillPath(tri, accent)
        p.restore()
        p.end()
        strips.append((bot_img, 0, top_h + ph))

    return strips


# ---------------------------------------------------------------------------
# 7. Pantone Auto Color Palette Swatch Frame
# ---------------------------------------------------------------------------
def _render_pantone_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, pw, ph = layout.canvas_w, layout.photo_w, layout.photo_h
    bar_h = layout.bottom
    if bar_h < 28:
        return []

    palette = _extract_photo_palette(photo.path, k=5)
    side = max(layout.left, int(round(min(pw, ph) * 0.04)))
    op = float(th.opacity)
    ink = _qcolor_hex(th.accent_color, (27, 27, 27))

    strip = _new_transparent_qimage(cw, bar_h)
    p = _make_painter(strip, op)

    # Fit 5 swatch cards comfortably on left (adapt width for portrait photos)
    card_h = min(bar_h * 0.64, pw * 0.16)
    card_w = card_h * 0.74
    gap = card_w * 0.16
    total_cards_w = card_w * 5 + gap * 4
    max_cards_w = pw * 0.56
    if total_cards_w > max_cards_w:
        scale = max_cards_w / max(1.0, total_cards_w)
        card_w *= scale
        card_h *= scale
        gap *= scale
        total_cards_w = max_cards_w

    cy = (bar_h - card_h) * 0.50
    f_pan = _make_theme_font(mont, max(6.5, card_h * 0.105), QFont.Weight.Bold, 106.0)
    f_hex = _make_theme_font(mont, max(6.0, card_h * 0.095), QFont.Weight.Medium, 102.0)

    dxs, dys = _theme_slot_offset(config, "swatches", layout)
    p.save()
    p.translate(dxs, dys)
    sx = float(side)
    for r, g, b in palette:
        card = QRectF(sx, cy, card_w, card_h)
        # Subtle elevation shadow under each swatch card
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 18))
        p.drawRoundedRect(card.adjusted(-1, 2, 2, 4), 4.0, 4.0)

        p.setPen(QPen(QColor("#E3E0D8"), max(1.0, card_h * 0.01)))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(card, 4.0, 4.0)

        color_h = card_h * 0.67
        pad_c = max(2.0, card_w * 0.04)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(r, g, b))
        p.drawRoundedRect(QRectF(sx + pad_c, cy + pad_c, card_w - pad_c * 2, color_h - pad_c), 2.5, 2.5)

        hex_code = f"#{r:02X}{g:02X}{b:02X}"
        p.setFont(f_pan)
        p.setPen(QColor("#1A1A1A"))
        p.drawText(QRectF(sx + pad_c * 1.4, cy + color_h + pad_c * 0.5, card_w - pad_c * 2.5, card_h * 0.14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "PANTONE")
        p.setFont(f_hex)
        p.setPen(QColor("#787670"))
        p.drawText(QRectF(sx + pad_c * 1.4, cy + color_h + card_h * 0.16, card_w - pad_c * 2.5, card_h * 0.14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hex_code)
        sx += card_w + gap
    p.restore()

    # Right caption: title + EXIF (slot: meta)
    dxm, dym = _theme_slot_offset(config, "meta", layout)
    p.save()
    p.translate(dxm, dym)
    rx = float(side) + total_cards_w + max(12.0, pw * 0.02)
    rw = max(40.0, float(side + pw) - rx)
    title = (th.title or "COLOR PALETTE").strip()
    f_t = _fit_text_width(p, _make_theme_font(mont, bar_h * 0.14, QFont.Weight.Bold, 118.0), title, rw)
    p.setFont(f_t)
    p.setPen(ink)
    p.drawText(QRectF(rx, cy + card_h * 0.08, rw, card_h * 0.30), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, title)

    if th.show_exif:
        ex = photo.exif
        line1 = "   ·   ".join(x for x in ((ex.model or ex.brand_display).upper(), ex.focal_length, ex.aperture) if x)
        line2 = "   ·   ".join(x for x in (ex.shutter, ex.iso, ex.date_taken) if x)
        if not line1 and th.subtitle:
            line1 = th.subtitle.strip()
        if line1:
            f1 = _fit_text_width(p, _make_theme_font(mont, bar_h * 0.105, QFont.Weight.Medium, 108.0), line1, rw)
            p.setFont(f1)
            p.setPen(QColor("#5A5854"))
            p.drawText(QRectF(rx, cy + card_h * 0.40, rw, card_h * 0.24), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, line1)
        if line2:
            f2 = _fit_text_width(p, _make_theme_font(mont, bar_h * 0.095, QFont.Weight.Normal, 106.0), line2, rw)
            p.setFont(f2)
            p.setPen(QColor("#8E8B84"))
            p.drawText(QRectF(rx, cy + card_h * 0.65, rw, card_h * 0.22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, line2)
    p.restore()

    p.end()
    return [(strip, 0, layout.top + ph)]


# ---------------------------------------------------------------------------
# 8. New Chinese Scroll — Rice Paper Mount + Vertical Calligraphy + Vermilion Seal
# ---------------------------------------------------------------------------
def _render_chinese_scroll_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, ch = layout.canvas_w, layout.canvas_h
    pw, ph = layout.photo_w, layout.photo_h
    left, right, top, bot = layout.left, layout.right, layout.top, layout.bottom
    if right < 24:
        return []

    op = float(th.opacity)
    seal_col = _qcolor_hex(th.accent_color, (182, 43, 35))
    sig_fam = config.signature.font_family or font_manager.get_default_signature_font()
    serif_cjk = _serif_cjk_font_family()

    title_text = (th.title or "雪岭映碧湖").strip()
    sub_text = (th.subtitle or "").strip()
    seal_text = (th.frame_number or "晚来榕印").strip()
    outer_pad = max(6.0, min(left, top) * 0.36)
    line_w = max(1.2, min(pw, ph) * 0.0018)
    inner_gap = max(3.0, min(left, top) * 0.08)

    def _draw_all(p: QPainter) -> None:
        # Outer double silk border
        p.setPen(QPen(QColor("#C2B49A"), line_w))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(outer_pad, outer_pad, cw - outer_pad * 2, ch - outer_pad * 2))
        p.setPen(QPen(QColor("#D8CEBC"), max(1.0, line_w * 0.65)))
        p.drawRect(QRectF(outer_pad + inner_gap, outer_pad + inner_gap, cw - (outer_pad + inner_gap) * 2, ch - (outer_pad + inner_gap) * 2))

        # Inner silk mount hairline around photo
        p.setPen(QPen(QColor("#B6A688"), line_w))
        p.drawRect(QRectF(left - inner_gap, top - inner_gap, pw + inner_gap * 2, ph + inner_gap * 2))

        # Right vertical inscription area
        right_usable = max(20.0, right - outer_pad - inner_gap * 2)
        col1_x = left + pw + right_usable * 0.62
        col2_x = left + pw + right_usable * 0.28

        # Main vertical calligraphy column (slot: title)
        if title_text:
            dxt, dyt = _theme_slot_offset(config, "title", layout)
            p.save()
            p.translate(dxt, dyt)
            chars1 = [c for c in title_text if c.strip()]
            px1 = min(ph * 0.068, right_usable * 0.34, (ph * 0.68) / max(1, len(chars1)))
            f_main = _make_theme_font(sig_fam, max(10.0, px1))
            p.setFont(f_main)
            p.setPen(QColor("#231F1C"))
            step1 = px1 * 1.12
            y1 = top + ph * 0.11
            for ch_s in chars1:
                p.drawText(QRectF(col1_x - px1 * 0.7, y1, px1 * 1.4, step1), Qt.AlignmentFlag.AlignCenter, ch_s)
                y1 += step1
            p.restore()

        # Secondary inscription column (slot: subtitle) + Vermilion Seal (slot: seal)
        y2 = top + ph * 0.25
        if sub_text:
            dxsu, dysu = _theme_slot_offset(config, "subtitle", layout)
            p.save()
            p.translate(dxsu, dysu)
            px2 = min(ph * 0.038, right_usable * 0.20, (ph * 0.50) / max(1, len(sub_text)))
            f_sub = _make_theme_font(sig_fam, max(8.5, px2))
            p.setFont(f_sub)
            p.setPen(QColor("#4F4840"))
            step2 = px2 * 1.16
            for ch_s in sub_text:
                if ch_s == " ":
                    y2 += step2 * 0.35
                    continue
                p.drawText(QRectF(col2_x - px2 * 0.7, y2, px2 * 1.4, step2), Qt.AlignmentFlag.AlignCenter, ch_s)
                y2 += step2
            p.restore()

        # Vermilion Square Seal (朱砂印章)
        if seal_text:
            dxse, dyse = _theme_slot_offset(config, "seal", layout)
            p.save()
            p.translate(dxse, dyse)
            seal_chars = [c for c in seal_text if c.strip()][:4]
            seal_sz = min(ph * 0.066, right_usable * 0.30)
            sx = col2_x - seal_sz * 0.5
            sy = min(top + ph - seal_sz - ph * 0.04, y2 + ph * 0.025)
            seal_rect = QRectF(sx, sy, seal_sz, seal_sz)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(seal_col)
            p.drawRoundedRect(seal_rect, max(2.0, seal_sz * 0.06), max(2.0, seal_sz * 0.06))
            inset = max(2.0, seal_sz * 0.06)
            p.setPen(QPen(QColor("#F2ECE0"), max(1.0, seal_sz * 0.03)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(seal_rect.adjusted(inset, inset, -inset, -inset), 1.5, 1.5)

            p.setPen(QColor("#F4EDE0"))
            inner_sz = seal_sz - inset * 2.5
            if len(seal_chars) <= 2:
                f_seal = _make_theme_font(serif_cjk, max(7.0, inner_sz * 0.44), QFont.Weight.Bold)
                p.setFont(f_seal)
                half_h = inner_sz / max(1, len(seal_chars))
                for idx_c, ch_s in enumerate(seal_chars):
                    p.drawText(QRectF(sx + inset * 1.25, sy + inset * 1.25 + idx_c * half_h, inner_sz, half_h), Qt.AlignmentFlag.AlignCenter, ch_s)
            else:
                # Traditional 2x2 right-to-left seal grid
                f_seal = _make_theme_font(serif_cjk, max(7.0, inner_sz * 0.42), QFont.Weight.Bold)
                p.setFont(f_seal)
                half = inner_sz * 0.5
                ox0 = sx + inset * 1.25
                oy0 = sy + inset * 1.25
                positions = [(1, 0), (1, 1), (0, 0), (0, 1)]
                for ch_s, (gx, gy) in zip(seal_chars, positions):
                    p.drawText(QRectF(ox0 + gx * half, oy0 + gy * half, half, half), Qt.AlignmentFlag.AlignCenter, ch_s)
            p.restore()

    return _render_four_border_strips(layout, op, _draw_all)


# ---------------------------------------------------------------------------
# 9. Music Player Card (Frosted Glass Now Playing)
# ---------------------------------------------------------------------------
def _render_music_player_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, pw, ph = layout.canvas_w, layout.photo_w, layout.photo_h
    bar_h = layout.bottom
    if bar_h < 40:
        return []

    side = layout.left
    op = float(th.opacity)
    heart_col = _qcolor_hex(th.accent_color, (232, 90, 106))

    strip = _new_transparent_qimage(cw, bar_h)
    p = _make_painter(strip, op)

    ui_y = bar_h * 0.13
    song_title = (th.title or "山海与微风的黄昏").strip()
    artist = (th.subtitle or "").strip()
    if th.show_exif:
        ex_short = "  ".join(x for x in ((photo.exif.model or photo.exif.brand_display).upper(), photo.exif.focal_length.upper(), photo.exif.aperture.upper()) if x)
        if artist and ex_short:
            artist_line = f"{artist}   ·   {ex_short}"
        else:
            artist_line = artist or ex_short
    else:
        artist_line = artist

    f_song = _fit_text_width(p, _make_theme_font(_ui_cjk_font_family(), bar_h * 0.135, QFont.Weight.DemiBold, 106.0), song_title, pw * 0.84)
    f_art = _fit_text_width(p, _make_theme_font(mont, bar_h * 0.088, QFont.Weight.Medium, 108.0), artist_line, pw * 0.84)
    f_time = _make_theme_font(mont, bar_h * 0.072, QFont.Weight.Medium, 105.0)

    dxm, dym = _theme_slot_offset(config, "meta", layout)
    p.save()
    p.translate(dxm, dym)
    p.setFont(f_song)
    p.setPen(QColor("#F7F7FA"))
    p.drawText(QRectF(side, ui_y, pw * 0.86, bar_h * 0.17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, song_title)
    if artist_line:
        p.setFont(f_art)
        p.setPen(QColor(235, 235, 242, 185))
        p.drawText(QRectF(side, ui_y + bar_h * 0.165, pw * 0.86, bar_h * 0.13), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, artist_line)

    # Coral heart icon on right
    hs = max(6.0, bar_h * 0.065)
    hx = float(side + pw) - hs * 1.2
    hy = ui_y + bar_h * 0.14
    heart = QPainterPath()
    heart.moveTo(hx, hy + hs * 0.7)
    heart.cubicTo(hx - hs * 1.4, hy - hs * 0.2, hx - hs * 0.9, hy - hs * 1.15, hx, hy - hs * 0.35)
    heart.cubicTo(hx + hs * 0.9, hy - hs * 1.15, hx + hs * 1.4, hy - hs * 0.2, hx, hy + hs * 0.7)
    p.fillPath(heart, heart_col)
    p.restore()

    # Parse elapsed / total timecode (default "01:24 / 03:48")
    raw_tc = (th.frame_number or "01:24 / 03:48").strip()
    if "/" in raw_tc:
        t_left, t_right = (s.strip() for s in raw_tc.split("/", 1))
    else:
        t_left, t_right = raw_tc, "03:48"

    def _parse_sec(ts: str) -> float | None:
        m = re.match(r"(\d+):(\d+)", ts)
        return (int(m.group(1)) * 60 + int(m.group(2))) if m else None

    s1, s2 = _parse_sec(t_left), _parse_sec(t_right)
    prog = max(0.08, min(0.92, s1 / s2)) if (s1 is not None and s2 and s2 > 0) else 0.36

    # Progress bar (slot: progress)
    dxp, dyp = _theme_slot_offset(config, "progress", layout)
    p.save()
    p.translate(dxp, dyp)
    bar_y = ui_y + bar_h * 0.39
    pb_h = max(3.0, bar_h * 0.018)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 68))
    p.drawRoundedRect(QRectF(side, bar_y, pw, pb_h), pb_h * 0.5, pb_h * 0.5)
    p.setBrush(QColor("#F5F5F7"))
    p.drawRoundedRect(QRectF(side, bar_y, pw * prog, pb_h), pb_h * 0.5, pb_h * 0.5)
    knob_r = pb_h * 1.55
    p.drawEllipse(QPointF(side + pw * prog, bar_y + pb_h * 0.5), knob_r, knob_r)

    p.setFont(f_time)
    p.setPen(QColor(235, 235, 242, 175))
    p.drawText(QRectF(side, bar_y + pb_h * 2.2, pw * 0.4, bar_h * 0.11), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t_left)
    p.drawText(QRectF(side + pw * 0.6, bar_y + pb_h * 2.2, pw * 0.4, bar_h * 0.11), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, t_right)
    p.restore()

    # Centered transport controls (slot: controls)
    dxc, dyc = _theme_slot_offset(config, "controls", layout)
    p.save()
    p.translate(dxc, dyc)
    ctrl_y = ui_y + bar_h * 0.69
    cx = float(side) + pw * 0.5
    play_r = max(12.0, bar_h * 0.135)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#F7F7FA"))
    p.drawEllipse(QPointF(cx, ctrl_y), play_r, play_r)
    p.setBrush(QColor("#1A1C22"))
    bw = play_r * 0.22
    bh = play_r * 0.72
    p.drawRoundedRect(QRectF(cx - bw * 1.45, ctrl_y - bh * 0.5, bw, bh), 2.0, 2.0)
    p.drawRoundedRect(QRectF(cx + bw * 0.45, ctrl_y - bh * 0.5, bw, bh), 2.0, 2.0)

    btn_col = QColor(245, 245, 250, 225)
    p.setBrush(btn_col)
    off = play_r * 2.5
    ts = play_r * 0.42
    nxt = QPainterPath()
    nxt.moveTo(cx + off - ts * 0.6, ctrl_y - ts)
    nxt.lineTo(cx + off + ts * 0.8, ctrl_y)
    nxt.lineTo(cx + off - ts * 0.6, ctrl_y + ts)
    nxt.closeSubpath()
    p.fillPath(nxt, btn_col)
    p.drawRoundedRect(QRectF(cx + off + ts * 0.85, ctrl_y - ts, ts * 0.28, ts * 2), 1.5, 1.5)

    prv = QPainterPath()
    prv.moveTo(cx - off + ts * 0.6, ctrl_y - ts)
    prv.lineTo(cx - off - ts * 0.8, ctrl_y)
    prv.lineTo(cx - off + ts * 0.6, ctrl_y + ts)
    prv.closeSubpath()
    p.fillPath(prv, btn_col)
    p.drawRoundedRect(QRectF(cx - off - ts * 1.13, ctrl_y - ts, ts * 0.28, ts * 2), 1.5, 1.5)
    p.restore()

    p.end()
    return [(strip, 0, layout.top + ph)]


# ---------------------------------------------------------------------------
# 10. Vintage Postage Stamp with Perforated Teeth & Circular Postmark
# ---------------------------------------------------------------------------
def _render_postage_stamp_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, ch = layout.canvas_w, layout.canvas_h
    pw, ph = layout.photo_w, layout.photo_h
    left, right, top, bot = layout.left, layout.right, layout.top, layout.bottom
    short_side = float(min(pw, ph))
    if left < 16 or bot < 28:
        return []

    op = float(th.opacity)
    val_col = _qcolor_hex(th.accent_color, (140, 58, 43))
    outer_pad = min(left * 0.54, top * 0.56, short_side * 0.082)
    stamp_rect = QRectF(outer_pad, outer_pad, cw - outer_pad * 2, ch - outer_pad * 2)
    photo_rect = QRectF(left, top, pw, ph)
    stamp_bot = max(14.0, stamp_rect.bottom() - photo_rect.bottom())

    # Precompute perforated stamp path once
    tooth_r = max(3.5, short_side * 0.016)
    pitch = tooth_r * 3.1
    stamp_path = QPainterPath()
    stamp_path.addRect(stamp_rect)
    holes = QPainterPath()
    nx = max(6, int(round(stamp_rect.width() / pitch)))
    dx = stamp_rect.width() / nx
    for i in range(nx + 1):
        hx = stamp_rect.left() + i * dx
        holes.addEllipse(QPointF(hx, stamp_rect.top()), tooth_r, tooth_r)
        holes.addEllipse(QPointF(hx, stamp_rect.bottom()), tooth_r, tooth_r)
    ny = max(5, int(round(stamp_rect.height() / pitch)))
    dy = stamp_rect.height() / ny
    for j in range(1, ny):
        hy = stamp_rect.top() + j * dy
        holes.addEllipse(QPointF(stamp_rect.left(), hy), tooth_r, tooth_r)
        holes.addEllipse(QPointF(stamp_rect.right(), hy), tooth_r, tooth_r)
    perforated = stamp_path.subtracted(holes)

    title = (th.title or "CHINA POST   ·   YUNNAN").strip()
    sub = (th.subtitle or "").strip()
    if th.show_exif:
        ex_str = "  ".join(x for x in (photo.exif.model or photo.exif.brand_display, photo.exif.focal_length, photo.exif.aperture) if x)
        sub_line = f"{sub}  ·  {ex_str}" if (sub and ex_str) else (sub or ex_str)
    else:
        sub_line = sub
    denom = (th.frame_number or "80 FEN").strip()
    date_txt = photo.exif.date_taken or datetime.datetime.now().strftime("%Y.%m.%d")

    def _draw_all(p: QPainter) -> None:
        # Soft drop shadow under stamp
        p.save()
        sh_off = max(2.0, short_side * 0.005)
        p.translate(sh_off * 0.7, sh_off * 1.2)
        p.fillPath(perforated, QColor(45, 38, 28, 52))
        p.restore()

        # Cream stamp paper
        p.fillPath(perforated, QColor("#FAF7F0"))

        # Subtle inner hairline around photo
        p.setPen(QPen(QColor("#CFC6B4"), max(1.0, short_side * 0.0014)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(photo_rect.adjusted(-1, -1, 1, 1))

        # Stamp bottom typography (slot: title)
        by = photo_rect.bottom()
        dxt, dyt = _theme_slot_offset(config, "title", layout)
        p.save()
        p.translate(dxt, dyt)
        f_post = _fit_text_width(p, _make_theme_font(mont, stamp_bot * 0.25, QFont.Weight.Bold, 116.0), title, pw * 0.56)
        p.setFont(f_post)
        p.setPen(QColor("#2E2A25"))
        p.drawText(QRectF(photo_rect.left(), by + stamp_bot * 0.14, pw * 0.58, stamp_bot * 0.34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        if sub_line:
            f_sub = _fit_text_width(p, _make_theme_font(_serif_cjk_font_family(), stamp_bot * 0.21, QFont.Weight.DemiBold, 112.0), sub_line, pw * 0.56)
            p.setFont(f_sub)
            p.setPen(QColor("#6E665C"))
            p.drawText(QRectF(photo_rect.left(), by + stamp_bot * 0.48, pw * 0.58, stamp_bot * 0.32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub_line)
        p.restore()

        dxv, dyv = _theme_slot_offset(config, "value", layout)
        p.save()
        p.translate(dxv, dyv)
        f_val = _fit_text_width(p, _make_theme_font(mont, stamp_bot * 0.32, QFont.Weight.Bold, 106.0), denom, pw * 0.20)
        p.setFont(f_val)
        p.setPen(val_col)
        p.drawText(QRectF(photo_rect.left(), by + stamp_bot * 0.14, pw, stamp_bot * 0.64), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, denom)
        p.restore()

        # Vintage circular postmark + wavy cancel lines (slot: postmark)
        dxpm, dypm = _theme_slot_offset(config, "postmark", layout)
        p.save()
        p.translate(dxpm, dypm)
        p.setOpacity(p.opacity() * 0.62)
        pm_r = min(stamp_bot * 0.42, pw * 0.055)
        pm_cx = photo_rect.right() - max(pm_r * 4.5, pw * 0.24)
        pm_cy = by + stamp_bot * 0.48
        ink = QColor("#3A322A")
        p.setPen(QPen(ink, max(1.2, pm_r * 0.045)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(pm_cx, pm_cy), pm_r, pm_r)
        p.setPen(QPen(ink, max(0.8, pm_r * 0.025)))
        p.drawEllipse(QPointF(pm_cx, pm_cy), pm_r * 0.74, pm_r * 0.74)
        f_pm = _fit_text_width(p, _make_theme_font(mont, pm_r * 0.25, QFont.Weight.Bold, 104.0), date_txt, pm_r * 1.4)
        p.setFont(f_pm)
        p.setPen(ink)
        p.drawText(QRectF(pm_cx - pm_r, pm_cy - pm_r * 0.26, pm_r * 2, pm_r * 0.52), Qt.AlignmentFlag.AlignCenter, date_txt)

        p.setPen(QPen(ink, max(1.0, pm_r * 0.035)))
        seg_w = pm_r * 0.48
        amp = pm_r * 0.13
        for row in (-1.1, -0.35, 0.35, 1.1):
            wave = QPainterPath()
            wy = pm_cy + row * pm_r * 0.28
            wx0 = pm_cx + pm_r * 1.10
            wave.moveTo(wx0, wy)
            for k in range(1, 5):
                wave.quadTo(wx0 + (k - 0.5) * seg_w, wy + (amp if k % 2 else -amp), wx0 + k * seg_w, wy)
            p.drawPath(wave)
        p.restore()

    return _render_four_border_strips(layout, op, _draw_all)


# ---------------------------------------------------------------------------
# 11. Travel Boarding Pass Ticket
# ---------------------------------------------------------------------------
def _render_boarding_pass_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, ch = layout.canvas_w, layout.canvas_h
    pw, ph = layout.photo_w, layout.photo_h
    left, right, top, bot = layout.left, layout.right, layout.top, layout.bottom
    short_side = float(min(pw, ph))
    if left < 12 or bot < 48:
        return []

    op = float(th.opacity)
    ink = _qcolor_hex(th.accent_color, (27, 29, 34))
    outer = min(left * 0.59, top * 0.59, short_side * 0.064)
    pad_in = max(4.0, left - outer)
    card_rect = QRectF(outer, outer, cw - outer * 2, ch - outer * 2)
    tear_y = top + ph + pad_in * 0.72
    stub_h = max(32.0, card_rect.bottom() - tear_y)
    notch_r = max(6.0, short_side * 0.028)
    corner_r = max(6.0, short_side * 0.020)

    ticket = QPainterPath()
    ticket.addRoundedRect(card_rect, corner_r, corner_r)
    notches = QPainterPath()
    notches.addEllipse(QPointF(card_rect.left(), tear_y), notch_r, notch_r)
    notches.addEllipse(QPointF(card_rect.right(), tear_y), notch_r, notch_r)
    ticket = ticket.subtracted(notches)

    route = (th.title or "PEK  ✈  LJG").strip()
    header_lbl = (th.subtitle or "BOARDING PASS  ·  PHOTOGRAPHY LOG").strip()
    serial = (th.frame_number or "FC · 2026 · 1229 · 024A").strip()

    ex = photo.exif
    date_v = ex.date_taken or datetime.datetime.now().strftime("%Y.%m.%d")
    cam_v = (ex.model or ex.brand_display or "CAMERA").upper()
    opt_v = " · ".join(x for x in (ex.focal_length.upper(), ex.aperture.upper()) if x) or "—"
    exp_v = " · ".join(x for x in (ex.shutter.upper(), ex.iso.upper()) if x) or "—"

    def _draw_all(p: QPainter) -> None:
        p.save()
        p.translate(0, max(3.0, short_side * 0.01))
        p.fillPath(ticket, QColor(0, 0, 0, 95))
        p.restore()
        p.fillPath(ticket, QColor("#F6F3EB"))

        # Dashed perforation tear line
        dash_pen = QPen(QColor("#C8C0B0"), max(1.2, short_side * 0.0022), Qt.PenStyle.DashLine)
        dash_pen.setDashPattern([6, 5])
        p.setPen(dash_pen)
        p.drawLine(QPointF(card_rect.left() + notch_r + 10, tear_y), QPointF(card_rect.right() - notch_r - 10, tear_y))

        sy = tear_y + stub_h * 0.12
        sx = float(left)
        f_lbl = _make_theme_font(mont, max(7.0, stub_h * 0.085), QFont.Weight.DemiBold, 114.0)
        f_code = _fit_text_width(p, _make_theme_font(mont, stub_h * 0.27, QFont.Weight.Bold, 108.0), route, pw * 0.62)
        f_val_base = _make_theme_font(mont, max(8.0, stub_h * 0.12), QFont.Weight.DemiBold, 104.0)

        dxh, dyh = _theme_slot_offset(config, "header", layout)
        p.save()
        p.translate(dxh, dyh)
        p.setFont(_fit_text_width(p, f_lbl, header_lbl, pw * 0.66))
        p.setPen(QColor("#928B7E"))
        p.drawText(QRectF(sx, sy, pw * 0.66, stub_h * 0.13), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, header_lbl)

        p.setFont(f_code)
        p.setPen(ink)
        p.drawText(QRectF(sx, sy + stub_h * 0.13, pw * 0.64, stub_h * 0.34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, route)
        p.restore()

        if th.show_exif:
            dxg, dyg = _theme_slot_offset(config, "grid", layout)
            p.save()
            p.translate(dxg, dyg)
            meta_y = sy + stub_h * 0.52
            cols = [
                ("DATE", date_v, 0.16),
                ("CAMERA", cam_v, 0.16),
                ("OPTICS", opt_v, 0.17),
                ("EXPOSURE", exp_v, 0.21),
            ]
            cx = sx
            for k_lbl, val_txt, frac in cols:
                cw_col = pw * frac
                p.setFont(f_lbl)
                p.setPen(QColor("#928B7E"))
                p.drawText(QRectF(cx, meta_y, cw_col - 4, stub_h * 0.12), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, k_lbl)
                p.setFont(_fit_text_width(p, f_val_base, val_txt, cw_col - 6))
                p.setPen(QColor("#24262C"))
                p.drawText(QRectF(cx, meta_y + stub_h * 0.13, cw_col - 4, stub_h * 0.17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, val_txt)
                cx += cw_col
            p.restore()

        # Right procedural vector barcode (slot: barcode)
        dxb, dyb = _theme_slot_offset(config, "barcode", layout)
        p.save()
        p.translate(dxb, dyb)
        bc_w = pw * 0.25
        bc_h = stub_h * 0.48
        bc_rect = QRectF(sx + pw - bc_w, sy + stub_h * 0.12, bc_w, bc_h)
        _draw_barcode(p, bc_rect, f"{route}{serial}", ink)
        p.setFont(_fit_text_width(p, f_lbl, serial, bc_w))
        p.setPen(QColor("#6E685E"))
        p.drawText(QRectF(bc_rect.left(), bc_rect.bottom() + stub_h * 0.03, bc_w, stub_h * 0.14), Qt.AlignmentFlag.AlignCenter, serial)
        p.restore()

    return _render_four_border_strips(layout, op, _draw_all)


# ---------------------------------------------------------------------------
# 12. Vintage Newspaper Front Page
# ---------------------------------------------------------------------------
def _render_newspaper_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, pw, ph = layout.canvas_w, layout.photo_w, layout.photo_h
    top_h, bot_h, side = layout.top, layout.bottom, layout.left
    op = float(th.opacity)
    ink = _qcolor_hex(th.accent_color, (29, 27, 24))
    ink_soft = QColor(ink)
    ink_soft.setAlpha(175)
    serif = _serif_latin_font_family()

    strips: list[tuple[QImage, int, int]] = []
    masthead = (th.title or "THE DAILY CHRONICLE").strip()
    headline = (th.subtitle or "GOLDEN HOUR OVER THE ALPINE PEAK").strip()
    vol = (th.frame_number or "VOL. XXVI  ·  NO. 363").strip()
    date_txt = photo.exif.date_taken or datetime.datetime.now().strftime("%Y.%m.%d")

    if top_h >= 24:
        top_img = _new_transparent_qimage(cw, top_h)
        p = _make_painter(top_img, op)
        dxm, dym = _theme_slot_offset(config, "masthead", layout)
        p.save()
        p.translate(dxm, dym)
        f_mast = _fit_text_width(p, _make_theme_font(serif, top_h * 0.36, QFont.Weight.Bold, 110.0), masthead, pw)
        p.setFont(f_mast)
        p.setPen(ink)
        p.drawText(QRectF(side, top_h * 0.10, pw, top_h * 0.50), Qt.AlignmentFlag.AlignCenter, masthead)

        r1 = top_h * 0.64
        r2 = top_h * 0.87
        p.setPen(QPen(ink, max(1.8, top_h * 0.015)))
        p.drawLine(QPointF(side, r1), QPointF(side + pw, r1))
        p.setPen(QPen(ink, max(0.8, top_h * 0.006)))
        gap_r = max(3.0, top_h * 0.025)
        p.drawLine(QPointF(side, r1 + gap_r), QPointF(side + pw, r1 + gap_r))
        p.drawLine(QPointF(side, r2), QPointF(side + pw, r2))

        f_meta = _make_theme_font(mont, max(7.0, top_h * 0.095), QFont.Weight.DemiBold, 110.0)
        p.setFont(_fit_text_width(p, f_meta, vol, pw * 0.34))
        p.setPen(ink_soft)
        p.drawText(QRectF(side, r1 + gap_r, pw * 0.34, r2 - r1 - gap_r), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, vol)
        mid_ed = f"EDITION  ·  {date_txt}"
        p.setFont(_fit_text_width(p, f_meta, mid_ed, pw * 0.36))
        p.drawText(QRectF(side, r1 + gap_r, pw, r2 - r1 - gap_r), Qt.AlignmentFlag.AlignCenter, mid_ed)
        p.setFont(f_meta)
        p.drawText(QRectF(side + pw * 0.68, r1 + gap_r, pw * 0.32, r2 - r1 - gap_r), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "SPECIAL ISSUE")
        p.restore()
        p.end()
        strips.append((top_img, 0, 0))

    if bot_h >= 24:
        bot_img = _new_transparent_qimage(cw, bot_h)
        p = _make_painter(bot_img, op)
        dxh, dyh = _theme_slot_offset(config, "headline", layout)
        p.save()
        p.translate(dxh, dyh)
        by = bot_h * 0.10
        f_head = _fit_text_width(p, _make_theme_font(serif, bot_h * 0.24, QFont.Weight.Bold, 104.0), headline, pw)
        p.setFont(f_head)
        p.setPen(ink)
        p.drawText(QRectF(side, by, pw, bot_h * 0.32), Qt.AlignmentFlag.AlignCenter, headline)

        p.setPen(QPen(QColor("#8C8273"), max(1.0, bot_h * 0.006)))
        p.drawLine(QPointF(side + pw * 0.18, by + bot_h * 0.38), QPointF(side + pw * 0.82, by + bot_h * 0.38))

        if th.show_exif:
            ex_line = _build_full_exif_line(photo, sep="   ·   ")
            credit = f"PHOTOGRAPHED BY {ex_line}" if ex_line else f"ARCHIVE EDITION  ·  {date_txt}"
            f_ex = _fit_text_width(p, _make_theme_font(mont, max(7.0, bot_h * 0.10), QFont.Weight.Medium, 110.0), credit, pw)
            p.setFont(f_ex)
            p.setPen(ink_soft)
            p.drawText(QRectF(side, by + bot_h * 0.48, pw, bot_h * 0.28), Qt.AlignmentFlag.AlignCenter, credit)
        p.restore()
        p.end()
        strips.append((bot_img, 0, top_h + ph))

    return strips


# ---------------------------------------------------------------------------
# 13. Fashion Magazine Cover (KINFOLK Minimalist Editorial)
# ---------------------------------------------------------------------------
def _render_magazine_strips(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    mont: str,
) -> list[tuple[QImage, int, int]]:
    th = config.theme
    cw, pw, ph = layout.canvas_w, layout.photo_w, layout.photo_h
    top_h, bot_h, side = layout.top, layout.bottom, layout.left
    op = float(th.opacity)
    ink = _qcolor_hex(th.accent_color, (20, 20, 20))
    serif = _serif_latin_font_family()

    strips: list[tuple[QImage, int, int]] = []
    mag_title = (th.title or "KINFOLK").strip()
    teaser = (th.subtitle or "The Quiet Light of Alpine Winters").strip()
    issue = (th.frame_number or "ISSUE 09   /   WINTER 2026").strip()

    if top_h >= 24:
        top_img = _new_transparent_qimage(cw, top_h)
        p = _make_painter(top_img, op)
        dxm, dym = _theme_slot_offset(config, "masthead", layout)
        p.save()
        p.translate(dxm, dym)
        f_sm = _make_theme_font(mont, max(7.0, top_h * 0.092), QFont.Weight.Medium, 120.0)
        p.setFont(_fit_text_width(p, f_sm, issue, pw * 0.55))
        p.setPen(QColor("#7A7874"))
        p.drawText(QRectF(side, top_h * 0.12, pw * 0.58, top_h * 0.18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, issue)
        p.setFont(f_sm)
        p.drawText(QRectF(side + pw * 0.55, top_h * 0.12, pw * 0.45, top_h * 0.18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "SPECIAL VISUAL EDITION")

        f_mag = _fit_text_width(p, _make_theme_font(serif, top_h * 0.44, QFont.Weight.Normal, 155.0), mag_title, pw)
        p.setFont(f_mag)
        p.setPen(ink)
        p.drawText(QRectF(side, top_h * 0.30, pw, top_h * 0.58), Qt.AlignmentFlag.AlignCenter, mag_title)
        p.restore()
        p.end()
        strips.append((top_img, 0, 0))

    if bot_h >= 24:
        bot_img = _new_transparent_qimage(cw, bot_h)
        p = _make_painter(bot_img, op)
        bc_w = pw * 0.17
        left_w = max(50.0, pw - bc_w - pw * 0.04)

        dxc, dyc = _theme_slot_offset(config, "caption", layout)
        p.save()
        p.translate(dxc, dyc)
        f_lead = _fit_text_width(p, _make_theme_font(serif, bot_h * 0.195, QFont.Weight.Normal, 106.0), teaser, left_w)
        p.setFont(f_lead)
        p.setPen(ink)
        p.drawText(QRectF(side, bot_h * 0.20, left_w, bot_h * 0.30), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, teaser)

        if th.show_exif:
            ex_short = "   ·   ".join(x for x in ("A VISUAL ESSAY", (photo.exif.model or photo.exif.brand_display).upper(), photo.exif.focal_length.upper(), photo.exif.aperture.upper()) if x)
            f_sub = _fit_text_width(p, _make_theme_font(mont, max(7.0, bot_h * 0.105), QFont.Weight.Medium, 114.0), ex_short, left_w)
            p.setFont(f_sub)
            p.setPen(QColor("#787570"))
            p.drawText(QRectF(side, bot_h * 0.52, left_w, bot_h * 0.22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, ex_short)
        p.restore()

        dxb, dyb = _theme_slot_offset(config, "barcode", layout)
        p.save()
        p.translate(dxb, dyb)
        bc_h = bot_h * 0.38
        bc_rect = QRectF(side + pw - bc_w, bot_h * 0.20, bc_w, bc_h)
        _draw_barcode(p, bc_rect, f"{mag_title}{issue}", ink)
        issn = f"ISSN {(photo.exif.date_taken or '2026.12').replace('.', '-')}"
        f_issn = _fit_text_width(p, _make_theme_font(mont, max(6.5, bot_h * 0.085), QFont.Weight.Medium, 108.0), issn, bc_w)
        p.setFont(f_issn)
        p.setPen(QColor("#605E5A"))
        p.drawText(QRectF(bc_rect.left(), bc_rect.bottom() + bot_h * 0.03, bc_w, bot_h * 0.16), Qt.AlignmentFlag.AlignCenter, issn)
        p.restore()
        p.end()
        strips.append((bot_img, 0, top_h + ph))

    return strips


def render_theme_qimage_stamps(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
    png_loader,
) -> list[tuple[QImage, int, int]]:
    """Render tight QImage stamps for the active theme style (empty when style == 'none')."""
    style = getattr(config.theme, "style", "none")
    if not style or style == "none":
        return []

    mont = font_manager.get_default_exif_font()
    if style == "natgeo":
        return _render_natgeo_strips(photo, layout, config, mont)
    if style == "film35mm":
        return _render_film35mm_strips(photo, layout, config, mont)
    if style == "cinema":
        return _render_cinema_strips(photo, layout, config, mont)
    if style == "museum":
        return _render_museum_strips(photo, layout, config, font_manager, mont, png_loader)
    if style == "quartz":
        res = _render_quartz_pil_stamp(photo, layout, config)
        if res is None:
            return []
        pil_img, x, y = res
        return [(_pil_rgba_to_qimage(pil_img), x, y)]
    if style == "viewfinder":
        return _render_viewfinder_strips(photo, layout, config, mont)
    if style == "pantone":
        return _render_pantone_strips(photo, layout, config, mont)
    if style == "chinese_scroll":
        return _render_chinese_scroll_strips(photo, layout, config, font_manager)
    if style == "music_player":
        return _render_music_player_strips(photo, layout, config, mont)
    if style == "postage_stamp":
        return _render_postage_stamp_strips(photo, layout, config, mont)
    if style == "boarding_pass":
        return _render_boarding_pass_strips(photo, layout, config, mont)
    if style == "newspaper":
        return _render_newspaper_strips(photo, layout, config, mont)
    if style == "magazine":
        return _render_magazine_strips(photo, layout, config, mont)
    if style == "ai_custom":
        from framecraft.core.blueprint_renderer import render_ai_blueprint_qimage_stamps

        return render_ai_blueprint_qimage_stamps(photo, layout, config, font_manager, png_loader)
    return []


def render_theme_pil_stamps(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
    png_loader,
) -> list[tuple[Image.Image, int, int]]:
    """Render tight PIL RGBA stamps for full-resolution 8-bit/16-bit export."""
    style = getattr(config.theme, "style", "none")
    if not style or style == "none":
        return []
    if style == "quartz":
        res = _render_quartz_pil_stamp(photo, layout, config)
        return [res] if res is not None else []
    q_stamps = render_theme_qimage_stamps(photo, layout, config, font_manager, png_loader)
    return [(_qimage_to_pil_rgba(qimg), x, y) for qimg, x, y in q_stamps]


def compute_theme_interactive_elements(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
) -> list[CanvasElement]:
    """Return clickable/draggable CanvasElements for all 13 built-in distinctive theme presets."""
    th = config.theme
    style = getattr(th, "style", "none")
    if not style or style in ("none", "ai_custom"):
        return []

    cw, ch = float(layout.canvas_w), float(layout.canvas_h)
    pw, ph = float(layout.photo_w), float(layout.photo_h)
    left, right, top, bot = float(layout.left), float(layout.right), float(layout.top), float(layout.bottom)
    short_side = float(max(1, min(layout.photo_w, layout.photo_h)))
    side = float(max(layout.left, int(round(short_side * 0.04))))

    r_top = QRectF(left, 0.0, pw, top)
    r_bot = QRectF(left, top + ph, pw, bot)
    r_right = QRectF(left + pw, top, right, ph)
    r_photo = QRectF(left, top, pw, ph)
    r_canvas = QRectF(0.0, 0.0, cw, ch)

    out: list[CanvasElement] = []

    def _add(slot: str, label: str, base_rect: QRectF, region: str, reg_rect: QRectF) -> None:
        if base_rect.width() < 4.0 or base_rect.height() < 4.0:
            return
        dx, dy = _theme_slot_offset(config, slot, layout)
        out.append(
            CanvasElement(
                element_id=f"theme:{style}:{slot}",
                label=label,
                kind="theme",
                rect=base_rect.translated(dx, dy),
                region=region,
                region_rect=reg_rect,
                movable=True,
                z_index=len(out),
            )
        )

    by_bot = top + ph

    if style == "natgeo" and bot >= 16:
        mid_y = bot * 0.52
        badge_h = max(14.0, min(bot * 0.48, pw * 0.085))
        by = by_bot + mid_y - badge_h * 0.5
        _add("brand", "国家地理刊头", QRectF(side, by, min(pw * 0.44, badge_h * 5.2), badge_h), "frame_bottom", r_bot)
        meta_w = min(pw * 0.46, max(120.0, pw * 0.34))
        _add("meta", "地点与参数", QRectF(side + pw - meta_w, by, meta_w, badge_h), "frame_bottom", r_bot)

    elif style == "film35mm":
        if top >= 18:
            hole_h = top * 0.42
            hole_y = top * 0.14
            ty = hole_y + hole_h + top * 0.05
            th_h = max(10.0, top - ty - top * 0.04)
            pad_x = max(8.0, left + pw * 0.008)
            _add("top_left", "胶片型号", QRectF(pad_x, ty, pw * 0.30, th_h), "frame_top", r_top)
            _add("top_center", "胶片帧号", QRectF(left + pw * 0.40, ty, pw * 0.20, th_h), "frame_top", r_top)
            _add("top_right", "片边代码", QRectF(left + pw * 0.72, ty, pw * 0.28 - (pad_x - left), th_h), "frame_top", r_top)
        if bot >= 18 and th.show_exif:
            hole_h = bot * 0.42
            hole_y = bot - bot * 0.14 - hole_h
            ty = by_bot + bot * 0.04
            th_h = max(10.0, hole_y - bot * 0.08)
            _add("bottom_meta", "底部参数", QRectF(left + pw * 0.24, ty, pw * 0.52, th_h), "frame_bottom", r_bot)

    elif style == "cinema":
        pad_x = max(14.0, cw * 0.036)
        if top >= 16 and th.show_exif:
            _add("rec", "录制时间码", QRectF(pad_x, top * 0.26, cw * 0.26, top * 0.48), "frame_top", r_top)
            _add("top_exif", "镜头参数", QRectF(cw * 0.62, top * 0.26, cw * 0.38 - pad_x, top * 0.48), "frame_top", r_top)
        if bot >= 16:
            cn = (th.title or "").strip()
            en = (th.subtitle or "").strip()
            if cn:
                _add("sub_zh", "中文主字幕", QRectF(cw * 0.18, by_bot + bot * 0.14, cw * 0.64, bot * 0.40), "frame_bottom", r_bot)
            if en:
                _add("sub_en", "英文副字幕", QRectF(cw * 0.18, by_bot + bot * 0.56, cw * 0.64, bot * 0.28), "frame_bottom", r_bot)

    elif style == "museum" and bot >= 24:
        m_side = float(max(layout.left, int(round(short_side * 0.05))))
        cy = by_bot + bot * 0.50
        _add("left", "藏品标题与签名", QRectF(m_side, cy - bot * 0.28, pw * 0.45, bot * 0.56), "frame_bottom", r_bot)
        if th.show_exif:
            _add("right", "藏品参数信息", QRectF(m_side + pw * 0.55, cy - bot * 0.26, pw * 0.45, bot * 0.52), "frame_bottom", r_bot)

    elif style == "quartz":
        text = _format_quartz_date_text(photo, th.subtitle or th.title)
        if text:
            dh = max(14.0, short_side * 0.046)
            dw = dh * 0.54
            total_w = sum((dw * 0.52 if c == " " else (dw * 0.56 if c in ("'", ".") else dw * 1.32)) for c in text) + dw * 0.16
            if th.quartz_on_photo or bot < dh * 1.35:
                qx = left + pw - short_side * 0.068 - total_w
                qy = top + ph - short_side * 0.058 - dh
                _add("date", "发光日期戳", QRectF(qx, qy, total_w, dh), "photo", r_photo)
            else:
                qx = left + pw - total_w
                qy = by_bot + (bot - dh) * 0.5
                _add("date", "发光日期戳", QRectF(qx, qy, total_w, dh), "frame_bottom", r_bot)

    elif style == "viewfinder":
        if top >= 14:
            _add("top_left", "左上取景标识", QRectF(left, top * 0.24, pw * 0.36, top * 0.52), "frame_top", r_top)
            if th.show_exif:
                _add("top_right", "右上机型焦段", QRectF(left + pw * 0.64, top * 0.24, pw * 0.36, top * 0.52), "frame_top", r_top)
        if bot >= 20:
            _add("bottom_left", "曝光三要素", QRectF(left, by_bot + bot * 0.22, pw * 0.42, bot * 0.56), "frame_bottom", r_bot)
            meter_w = min(pw * 0.32, short_side * 0.36)
            _add("bottom_right", "曝光标尺", QRectF(left + pw - meter_w, by_bot + bot * 0.14, meter_w, bot * 0.72), "frame_bottom", r_bot)

    elif style == "pantone" and bot >= 28:
        card_h = min(bot * 0.64, pw * 0.16)
        card_w = card_h * 0.74
        gap = card_w * 0.16
        total_cards_w = min(pw * 0.56, card_w * 5 + gap * 4)
        if card_w * 5 + gap * 4 > pw * 0.56:
            card_h *= (pw * 0.56) / max(1.0, card_w * 5 + gap * 4)
        cy = by_bot + (bot - card_h) * 0.50
        _add("swatches", "潘通五色色卡", QRectF(side, cy, total_cards_w, card_h), "frame_bottom", r_bot)
        rx = side + total_cards_w + max(12.0, pw * 0.02)
        rw = max(40.0, side + pw - rx)
        _add("meta", "色卡标题与参数", QRectF(rx, cy, rw, card_h), "frame_bottom", r_bot)

    elif style == "chinese_scroll" and right >= 24:
        outer_pad = max(6.0, min(left, top) * 0.36)
        inner_gap = max(3.0, min(left, top) * 0.08)
        right_usable = max(20.0, right - outer_pad - inner_gap * 2)
        col1_x = left + pw + right_usable * 0.62
        col2_x = left + pw + right_usable * 0.28
        title_text = (th.title or "雪岭映碧湖").strip()
        sub_text = (th.subtitle or "").strip()
        seal_text = (th.frame_number or "晚来榕印").strip()
        if title_text:
            chars1 = [c for c in title_text if c.strip()]
            px1 = min(ph * 0.068, right_usable * 0.34, (ph * 0.68) / max(1, len(chars1)))
            h1 = max(24.0, px1 * 1.12 * len(chars1))
            _add("title", "竖排毛笔题字", QRectF(col1_x - px1 * 0.65, top + ph * 0.11, px1 * 1.3, h1), "frame_right", r_right)
        y2 = top + ph * 0.25
        if sub_text:
            px2 = min(ph * 0.038, right_usable * 0.20, (ph * 0.50) / max(1, len(sub_text)))
            h2 = max(20.0, px2 * 1.16 * len(sub_text))
            _add("subtitle", "竖排落款", QRectF(col2_x - px2 * 0.65, y2, px2 * 1.3, h2), "frame_right", r_right)
            y2 += h2
        if seal_text:
            seal_sz = min(ph * 0.066, right_usable * 0.30)
            sy = min(top + ph - seal_sz - ph * 0.04, y2 + ph * 0.025)
            _add("seal", "朱砂篆印", QRectF(col2_x - seal_sz * 0.5, sy, seal_sz, seal_sz), "frame_right", r_right)

    elif style == "music_player" and bot >= 40:
        ui_y = by_bot + bot * 0.13
        _add("meta", "歌名与作者", QRectF(left, ui_y, pw, bot * 0.30), "frame_bottom", r_bot)
        _add("progress", "播放进度条", QRectF(left, ui_y + bot * 0.36, pw, bot * 0.18), "frame_bottom", r_bot)
        play_r = max(12.0, bot * 0.135)
        ctrl_w = play_r * 7.2
        _add("controls", "播控按钮组", QRectF(left + pw * 0.5 - ctrl_w * 0.5, ui_y + bot * 0.69 - play_r, ctrl_w, play_r * 2.0), "frame_bottom", r_bot)

    elif style == "postage_stamp" and left >= 16 and bot >= 28:
        outer_pad = min(left * 0.54, top * 0.56, short_side * 0.082)
        stamp_bot = max(14.0, (ch - outer_pad) - by_bot)
        _add("title", "邮票抬头与副标", QRectF(left, by_bot + stamp_bot * 0.12, pw * 0.54, stamp_bot * 0.70), "frame_bottom", r_bot)
        pm_r = min(stamp_bot * 0.42, pw * 0.055)
        pm_cx = left + pw - max(pm_r * 4.5, pw * 0.24)
        pm_cy = by_bot + stamp_bot * 0.48
        _add("postmark", "圆形波浪邮戳", QRectF(pm_cx - pm_r, pm_cy - pm_r, pm_r * 4.0, pm_r * 2.0), "frame_bottom", r_bot)
        _add("value", "邮票面值", QRectF(left + pw * 0.80, by_bot + stamp_bot * 0.14, pw * 0.20, stamp_bot * 0.64), "frame_bottom", r_bot)

    elif style == "boarding_pass" and left >= 12 and bot >= 48:
        outer = min(left * 0.59, top * 0.59, short_side * 0.064)
        pad_in = max(4.0, left - outer)
        tear_y = by_bot + pad_in * 0.72
        stub_h = max(32.0, (ch - outer) - tear_y)
        sy = tear_y + stub_h * 0.12
        _add("header", "航线与票眉", QRectF(left, sy, pw * 0.64, stub_h * 0.46), "frame_bottom", r_bot)
        if th.show_exif:
            _add("grid", "登机参数栏", QRectF(left, sy + stub_h * 0.50, pw * 0.70, stub_h * 0.34), "frame_bottom", r_bot)
        bc_w = pw * 0.25
        _add("barcode", "票根条形码", QRectF(left + pw - bc_w, sy + stub_h * 0.10, bc_w, stub_h * 0.68), "frame_bottom", r_bot)

    elif style == "newspaper":
        if top >= 24:
            _add("masthead", "报纸报头与刊号", QRectF(left, top * 0.10, pw, top * 0.80), "frame_top", r_top)
        if bot >= 24:
            _add("headline", "新闻标题与署名", QRectF(left, by_bot + bot * 0.10, pw, bot * 0.70), "frame_bottom", r_bot)

    elif style == "magazine":
        if top >= 24:
            _add("masthead", "杂志刊头与刊期", QRectF(left, top * 0.12, pw, top * 0.78), "frame_top", r_top)
        if bot >= 24:
            bc_w = pw * 0.17
            left_w = max(50.0, pw - bc_w - pw * 0.04)
            _add("caption", "专题导语与参数", QRectF(left, by_bot + bot * 0.18, left_w, bot * 0.58), "frame_bottom", r_bot)
            _add("barcode", "ISSN 条形码", QRectF(left + pw - bc_w, by_bot + bot * 0.18, bc_w, bot * 0.60), "frame_bottom", r_bot)

    return out
