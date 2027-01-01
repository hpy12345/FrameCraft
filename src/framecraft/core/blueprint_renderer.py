"""Declarative parametric AI Blueprint renderer (120-FPS Qt preview + 8-bit/16-bit lossless export)."""

from __future__ import annotations

from collections import OrderedDict
import datetime
import hashlib
import math
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer

from framecraft.core.canvas_elements import CanvasElement
from framecraft.core.color_mgmt import parse_hex_color
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import FrameLayout
from framecraft.core.logo_manager import resolve_brand_logo
from framecraft.models.ai_blueprint import sanitize_blueprint
from framecraft.models.config import AppConfig
from framecraft.models.photo_item import PhotoItem

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_INLINE_SVG_CACHE: OrderedDict[str, QSvgRenderer] = OrderedDict()
_MAX_INLINE_SVG_CACHE = 48


def _get_inline_svg_renderer(svg_code: str) -> QSvgRenderer | None:
    key = hashlib.sha1(svg_code.encode("utf-8", errors="ignore")).hexdigest()
    cached = _INLINE_SVG_CACHE.get(key)
    if cached is not None and cached.isValid():
        _INLINE_SVG_CACHE.move_to_end(key)
        return cached
    renderer = QSvgRenderer(QByteArray(svg_code.encode("utf-8", errors="ignore")))
    if not renderer.isValid():
        return None
    _INLINE_SVG_CACHE[key] = renderer
    while len(_INLINE_SVG_CACHE) > _MAX_INLINE_SVG_CACHE:
        _INLINE_SVG_CACHE.popitem(last=False)
    return renderer


def resolve_blueprint_text(template: str, photo: PhotoItem, config: AppConfig) -> str:
    """Resolve dynamic EXIF/Signature placeholders and clean up any dangling separators."""
    if not template:
        return ""
    ex = photo.exif
    specs = "   ".join(p for p in (ex.focal_length, ex.aperture, ex.shutter, ex.iso) if p)
    model = (ex.model or ex.brand_display or "").strip()
    full_exif = "  ·  ".join(p for p in (model, specs) if p)
    date_val = (ex.date_taken or "").strip()

    mapping = {
        "model": model,
        "brand": (ex.brand_display or "").strip(),
        "lens": (ex.lens or "").strip(),
        "focal": (ex.focal_length or "").strip(),
        "aperture": (ex.aperture or "").strip(),
        "shutter": (ex.shutter or "").strip(),
        "iso": (ex.iso or "").strip(),
        "date": date_val,
        "exif": specs,
        "exif_full": full_exif,
        "signature": (config.signature.text or "").strip(),
        "filename": photo.path.stem,
    }

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        return mapping.get(key, match.group(0))

    result = _PLACEHOLDER_RE.sub(_sub, template)
    # Clean dangling separators caused by missing EXIF fields
    result = re.sub(r"(?:\s*[·|\/]\s*){2,}", "  ·  ", result)
    result = re.sub(r"^\s*[·|\/]\s*", "", result)
    result = re.sub(r"\s*[·|\/]\s*$", "", result)
    return result.strip()


def _qcolor(hex_str: str, fallback: tuple[int, int, int] = (26, 26, 26), alpha: float = 1.0) -> QColor:
    r, g, b = parse_hex_color(hex_str, fallback)
    c = QColor(r, g, b)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def _region_rect(region: str, layout: FrameLayout) -> QRectF:
    pw, ph = float(layout.photo_w), float(layout.photo_h)
    pl, pr, pt, pb = float(layout.left), float(layout.right), float(layout.top), float(layout.bottom)
    if region == "frame_top":
        return QRectF(pl, 0.0, pw, pt)
    if region == "frame_bottom":
        return QRectF(pl, pt + ph, pw, pb)
    if region == "frame_left":
        return QRectF(0.0, pt, pl, ph)
    if region == "frame_right":
        return QRectF(pl + pw, pt, pr, ph)
    if region == "photo":
        return QRectF(pl, pt, pw, ph)
    return QRectF(0.0, 0.0, float(layout.canvas_w), float(layout.canvas_h))


def _resolve_font_family(font_style: str, config: AppConfig, font_manager: FontManager) -> str:
    from framecraft.core.theme_renderer import (
        _serif_cjk_font_family,
        _serif_latin_font_family,
        _ui_cjk_font_family,
    )

    if font_style == "serif":
        return _serif_latin_font_family()
    if font_style == "cjk":
        return _ui_cjk_font_family()
    if font_style == "serif_cjk":
        return _serif_cjk_font_family()
    if font_style == "calligraphy":
        return config.signature.font_family or font_manager.get_default_signature_font()
    return config.exif.font_family or font_manager.get_default_exif_font()


