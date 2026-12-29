"""Distinctive editorial/film/museum/HUD theme watermark stamp renderer (tight strips for 120-FPS & 50MP+ export)."""

from __future__ import annotations

import datetime
import math
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from framecraft.core.color_mgmt import parse_hex_color
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import FrameLayout
from framecraft.models.config import AppConfig
from framecraft.models.photo_item import PhotoItem


def _ui_cjk_font_family() -> str:
    return "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"


def _serif_cjk_font_family() -> str:
    return "Songti SC" if sys.platform == "darwin" else "SimSun"


def _make_theme_font(
    family: str,
    pixel_size: float,
    weight: QFont.Weight = QFont.Weight.Normal,
    letter_spacing_pct: float = 100.0,
) -> QFont:
    font = QFont(family)
    font.setPixelSize(max(7, int(round(pixel_size))))
    font.setWeight(weight)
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

    # Classic upright rectangular border emblem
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

    # Right side: location/subtitle + EXIF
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
        p.setFont(f_edge)
        p.setPen(amber)
        p.drawText(QRectF(pad_x, text_y, pw * 0.42, text_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, stock)
        p.setFont(f_mid)
        p.drawText(QRectF(side, text_y, pw, text_h), Qt.AlignmentFlag.AlignCenter, f"◀  {frame_no}  ▶")
        if code:
            p.setFont(f_sm)
            p.setPen(amber_soft)
            p.drawText(QRectF(side, text_y, pw - (pad_x - side), text_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, code)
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
                f_ex = _fit_text_width(p, _make_theme_font(mont, bot_h * 0.165, QFont.Weight.Medium, 114.0), exif_line, pw * 0.68)
                p.setFont(f_ex)
                p.setPen(amber_soft)
                p.drawText(QRectF(side, text_y, pw, text_h), Qt.AlignmentFlag.AlignCenter, exif_line)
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
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#D9423A"))
        p.drawEllipse(QPointF(pad_x + dot_r, top_h * 0.51), dot_r, dot_r)

        p.setFont(f_top)
        p.setPen(QColor(186, 184, 180, 180))
        p.drawText(QRectF(pad_x + dot_r * 3.2, 0, cw * 0.45, top_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"REC   {tc}")

        model, specs = _build_compact_exif_parts(photo)
        right_parts = [x for x in (model, photo.exif.focal_length.upper(), photo.exif.aperture.upper(), "24FPS") if x]
        right_txt = "   ·   ".join(right_parts)
        f_r = _fit_text_width(p, f_top, right_txt, cw * 0.48)
        p.setFont(f_r)
        p.drawText(QRectF(cw * 0.48, 0, cw * 0.52 - pad_x, top_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_txt)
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
            p.setFont(f_cn)
            p.setPen(sub_col)
            p.drawText(QRectF(pad_x, bot_h * 0.15, avail, bot_h * 0.42), Qt.AlignmentFlag.AlignCenter, cn)
            p.setFont(f_en)
            p.setPen(sub_en_col)
            p.drawText(QRectF(pad_x, bot_h * 0.56, avail, bot_h * 0.28), Qt.AlignmentFlag.AlignCenter, en)
        elif cn or en:
            txt = cn or en
            fam = _ui_cjk_font_family() if cn else mont
            f_one = _fit_text_width(p, _make_theme_font(fam, bot_h * 0.28, QFont.Weight.Normal, 116.0), txt, avail)
            p.setFont(f_one)
            p.setPen(sub_col)
            p.drawText(QRectF(pad_x, 0, avail, bot_h), Qt.AlignmentFlag.AlignCenter, txt)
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

    # Left: Catalog No + vertical divider + Title + Signature (text or user PNG!)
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

    # Right: Museum catalog EXIF
    if th.show_exif:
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
    return stamp, x, y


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
        p.setFont(_fit_text_width(p, f_top, left_tag, pw * 0.48))
        p.setPen(QColor("#8E94A0"))
        p.drawText(QRectF(side, 0, pw * 0.5, top_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, left_tag)

        if th.show_exif:
            ex = photo.exif
            right_parts = [x for x in ((ex.model or ex.brand_display).upper(), ex.focal_length.upper()) if x]
            right_txt = "   ·   ".join(right_parts)
            if right_txt:
                p.setFont(_fit_text_width(p, f_top, right_txt, pw * 0.48))
                p.drawText(QRectF(side + pw * 0.5, 0, pw * 0.5, top_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_txt)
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

        # Exposure meter scale (-2 .. 0 .. +2) on right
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