def _draw_border_decoration(p: QPainter, bp: dict[str, Any], layout: FrameLayout) -> None:
    deco = bp.get("border_decoration", "none")
    if deco == "none":
        return
    cw, ch = float(layout.canvas_w), float(layout.canvas_h)
    pw, ph = float(layout.photo_w), float(layout.photo_h)
    left, top = float(layout.left), float(layout.top)
    short_side = float(max(1, min(layout.photo_w, layout.photo_h)))
    deco_col = _qcolor(bp.get("decoration_color", "#C2B49A"), (194, 180, 154))
    card_col = _qcolor(bp.get("card_color", "#FAF7F0"), (250, 247, 240))

    if deco == "double_line":
        outer_pad = max(6.0, min(left, top) * 0.36)
        lw = max(1.2, short_side * 0.0018)
        ig = max(3.0, min(left, top) * 0.08)
        p.setPen(QPen(deco_col, lw))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(outer_pad, outer_pad, cw - outer_pad * 2, ch - outer_pad * 2))
        c2 = QColor(deco_col)
        c2.setAlpha(155)
        p.setPen(QPen(c2, max(1.0, lw * 0.65)))
        p.drawRect(QRectF(outer_pad + ig, outer_pad + ig, cw - (outer_pad + ig) * 2, ch - (outer_pad + ig) * 2))
        p.setPen(QPen(deco_col, lw))
        p.drawRect(QRectF(left - ig, top - ig, pw + ig * 2, ph + ig * 2))
        return

    if deco == "postage_stamp":
        outer_pad = min(left * 0.54, top * 0.56, short_side * 0.082)
        if outer_pad < 4.0:
            return
        stamp_rect = QRectF(outer_pad, outer_pad, cw - outer_pad * 2, ch - outer_pad * 2)
        tooth_r = max(3.5, short_side * 0.016)
        pitch = tooth_r * 3.1
        sp = QPainterPath()
        sp.addRect(stamp_rect)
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
        perf = sp.subtracted(holes)
        p.save()
        sh = max(2.0, short_side * 0.005)
        p.translate(sh * 0.7, sh * 1.2)
        p.fillPath(perf, QColor(45, 38, 28, 52))
        p.restore()
        p.fillPath(perf, card_col)
        return

    if deco == "ticket_card":
        outer = min(left * 0.58, top * 0.58, short_side * 0.064)
        if outer < 4.0:
            return
        pad_in = max(4.0, left - outer)
        card_rect = QRectF(outer, outer, cw - outer * 2, ch - outer * 2)
        tear_y = top + ph + pad_in * 0.72
        notch_r = max(6.0, short_side * 0.028)
        corner_r = max(6.0, short_side * 0.020)
        ticket = QPainterPath()
        ticket.addRoundedRect(card_rect, corner_r, corner_r)
        notches = QPainterPath()
        notches.addEllipse(QPointF(card_rect.left(), tear_y), notch_r, notch_r)
        notches.addEllipse(QPointF(card_rect.right(), tear_y), notch_r, notch_r)
        ticket = ticket.subtracted(notches)
        p.save()
        p.translate(0, max(3.0, short_side * 0.01))
        p.fillPath(ticket, QColor(0, 0, 0, 95))
        p.restore()
        p.fillPath(ticket, card_col)
        dash_pen = QPen(deco_col, max(1.2, short_side * 0.0022), Qt.PenStyle.DashLine)
        dash_pen.setDashPattern([6, 5])
        p.setPen(dash_pen)
        p.drawLine(QPointF(card_rect.left() + notch_r + 10, tear_y), QPointF(card_rect.right() - notch_r - 10, tear_y))


def _draw_element(
    p: QPainter,
    el: dict[str, Any],
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
    png_loader,
    g_scale: float,
    g_ox: float,
    g_oy: float,
) -> None:
    from framecraft.core.renderer import _get_cached_svg_renderer, _render_png_qimage, _render_svg_qimage, is_frame_dark
    from framecraft.core.theme_renderer import (
        _draw_barcode,
        _extract_photo_palette,
        _fit_text_width,
        _make_theme_font,
        _serif_cjk_font_family,
    )

    if not el.get("enabled", True):
        return
    el_type = el.get("type", "")
    region = el.get("region", "frame_bottom")
    rect = _region_rect(region, layout)
    if rect.width() < 2.0 or rect.height() < 2.0:
        return

    short_side = float(max(1, min(layout.photo_w, layout.photo_h)))
    el_op = max(0.0, min(1.0, float(el.get("opacity", 1.0))))
    p.save()
    p.setOpacity(p.opacity() * el_op)

    if el_type == "text":
        text = resolve_blueprint_text(str(el.get("text", "")), photo, config)
        if not text:
            p.restore()
            return
        fam = _resolve_font_family(str(el.get("font_style", "sans")), config, font_manager)
        px = max(7.0, short_side * (float(el.get("size_pct", 2.2)) / 100.0) * g_scale)
        weight = QFont.Weight.Bold if el.get("bold") else QFont.Weight.Medium
        font = _make_theme_font(
            fam,
            px,
            weight=weight,
            letter_spacing_pct=float(el.get("letter_spacing_pct", 108.0)),
            italic=bool(el.get("italic", False)),
        )
        col = _qcolor(str(el.get("color", "#1A1A1A")))
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy

        if el.get("vertical"):
            chars = list(text)
            step = px * 1.14
            total_h = step * len(chars)
            y0 = cy - total_h * 0.5
            p.setFont(font)
            p.setPen(col)
            for ch_s in chars:
                if ch_s == " ":
                    y0 += step * 0.35
                    continue
                p.drawText(QRectF(cx - px * 0.75, y0, px * 1.5, step), Qt.AlignmentFlag.AlignCenter, ch_s)
                y0 += step
        else:
            max_w = max(24.0, rect.width() * (float(el.get("max_w_pct", 88.0)) / 100.0))
            font = _fit_text_width(p, font, text, max_w)
            fm = QFontMetricsF(font)
            box_h = max(fm.height() * 1.28, px * 1.35)
            # Clamp vertical center gently inside region so text never clips off bottom/top edge
            half_h = box_h * 0.5
            if rect.height() >= box_h:
                cy = max(rect.top() + half_h, min(rect.bottom() - half_h, cy))
            align = str(el.get("align", "center")).lower()
            if align == "left":
                t_rect = QRectF(cx, cy - half_h, max_w, box_h)
                flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            elif align == "right":
                t_rect = QRectF(cx - max_w, cy - half_h, max_w, box_h)
                flags = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            else:
                t_rect = QRectF(cx - max_w * 0.5, cy - half_h, max_w, box_h)
                flags = Qt.AlignmentFlag.AlignCenter

            # Optional pill background behind text
            bg_hex = str(el.get("bg_color", "")).strip()
            if bg_hex:
                tw = min(max_w, fm.horizontalAdvance(text))
                pad_x = max(5.0, px * 0.42)
                pad_y = max(2.0, px * 0.16)
                if align == "left":
                    bx0 = cx - pad_x * 0.2
                elif align == "right":
                    bx0 = cx - tw - pad_x * 1.8
                else:
                    bx0 = cx - tw * 0.5 - pad_x
                b_rect = QRectF(bx0, cy - fm.height() * 0.5 - pad_y, tw + pad_x * 2, fm.height() + pad_y * 2)
                rad = min(b_rect.width(), b_rect.height()) * (float(el.get("bg_radius_pct", 20.0)) / 100.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_qcolor(bg_hex))
                p.drawRoundedRect(b_rect, rad, rad)

            p.setFont(font)
            if el.get("shadow"):
                sh_off = max(1.0, px * 0.06)
                p.setPen(QColor(0, 0, 0, 145))
                p.drawText(t_rect.translated(sh_off, sh_off), flags, text)
            p.setPen(col)
            p.drawText(t_rect, flags, text)

    elif el_type == "rect":
        rx = rect.left() + rect.width() * (float(el.get("x_pct", 5.0)) / 100.0) + g_ox
        ry = rect.top() + rect.height() * (float(el.get("y_pct", 25.0)) / 100.0) + g_oy
        rw = rect.width() * (float(el.get("w_pct", 10.0)) / 100.0)
        rh = rect.height() * (float(el.get("h_pct", 50.0)) / 100.0)
        # Scale small badges/pills with g_scale while keeping full-width bars (>= 70%) flush to canvas edges
        if rw < rect.width() * 0.70:
            rw *= g_scale
        if rh < rect.height() * 0.70:
            rh *= g_scale
        r_rect = QRectF(rx, ry, rw, rh)
        rad = min(rw, rh) * (float(el.get("radius_pct", 0.0)) / 100.0)
        if el.get("shadow"):
            p.save()
            sh_off = max(1.5, short_side * 0.0032)
            p.setPen(Qt.PenStyle.NoPen)
            for mult, alpha in ((1.8, 32), (1.0, 58)):
                p.setBrush(QColor(0, 0, 0, alpha))
                sr = r_rect.translated(sh_off * 0.4 * mult, sh_off * mult)
                if rad > 0.5:
                    p.drawRoundedRect(sr, rad, rad)
                else:
                    p.drawRect(sr)
            p.restore()
        fill_hex = str(el.get("fill", "")).strip()
        fill_mid_hex = str(el.get("fill_mid", "")).strip()
        fill_end_hex = str(el.get("fill_end", "")).strip()
        a1 = max(0.0, min(1.0, float(el.get("fill_alpha", 1.0))))
        am = max(0.0, min(1.0, float(el.get("fill_mid_alpha", 1.0))))
        a2 = max(0.0, min(1.0, float(el.get("fill_end_alpha", 1.0))))
        if fill_hex and (fill_end_hex or fill_mid_hex or abs(a1 - a2) > 0.02):
            c1 = _qcolor(fill_hex, alpha=a1)
            c2 = _qcolor(fill_end_hex or fill_hex, alpha=a2)
            gdir = str(el.get("gradient_dir", "horizontal")).lower()
            if gdir == "vertical":
                grad = QLinearGradient(r_rect.left(), r_rect.top(), r_rect.left(), r_rect.bottom())
            elif gdir == "diagonal":
                grad = QLinearGradient(r_rect.left(), r_rect.top(), r_rect.right(), r_rect.bottom())
            else:
                grad = QLinearGradient(r_rect.left(), r_rect.top(), r_rect.right(), r_rect.top())
            grad.setColorAt(0.0, c1)
            if fill_mid_hex:
                grad.setColorAt(0.5, _qcolor(fill_mid_hex, alpha=am))
            grad.setColorAt(1.0, c2)
            p.setBrush(grad)
        elif fill_hex:
            p.setBrush(_qcolor(fill_hex, alpha=a1))
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
        stroke_hex = str(el.get("stroke", "")).strip()
        if stroke_hex:
            sw = max(1.0, short_side * (float(el.get("stroke_pct", 0.25)) / 100.0) * g_scale)
            p.setPen(QPen(_qcolor(stroke_hex), sw))
        else:
            p.setPen(Qt.PenStyle.NoPen)
        if rad > 0.5:
            p.drawRoundedRect(r_rect, rad, rad)
        else:
            p.drawRect(r_rect)

    elif el_type == "svg":
        svg_code = str(el.get("svg_code", "")).strip()
        svg_r = _get_inline_svg_renderer(svg_code) if svg_code else None
        if svg_r is not None:
            sx = rect.left() + rect.width() * (float(el.get("x_pct", 5.0)) / 100.0) + g_ox
            sy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
            box_w = max(8.0, rect.width() * (float(el.get("w_pct", 8.0)) / 100.0) * g_scale)
            box_h = max(8.0, rect.height() * (float(el.get("h_pct", 8.0)) / 100.0) * g_scale)
            sw, sh = box_w, box_h
            if el.get("keep_aspect", True):
                ds = svg_r.defaultSize()
                if ds.width() > 0 and ds.height() > 0:
                    asp = ds.width() / float(ds.height())
                    if sw / sh > asp:
                        sw = sh * asp
                    else:
                        sh = sw / asp
            dst = QRectF(sx + (box_w - sw) * 0.5, sy + (box_h - sh) * 0.5, sw, sh)
            if el.get("shadow"):
                sh_off = max(1.0, min(sw, sh) * 0.04)
                sh_tmp = QImage(max(1, int(round(sw))), max(1, int(round(sh))), QImage.Format.Format_RGBA8888_Premultiplied)
                sh_tmp.fill(Qt.GlobalColor.transparent)
                sp = QPainter(sh_tmp)
                sp.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
                svg_r.render(sp, QRectF(0, 0, sh_tmp.width(), sh_tmp.height()))
                sp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                sp.fillRect(sh_tmp.rect(), QColor(0, 0, 0, 110))
                sp.end()
                p.drawImage(dst.translated(sh_off, sh_off), sh_tmp)
            tint_hex = str(el.get("color", "")).strip()
            if tint_hex:
                tmp = QImage(max(1, int(round(sw))), max(1, int(round(sh))), QImage.Format.Format_RGBA8888_Premultiplied)
                tmp.fill(Qt.GlobalColor.transparent)
                tp = QPainter(tmp)
                tp.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
                svg_r.render(tp, QRectF(0, 0, tmp.width(), tmp.height()))
                tp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                tp.fillRect(tmp.rect(), _qcolor(tint_hex))
                tp.end()
                p.drawImage(dst, tmp)
            else:
                svg_r.render(p, dst)

    elif el_type == "line":
        x1 = rect.left() + rect.width() * (float(el.get("x1_pct", 5.0)) / 100.0) + g_ox
        y1 = rect.top() + rect.height() * (float(el.get("y1_pct", 50.0)) / 100.0) + g_oy
        x2 = rect.left() + rect.width() * (float(el.get("x2_pct", 95.0)) / 100.0) + g_ox
        y2 = rect.top() + rect.height() * (float(el.get("y2_pct", 50.0)) / 100.0) + g_oy
        lw = max(1.0, short_side * (float(el.get("width_pct", 0.16)) / 100.0) * g_scale)
        pen = QPen(_qcolor(str(el.get("color", "#888888"))), lw)
        if el.get("dashed"):
            pen.setStyle(Qt.PenStyle.DashLine)
            pen.setDashPattern([6, 5])
        p.setPen(pen)
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    elif el_type == "circle":
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        rad = max(2.0, short_side * (float(el.get("r_pct", 1.2)) / 100.0) * g_scale)
        fill_hex = str(el.get("fill", "")).strip()
        stroke_hex = str(el.get("stroke", "")).strip()
        p.setBrush(_qcolor(fill_hex) if fill_hex else Qt.BrushStyle.NoBrush)
        if stroke_hex:
            sw = max(1.0, short_side * (float(el.get("stroke_pct", 0.18)) / 100.0) * g_scale)
            p.setPen(QPen(_qcolor(stroke_hex), sw))
        else:
            p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), rad, rad)

    elif el_type == "brand_logo":
        choice = str(el.get("logo_choice", "auto") or "auto")
        entry = resolve_brand_logo(photo.exif.brand_key, choice)
        target_h = max(10.0, short_side * (float(el.get("size_pct", 2.6)) / 100.0) * g_scale)
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        align = str(el.get("align", "center")).lower()
        col = _qcolor(str(el.get("color", "#1A1A1A")))
        if entry is not None:
            preserve = bool(el.get("preserve_color", True))
            should_tint = not (preserve and entry.is_multicolor)
            dark_bg = (not should_tint) and is_frame_dark(config.frame)
            if entry.path.suffix.lower() == ".svg":
                svg_r = _get_cached_svg_renderer(entry.path, dark_bg=dark_bg)
                if svg_r is not None:
                    ds = svg_r.defaultSize()
                    aspect = (ds.width() / ds.height()) if ds.height() > 0 else 3.0
                    eff_h = target_h * (1.6 if aspect <= 1.25 else 1.0)
                    eff_w = max(10.0, eff_h * aspect)
                    img = _render_svg_qimage(
                        entry.path,
                        int(round(eff_w)),
                        int(round(eff_h)),
                        col if should_tint else None,
                        1.0,
                        dark_bg=dark_bg,
                    )
                    if img is not None:
                        dx = cx if align == "left" else (cx - eff_w if align == "right" else cx - eff_w * 0.5)
                        p.drawImage(QRectF(dx, cy - eff_h * 0.5, eff_w, eff_h), img)
            else:
                src = png_loader(entry.path)
                if src is not None and not src.isNull() and src.height() > 0:
                    aspect = src.width() / float(src.height())
                    eff_h = target_h * (1.6 if aspect <= 1.25 else 1.0)
                    eff_w = max(10.0, eff_h * aspect)
                    img = _render_png_qimage(
                        entry.path,
                        int(round(eff_w)),
                        int(round(eff_h)),
                        col if should_tint else None,
                        1.0,
                    )
                    if img is not None:
                        dx = cx if align == "left" else (cx - eff_w if align == "right" else cx - eff_w * 0.5)
                        p.drawImage(QRectF(dx, cy - eff_h * 0.5, eff_w, eff_h), img)
        elif photo.exif.brand_display:
            font = _make_theme_font(font_manager.get_default_exif_font(), target_h, QFont.Weight.Bold, 115.0)
            p.setFont(font)
            p.setPen(col)
            p.drawText(QRectF(cx - 200, cy - target_h, 400, target_h * 2), Qt.AlignmentFlag.AlignCenter, photo.exif.brand_display)

    elif el_type == "signature_image":
        target_h = max(10.0, short_side * (float(el.get("size_pct", 3.0)) / 100.0) * g_scale)
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        align = str(el.get("align", "center")).lower()
        col = _qcolor(str(el.get("color", "#1A1A1A")))
        drawn = False
        if config.signature.mode == "image" and config.signature.image_path:
            sp = Path(config.signature.image_path)
            if sp.is_file():
                src = png_loader(sp)
                if src is not None and not src.isNull() and src.height() > 0:
                    eff_h = target_h * 1.4
                    eff_w = max(10.0, eff_h * (src.width() / float(src.height())))
                    tint_col = col if el.get("tint") else None
                    img = _render_png_qimage(sp, int(round(eff_w)), int(round(eff_h)), tint_col, 1.0)
                    if img is not None:
                        dx = cx if align == "left" else (cx - eff_w if align == "right" else cx - eff_w * 0.5)
                        p.drawImage(QRectF(dx, cy - eff_h * 0.5, eff_w, eff_h), img)
                        drawn = True
        if not drawn and config.signature.text:
            fam = config.signature.font_family or font_manager.get_default_signature_font()
            font = _make_theme_font(fam, target_h * 1.2)
            p.setFont(font)
            p.setPen(col)
            box_w = rect.width() * 0.65
            box_h = target_h * 2.0
            if align == "left":
                p.drawText(QRectF(cx, cy - box_h * 0.5, box_w, box_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, config.signature.text)
            elif align == "right":
                p.drawText(QRectF(cx - box_w, cy - box_h * 0.5, box_w, box_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, config.signature.text)
            else:
                p.drawText(QRectF(cx - box_w * 0.5, cy - box_h * 0.5, box_w, box_h), Qt.AlignmentFlag.AlignCenter, config.signature.text)

    elif el_type == "palette":
        k = int(el.get("count", 5))
        cols = _extract_photo_palette(photo.path, k=k)
        w_tot = rect.width() * (float(el.get("w_pct", 44.0)) / 100.0) * g_scale
        h_box = rect.height() * (float(el.get("h_pct", 58.0)) / 100.0) * g_scale
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 5.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        align = str(el.get("align", "left")).lower()
        x0 = cx if align == "left" else (cx - w_tot if align == "right" else cx - w_tot * 0.5)
        y0 = cy - h_box * 0.5
        gap = (w_tot / max(1, k)) * 0.14
        cw_item = (w_tot - gap * max(0, k - 1)) / max(1, k)
        mont = font_manager.get_default_exif_font()
        f_hex = _make_theme_font(mont, max(6.0, h_box * 0.10), QFont.Weight.Medium, 102.0)
        for idx, (r, g, b) in enumerate(cols):
            sx = x0 + idx * (cw_item + gap)
            if el.get("card_style", True):
                p.setPen(QPen(QColor("#E3E0D8"), 1.0))
                p.setBrush(QColor("#FFFFFF"))
                p.drawRoundedRect(QRectF(sx, y0, cw_item, h_box), 3.5, 3.5)
                pad_c = max(2.0, cw_item * 0.05)
                ch_col = h_box * (0.68 if el.get("show_hex", True) else 0.90)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(r, g, b))
                p.drawRoundedRect(QRectF(sx + pad_c, y0 + pad_c, cw_item - pad_c * 2, ch_col - pad_c), 2.0, 2.0)
                if el.get("show_hex", True):
                    p.setFont(f_hex)
                    p.setPen(QColor("#55534E"))
                    p.drawText(QRectF(sx + pad_c, y0 + ch_col, cw_item - pad_c * 2, h_box - ch_col), Qt.AlignmentFlag.AlignCenter, f"#{r:02X}{g:02X}{b:02X}")
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(r, g, b))
                p.drawRoundedRect(QRectF(sx, y0, cw_item, h_box), 3.0, 3.0)

    elif el_type == "barcode":
        w_b = rect.width() * (float(el.get("w_pct", 18.0)) / 100.0) * g_scale
        h_b = rect.height() * (float(el.get("h_pct", 42.0)) / 100.0) * g_scale
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 76.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        seed = resolve_blueprint_text(str(el.get("seed", "FRAMECRAFT-AI")), photo, config)
        _draw_barcode(p, QRectF(cx - w_b * 0.5, cy - h_b * 0.5, w_b, h_b), seed, _qcolor(str(el.get("color", "#1A1A1A"))))

    elif el_type == "sprockets":
        hole_w = max(8.0, short_side * 0.052)
        hole_pitch = hole_w * 2.45
        p.setPen(QPen(_qcolor(str(el.get("border_color", "#55555E")), (85, 85, 94), 0.35), max(1.0, short_side * 0.0012)))
        p.setBrush(_qcolor(str(el.get("color", "#242327")), (36, 35, 39)))
        if layout.top >= 18:
            hh = layout.top * 0.42
            hy = layout.top * 0.14
            x = layout.left * 0.55 + hole_pitch * 0.12
            while x + hole_w < layout.canvas_w - layout.right * 0.35:
                p.drawRoundedRect(QRectF(x, hy, hole_w, hh), hole_w * 0.18, hole_w * 0.18)
                x += hole_pitch
        if layout.bottom >= 18:
            hh = layout.bottom * 0.42
            hy = layout.canvas_h - layout.bottom * 0.14 - hh
            x = layout.left * 0.55 + hole_pitch * 0.12
            while x + hole_w < layout.canvas_w - layout.right * 0.35:
                p.drawRoundedRect(QRectF(x, hy, hole_w, hh), hole_w * 0.18, hole_w * 0.18)
                x += hole_pitch

    elif el_type == "corner_brackets":
        if layout.left >= 6 and layout.top >= 6 and layout.bottom >= 6:
            b_len = max(12.0, short_side * (float(el.get("length_pct", 4.5)) / 100.0) * g_scale)
            b_gap = max(3.0, min(layout.left * 0.24, short_side * 0.009))
            lw = max(1.4, short_side * (float(el.get("width_pct", 0.22)) / 100.0) * g_scale)
            p.setPen(QPen(_qcolor(str(el.get("color", "#D4A359"))), lw, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap))
            x0, y0 = layout.left - b_gap, layout.top - b_gap
            x1, y1 = layout.left + layout.photo_w + b_gap, layout.top + layout.photo_h + b_gap
            p.drawLine(QPointF(x0, y0 + b_len), QPointF(x0, y0))
            p.drawLine(QPointF(x0, y0), QPointF(x0 + b_len, y0))
            p.drawLine(QPointF(x1 - b_len, y0), QPointF(x1, y0))
            p.drawLine(QPointF(x1, y0), QPointF(x1, y0 + b_len))
            p.drawLine(QPointF(x0, y1 - b_len), QPointF(x0, y1))
            p.drawLine(QPointF(x0, y1), QPointF(x0 + b_len, y1))
            p.drawLine(QPointF(x1 - b_len, y1), QPointF(x1, y1))
            p.drawLine(QPointF(x1, y1), QPointF(x1, y1 - b_len))

    elif el_type == "seal":
        seal_text = resolve_blueprint_text(str(el.get("text", "印记")), photo, config)
        seal_chars = [c for c in seal_text if c.strip()][:4]
        if seal_chars:
            sz = max(16.0, short_side * (float(el.get("size_pct", 5.5)) / 100.0) * g_scale)
            cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
            cy = rect.top() + rect.height() * (float(el.get("y_pct", 78.0)) / 100.0) + g_oy
            sr = QRectF(cx - sz * 0.5, cy - sz * 0.5, sz, sz)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qcolor(str(el.get("color", "#B62B23")), (182, 43, 35)))
            p.drawRoundedRect(sr, max(2.0, sz * 0.06), max(2.0, sz * 0.06))
            inset = max(2.0, sz * 0.06)
            p.setPen(QPen(QColor("#F4EDE0"), max(1.0, sz * 0.03)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(sr.adjusted(inset, inset, -inset, -inset), 1.5, 1.5)
            p.setPen(QColor("#F4EDE0"))
            inner_sz = sz - inset * 2.5
            serif_cjk = _serif_cjk_font_family()
            if len(seal_chars) <= 2:
                p.setFont(_make_theme_font(serif_cjk, max(7.0, inner_sz * 0.44), QFont.Weight.Bold))
                hh = inner_sz / max(1, len(seal_chars))
                for i, c in enumerate(seal_chars):
                    p.drawText(QRectF(sr.left() + inset * 1.25, sr.top() + inset * 1.25 + i * hh, inner_sz, hh), Qt.AlignmentFlag.AlignCenter, c)
            else:
                p.setFont(_make_theme_font(serif_cjk, max(7.0, inner_sz * 0.42), QFont.Weight.Bold))
                half = inner_sz * 0.5
                ox0, oy0 = sr.left() + inset * 1.25, sr.top() + inset * 1.25
                for c, (gx, gy) in zip(seal_chars, [(1, 0), (1, 1), (0, 0), (0, 1)]):
                    p.drawText(QRectF(ox0 + gx * half, oy0 + gy * half, half, half), Qt.AlignmentFlag.AlignCenter, c)

    p.restore()


def render_ai_blueprint_qimage_stamps(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
    png_loader,
) -> list[tuple[QImage, int, int]]:
    """Render an AI declarative blueprint into tight QImage stamps (strictly preserving photo pixels for outer elements)."""
    from framecraft.core.theme_renderer import _make_painter, _new_transparent_qimage, _render_four_border_strips

    raw_bp = getattr(config.theme, "ai_blueprint", None)
    if not isinstance(raw_bp, dict):
        return []
    bp = sanitize_blueprint(raw_bp)
    elements: list[dict[str, Any]] = bp.get("elements", [])
    has_deco = bp.get("border_decoration", "none") != "none"
    if not elements and not has_deco:
        return []

    op = max(0.0, min(1.0, float(getattr(config.theme, "opacity", 1.0))))
    g_scale = float(bp.get("scale", 1.0))
    g_ox = float(layout.canvas_w) * (float(bp.get("offset_x_pct", 0.0)) / 100.0)
    g_oy = float(layout.canvas_h) * (float(bp.get("offset_y_pct", 0.0)) / 100.0)

    outer_els = [el for el in elements if el.get("enabled", True) and el.get("region") != "photo"]
    photo_els = [el for el in elements if el.get("enabled", True) and el.get("region") == "photo"]

    stamps: list[tuple[QImage, int, int]] = []

    if has_deco or outer_els:
        def _draw_outer(p: QPainter) -> None:
            _draw_border_decoration(p, bp, layout)
            for el in outer_els:
                _draw_element(p, el, photo, layout, config, font_manager, png_loader, g_scale, g_ox, g_oy)

        stamps.extend(_render_four_border_strips(layout, op, _draw_outer))

    if photo_els and layout.photo_w > 0 and layout.photo_h > 0:
        # Render photo-region overlays onto a transparent photo-sized layer and tightly crop to non-empty bbox
        qimg = _new_transparent_qimage(layout.photo_w, layout.photo_h)
        p = _make_painter(qimg, op)
        p.translate(-float(layout.left), -float(layout.top))
        for el in photo_els:
            _draw_element(p, el, photo, layout, config, font_manager, png_loader, g_scale, g_ox, g_oy)
        p.end()
        stamps.append((qimg, layout.left, layout.top))

    return stamps


def _measure_element_rect(
    el: dict[str, Any],
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
    png_loader,
    g_scale: float,
    g_ox: float,
    g_oy: float,
) -> tuple[QRectF | None, QRectF, bool]:
    """Compute exact visual QRectF (in canvas px) and parent region_rect for a single AI element."""
    from framecraft.core.renderer import _get_cached_svg_renderer, is_frame_dark
    from framecraft.core.theme_renderer import _make_theme_font

    el_type = el.get("type", "")
    region = str(el.get("region", "frame_bottom"))
    rect = _region_rect(region, layout)
    if rect.width() < 2.0 or rect.height() < 2.0:
        return None, rect, False

    short_side = float(max(1, min(layout.photo_w, layout.photo_h)))

    if el_type == "text":
        text = resolve_blueprint_text(str(el.get("text", "")), photo, config)
        if not text:
            return None, rect, True
        fam = _resolve_font_family(str(el.get("font_style", "sans")), config, font_manager)
        px = max(7.0, short_side * (float(el.get("size_pct", 2.2)) / 100.0) * g_scale)
        weight = QFont.Weight.Bold if el.get("bold") else QFont.Weight.Medium
        font = _make_theme_font(
            fam,
            px,
            weight=weight,
            letter_spacing_pct=float(el.get("letter_spacing_pct", 108.0)),
            italic=bool(el.get("italic", False)),
        )
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        if el.get("vertical"):
            step = px * 1.14
            total_h = max(px, step * len(text))
            return QRectF(cx - px * 0.65, cy - total_h * 0.5, px * 1.3, total_h), rect, True

        max_w = max(24.0, rect.width() * (float(el.get("max_w_pct", 88.0)) / 100.0))
        fm = QFontMetricsF(font)
        adv = fm.horizontalAdvance(text)
        if adv > max_w and adv > 1.0:
            shrink = max(0.35, max_w / adv)
            font = _make_theme_font(
                fam,
                max(7.0, px * shrink),
                weight=weight,
                letter_spacing_pct=float(el.get("letter_spacing_pct", 108.0)),
                italic=bool(el.get("italic", False)),
            )
            fm = QFontMetricsF(font)
            adv = fm.horizontalAdvance(text)
        tw = max(12.0, min(max_w, adv))
        th = max(fm.height() * 1.12, px * 1.05)
        box_h = max(fm.height() * 1.28, px * 1.35)
        half_h = box_h * 0.5
        if rect.height() >= box_h:
            cy = max(rect.top() + half_h, min(rect.bottom() - half_h, cy))
        align = str(el.get("align", "center")).lower()
        if align == "left":
            x0 = cx
        elif align == "right":
            x0 = cx - tw
        else:
            x0 = cx - tw * 0.5
        pad_x = max(4.0, px * 0.25) if str(el.get("bg_color", "")).strip() else 2.0
        pad_y = max(2.0, px * 0.14) if str(el.get("bg_color", "")).strip() else 1.5
        return QRectF(x0 - pad_x, cy - th * 0.5 - pad_y, tw + pad_x * 2, th + pad_y * 2), rect, True

    if el_type == "rect":
        rx = rect.left() + rect.width() * (float(el.get("x_pct", 5.0)) / 100.0) + g_ox
        ry = rect.top() + rect.height() * (float(el.get("y_pct", 25.0)) / 100.0) + g_oy
        rw = rect.width() * (float(el.get("w_pct", 10.0)) / 100.0)
        rh = rect.height() * (float(el.get("h_pct", 50.0)) / 100.0)
        if rw < rect.width() * 0.70:
            rw *= g_scale
        if rh < rect.height() * 0.70:
            rh *= g_scale
        return QRectF(rx, ry, max(4.0, rw), max(4.0, rh)), rect, True

    if el_type == "svg":
        svg_code = str(el.get("svg_code", "")).strip()
        svg_r = _get_inline_svg_renderer(svg_code) if svg_code else None
        if svg_r is None:
            return None, rect, True
        sx = rect.left() + rect.width() * (float(el.get("x_pct", 5.0)) / 100.0) + g_ox
        sy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        box_w = max(8.0, rect.width() * (float(el.get("w_pct", 8.0)) / 100.0) * g_scale)
        box_h = max(8.0, rect.height() * (float(el.get("h_pct", 8.0)) / 100.0) * g_scale)
        sw, sh = box_w, box_h
        if el.get("keep_aspect", True):
            ds = svg_r.defaultSize()
            if ds.width() > 0 and ds.height() > 0:
                asp = ds.width() / float(ds.height())
                if sw / sh > asp:
                    sw = sh * asp
                else:
                    sh = sw / asp
        return QRectF(sx + (box_w - sw) * 0.5, sy + (box_h - sh) * 0.5, sw, sh), rect, True

    if el_type == "line":
        x1 = rect.left() + rect.width() * (float(el.get("x1_pct", 5.0)) / 100.0) + g_ox
        y1 = rect.top() + rect.height() * (float(el.get("y1_pct", 50.0)) / 100.0) + g_oy
        x2 = rect.left() + rect.width() * (float(el.get("x2_pct", 95.0)) / 100.0) + g_ox
        y2 = rect.top() + rect.height() * (float(el.get("y2_pct", 50.0)) / 100.0) + g_oy
        lw = max(2.0, short_side * (float(el.get("width_pct", 0.16)) / 100.0) * g_scale)
        return QRectF(min(x1, x2) - lw, min(y1, y2) - lw, abs(x2 - x1) + lw * 2, abs(y2 - y1) + lw * 2), rect, True

    if el_type == "circle":
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        rad = max(3.0, short_side * (float(el.get("r_pct", 1.2)) / 100.0) * g_scale)
        return QRectF(cx - rad, cy - rad, rad * 2, rad * 2), rect, True

    if el_type == "brand_logo":
        choice = str(el.get("logo_choice", "auto") or "auto")
        entry = resolve_brand_logo(photo.exif.brand_key, choice)
        target_h = max(10.0, short_side * (float(el.get("size_pct", 2.6)) / 100.0) * g_scale)
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        align = str(el.get("align", "center")).lower()
        eff_h = target_h
        eff_w = target_h * 2.8
        if entry is not None:
            preserve = bool(el.get("preserve_color", True))
            should_tint = not (preserve and entry.is_multicolor)
            dark_bg = (not should_tint) and is_frame_dark(config.frame)
            if entry.path.suffix.lower() == ".svg":
                svg_r = _get_cached_svg_renderer(entry.path, dark_bg=dark_bg)
                if svg_r is not None:
                    ds = svg_r.defaultSize()
                    aspect = (ds.width() / ds.height()) if ds.height() > 0 else 3.0
                    eff_h = target_h * (1.6 if aspect <= 1.25 else 1.0)
                    eff_w = max(10.0, eff_h * aspect)
            else:
                src = png_loader(entry.path)
                if src is not None and not src.isNull() and src.height() > 0:
                    aspect = src.width() / float(src.height())
                    eff_h = target_h * (1.6 if aspect <= 1.25 else 1.0)
                    eff_w = max(10.0, eff_h * aspect)
        elif not photo.exif.brand_display:
            return None, rect, True
        dx = cx if align == "left" else (cx - eff_w if align == "right" else cx - eff_w * 0.5)
        return QRectF(dx, cy - eff_h * 0.5, eff_w, eff_h), rect, True

    if el_type == "signature_image":
        target_h = max(10.0, short_side * (float(el.get("size_pct", 3.0)) / 100.0) * g_scale)
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        align = str(el.get("align", "center")).lower()
        eff_h = target_h * 1.4
        eff_w = target_h * 3.5
        if config.signature.mode == "image" and config.signature.image_path:
            sp = Path(config.signature.image_path)
            if sp.is_file():
                src = png_loader(sp)
                if src is not None and not src.isNull() and src.height() > 0:
                    eff_w = max(10.0, eff_h * (src.width() / float(src.height())))
        elif config.signature.text:
            fam = config.signature.font_family or font_manager.get_default_signature_font()
            font = _make_theme_font(fam, target_h * 1.2)
            fm = QFontMetricsF(font)
            eff_w = max(16.0, fm.horizontalAdvance(config.signature.text))
            eff_h = max(target_h, fm.height())
        else:
            return None, rect, True
        dx = cx if align == "left" else (cx - eff_w if align == "right" else cx - eff_w * 0.5)
        return QRectF(dx, cy - eff_h * 0.5, eff_w, eff_h), rect, True

    if el_type == "palette":
        w_tot = rect.width() * (float(el.get("w_pct", 44.0)) / 100.0) * g_scale
        h_box = rect.height() * (float(el.get("h_pct", 58.0)) / 100.0) * g_scale
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 5.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        align = str(el.get("align", "left")).lower()
        x0 = cx if align == "left" else (cx - w_tot if align == "right" else cx - w_tot * 0.5)
        return QRectF(x0, cy - h_box * 0.5, max(10.0, w_tot), max(10.0, h_box)), rect, True

    if el_type == "barcode":
        w_b = rect.width() * (float(el.get("w_pct", 18.0)) / 100.0) * g_scale
        h_b = rect.height() * (float(el.get("h_pct", 42.0)) / 100.0) * g_scale
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 76.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 50.0)) / 100.0) + g_oy
        return QRectF(cx - w_b * 0.5, cy - h_b * 0.5, max(10.0, w_b), max(10.0, h_b)), rect, True

    if el_type == "seal":
        sz = max(16.0, short_side * (float(el.get("size_pct", 5.5)) / 100.0) * g_scale)
        cx = rect.left() + rect.width() * (float(el.get("x_pct", 50.0)) / 100.0) + g_ox
        cy = rect.top() + rect.height() * (float(el.get("y_pct", 78.0)) / 100.0) + g_oy
        return QRectF(cx - sz * 0.5, cy - sz * 0.5, sz, sz), rect, True

    return None, rect, False


def compute_blueprint_element_rects(
    photo: PhotoItem,
    layout: FrameLayout,
    config: AppConfig,
    font_manager: FontManager,
    png_loader,
) -> list[CanvasElement]:
    """Return interactive CanvasElement bounding boxes for every enabled AI blueprint element."""
    if getattr(config.theme, "style", "none") != "ai_custom":
        return []
    raw_bp = getattr(config.theme, "ai_blueprint", None)
    if not isinstance(raw_bp, dict):
        return []
    elements = raw_bp.get("elements", [])
    if not isinstance(elements, list) or not elements:
        return []

    g_scale = float(raw_bp.get("scale", 1.0))
    g_ox = float(layout.canvas_w) * (float(raw_bp.get("offset_x_pct", 0.0)) / 100.0)
    g_oy = float(layout.canvas_h) * (float(raw_bp.get("offset_y_pct", 0.0)) / 100.0)

    out: list[CanvasElement] = []
    for idx, el in enumerate(elements):
        if not isinstance(el, dict) or not el.get("enabled", True):
            continue
        r, reg_rect, movable = _measure_element_rect(
            el, photo, layout, config, font_manager, png_loader, g_scale, g_ox, g_oy
        )
        if r is None or not r.isValid():
            continue
        et = str(el.get("type", "text"))
        el_stable_id = str(el.get("id") or f"el_{idx}")
        label = str(el.get("name") or el.get("text") or et).strip()
        out.append(
            CanvasElement(
                element_id=f"ai:{el_stable_id}",
                label=label[:24],
                kind=et,
                rect=r,
                region=str(el.get("region", "frame_bottom")),
                region_rect=reg_rect,
                movable=movable,
                z_index=idx,
                ai_index=idx,
            )
        )
    return out
