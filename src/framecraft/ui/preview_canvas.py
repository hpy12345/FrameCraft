"""Pure QWidget darkroom preview canvas with direct component selection, dragging, and smart alignment guides."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from framecraft.core.canvas_elements import CanvasElement, SnapGuide, compute_smart_snap
from framecraft.core.frame_math import FrameLayout
from framecraft.core.renderer import PreviewPixmapStamp


def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


class PreviewCanvas(QWidget):
    """Bare-metal 120-FPS paintEvent canvas with direct Figma-style component manipulation.

    - Click any text/logo/badge/bar directly on the canvas to select it
    - Shift+Click to multi-select components for linked moving & alignment
    - Drag smoothly with real-time magnetic snapping & glowing alignment guides across components and canvas
    - Hold Alt while dragging to temporarily disable snapping; drag empty space (or Middle-mouse) to pan
    """

    files_dropped = Signal(list)
    zoom_changed = Signal(float)
    selection_changed = Signal(list)            # Emits list[str] of selected element IDs
    elements_dragged = Signal(list, float, float)  # Emits (selected_ids, step_dx_px, step_dy_px)
    drag_finished = Signal()

    _SHADOW_LAYERS: tuple[tuple[float, float, int], ...] = (
        (2.0, 2.0, 56),
        (5.0, 4.0, 38),
        (9.0, 7.0, 22),
        (14.0, 11.0, 11),
        (20.0, 15.0, 5),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

        self._base_pixmap: QPixmap | None = None
        self._bg_pixmap: QPixmap | None = None
        self._layout: FrameLayout | None = None
        self._frame_color = QColor("#F4F2ED")
        self._inner_style: str = "none"
        self._is_dark_frame: bool = False
        self._stamps: list[PreviewPixmapStamp] = []
        self._canvas_rect = QRectF(0.0, 0.0, 100.0, 100.0)

        self._has_image = False
        self._fit_mode = True
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._panning = False
        self._drag_last: QPointF | None = None
        self._last_emitted_zoom = -1.0
        self._loading_hint = ""

        # Direct-manipulation interactive layer state
        self._elements: list[CanvasElement] = []
        self._selected_ids: list[str] = []
        self._hovered_id: str = ""
        self._snap_guides: list[SnapGuide] = []
        self._element_dragging = False
        self._drag_start_canvas: QPointF | None = None
        self._drag_start_elements: list[CanvasElement] = []
        self._drag_applied_dx: float = 0.0
        self._drag_applied_dy: float = 0.0
        self._drag_moved_any = False

    def clear_preview(self) -> None:
        self._base_pixmap = None
        self._bg_pixmap = None
        self._layout = None
        self._stamps = []
        self._elements = []
        self._selected_ids = []
        self._hovered_id = ""
        self._snap_guides = []
        self._has_image = False
        self._fit_mode = True
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._loading_hint = ""
        self.unsetCursor()
        self.update()

    def set_loading_hint(self, text: str) -> None:
        if text != self._loading_hint:
            self._loading_hint = text
            self.update()

    def set_base_photo_pixmap(self, pm: QPixmap) -> None:
        """Store decoded photo QPixmap once when switching photos."""
        self._base_pixmap = pm

    def selected_ids(self) -> list[str]:
        return list(self._selected_ids)

    def interactive_elements(self) -> list[CanvasElement]:
        return list(self._elements)

    def set_selected_ids(self, ids: list[str], *, emit_signal: bool = False) -> None:
        valid = {el.element_id for el in self._elements}
        cleaned = [eid for eid in ids if eid in valid] if valid else list(ids)
        if cleaned != self._selected_ids:
            self._selected_ids = cleaned
            self.update()
            if emit_signal:
                self.selection_changed.emit(list(self._selected_ids))

    def clear_selection(self, *, emit_signal: bool = True) -> None:
        if self._selected_ids:
            self._selected_ids = []
            self._snap_guides = []
            self.update()
            if emit_signal:
                self.selection_changed.emit([])

    def update_scene_layers(
        self,
        layout: FrameLayout,
        frame_color: str,
        stamps: list[PreviewPixmapStamp],
        reset_fit: bool = False,
        bg_pixmap: QPixmap | None = None,
        inner_style: str = "none",
        is_dark_frame: bool = False,
        elements: list[CanvasElement] | None = None,
    ) -> None:
        """< 0.5 ms pure-state update followed by a single coalesced Qt repaint."""
        new_rect = QRectF(0.0, 0.0, float(layout.canvas_w), float(layout.canvas_h))
        was_empty = not self._has_image

        self._layout = layout
        self._frame_color = QColor(frame_color)
        self._bg_pixmap = bg_pixmap
        self._inner_style = inner_style
        self._is_dark_frame = is_dark_frame
        self._stamps = stamps
        self._canvas_rect = new_rect
        self._has_image = True

        if elements is not None:
            self._elements = elements
            valid = {el.element_id for el in elements}
            pruned = [eid for eid in self._selected_ids if eid in valid]
            if pruned != self._selected_ids:
                self._selected_ids = pruned
                self.selection_changed.emit(list(self._selected_ids))
            if self._hovered_id and self._hovered_id not in valid:
                self._hovered_id = ""

        if reset_fit or was_empty:
            self._fit_mode = True
            self._pan_x = 0.0
            self._pan_y = 0.0

        self._sync_zoom_readout()
        if not self._element_dragging and not self._panning:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.update()

    def set_preview_image(self, img: Image.Image | None, reset_fit: bool = False) -> None:
        """Legacy single-image setter preserved for compatibility."""
        if img is None:
            self.clear_preview()
            return
        pm = pil_to_qpixmap(img)
        self.set_base_photo_pixmap(pm)
        dummy_layout = FrameLayout(0, 0, 0, 0, pm.width(), pm.height(), "3:2", 0.0, 0.0)
        self.update_scene_layers(dummy_layout, "#111114", [], reset_fit=reset_fit)

    def _compute_transform(self) -> tuple[float, float, float]:
        """Pure math viewport transform — NEVER touches layout, geometry, or scrollbars."""
        vw = float(max(1, self.width()))
        vh = float(max(1, self.height()))
        cw = max(1.0, self._canvas_rect.width())
        ch = max(1.0, self._canvas_rect.height())

        if self._fit_mode:
            avail_w = max(32.0, vw - 64.0)
            avail_h = max(32.0, vh - 64.0)
            scale = max(0.02, min(avail_w / cw, avail_h / ch))
            ox = (vw - cw * scale) * 0.5
            oy = (vh - ch * scale) * 0.5
            return scale, ox, oy

        scale = self._zoom
        ox = (vw - cw * scale) * 0.5 + self._pan_x
        oy = (vh - ch * scale) * 0.5 + self._pan_y
        return scale, ox, oy

    def _screen_to_canvas(self, pos: QPointF) -> QPointF:
        scale, ox, oy = self._compute_transform()
        return QPointF((pos.x() - ox) / max(1e-4, scale), (pos.y() - oy) / max(1e-4, scale))

    def _canvas_rect_to_screen(self, rect: QRectF, scale: float, ox: float, oy: float) -> QRectF:
        return QRectF(
            ox + rect.left() * scale,
            oy + rect.top() * scale,
            rect.width() * scale,
            rect.height() * scale,
        )

    def _hit_test(self, screen_pos: QPointF) -> CanvasElement | None:
        if not self._has_image or not self._elements:
            return None
        scale, ox, oy = self._compute_transform()
        c_pt = QPointF((screen_pos.x() - ox) / max(1e-4, scale), (screen_pos.y() - oy) / max(1e-4, scale))
        pad = 6.0 / max(0.08, scale)
        # Topmost drawn element first so foreground text/icons always win over background bars
        for el in reversed(self._elements):
            if el.rect.adjusted(-pad, -pad, pad, pad).contains(c_pt):
                return el
        return None

    def _sync_zoom_readout(self) -> None:
        if not self._has_image:
            return
        scale, _, _ = self._compute_transform()
        self._zoom = scale
        if abs(scale - self._last_emitted_zoom) > 1e-4:
            self._last_emitted_zoom = scale
            self.zoom_changed.emit(scale)

    def fit_to_window(self) -> None:
        if not self._has_image:
            return
        self._fit_mode = True
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._sync_zoom_readout()
        self.update()

    def set_zoom_actual(self) -> None:
        if not self._has_image:
            return
        self._fit_mode = False
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._sync_zoom_readout()
        self.update()

    def zoom_step(self, factor: float, anchor: QPointF | None = None) -> None:
        if not self._has_image:
            return
        old_scale, old_ox, old_oy = self._compute_transform()
        new_scale = old_scale * factor
        if new_scale < 0.05 or new_scale > 8.0:
            return

        vw = float(max(1, self.width()))
        vh = float(max(1, self.height()))
        cw = max(1.0, self._canvas_rect.width())
        ch = max(1.0, self._canvas_rect.height())

        if anchor is None:
            ax, ay = vw * 0.5, vh * 0.5
        else:
            ax, ay = anchor.x(), anchor.y()

        cx = (ax - old_ox) / old_scale
        cy = (ay - old_oy) / old_scale
        new_ox = ax - cx * new_scale
        new_oy = ay - cy * new_scale

        self._fit_mode = False
        self._zoom = new_scale
        self._pan_x = new_ox - (vw - cw * new_scale) * 0.5
        self._pan_y = new_oy - (vh - ch * new_scale) * 0.5
        self._sync_zoom_readout()
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#111114"))

        if not self._has_image or self._layout is None:
            self._paint_empty_state(painter)
            painter.end()
            return

        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.TextAntialiasing
        )

        scale, ox, oy = self._compute_transform()
        cw = self._canvas_rect.width()
        ch = self._canvas_rect.height()
        screen_frame = QRectF(ox, oy, cw * scale, ch * scale)

        # Lightweight 5-layer feathered screen-space shadow (~0.02 ms)
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, y_off, alpha in self._SHADOW_LAYERS:
            painter.setBrush(QColor(0, 0, 0, alpha))
            r = screen_frame.adjusted(-spread, -spread + y_off, spread, spread + y_off)
            painter.drawRoundedRect(r, spread * 0.65, spread * 0.65)

        # Draw frame, inner edge finish, photo, and watermark stamps in canvas coordinates
        painter.save()
        painter.translate(ox, oy)
        painter.scale(scale, scale)

        if self._bg_pixmap is not None and not self._bg_pixmap.isNull():
            painter.drawPixmap(self._canvas_rect, self._bg_pixmap, QRectF(self._bg_pixmap.rect()))
        else:
            painter.fillRect(self._canvas_rect, self._frame_color)

        layout = self._layout
        photo_w = max(1.0, float(layout.canvas_w - layout.left - layout.right))
        photo_h = max(1.0, float(layout.canvas_h - layout.top - layout.bottom))
        photo_rect = QRectF(float(layout.left), float(layout.top), photo_w, photo_h)
        has_border = (layout.left > 0 or layout.right > 0 or layout.top > 0 or layout.bottom > 0)

        # Gallery soft drop shadow cast by photo onto frame/mat
        if has_border and self._inner_style == "shadow":
            short_side = min(photo_w, photo_h)
            base_spread = max(3.5, short_side * 0.018)
            base_alpha = 34 if self._bg_pixmap is not None else 21
            painter.setPen(Qt.PenStyle.NoPen)
            for frac, a_mult in ((0.24, 1.0), (0.55, 0.70), (0.92, 0.44), (1.35, 0.24), (1.85, 0.11)):
                sp = base_spread * frac
                y_off = sp * 0.42
                painter.setBrush(QColor(0, 0, 0, max(2, int(round(base_alpha * a_mult)))))
                r = photo_rect.adjusted(-sp, -sp + y_off, sp, sp + y_off)
                painter.drawRoundedRect(r, sp * 0.55, sp * 0.55)

        if self._base_pixmap is not None and not self._base_pixmap.isNull():
            painter.drawPixmap(photo_rect, self._base_pixmap, QRectF(self._base_pixmap.rect()))

        # Subtle outer hairline edge separating bright photos from white frames
        if has_border and self._inner_style == "hairline":
            bw = max(1.0 / max(0.05, scale), min(photo_w, photo_h) * 0.0012)
            col = QColor(255, 255, 255, 58) if self._is_dark_frame else QColor(0, 0, 0, 48)
            pen = QPen(col, bw)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(photo_rect.adjusted(-bw * 0.5, -bw * 0.5, bw * 0.5, bw * 0.5))

        for st in self._stamps:
            if st.pixmap.isNull():
                continue
            painter.save()
            painter.translate(st.x, st.y)
            if st.scale != 1.0:
                painter.scale(st.scale, st.scale)
            painter.drawPixmap(0, 0, st.pixmap)
            painter.restore()

        painter.restore()

        # Draw crisp screen-space interactive selection, hover boxes, and smart snap guides
        self._paint_interactive_overlays(painter, scale, ox, oy)

        if self._loading_hint:
            self._paint_loading_pill(painter, self._loading_hint)

        painter.end()

    def _paint_interactive_overlays(self, painter: QPainter, scale: float, ox: float, oy: float) -> None:
        if not self._elements:
            return
        ui_font = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"
        el_map = {el.element_id: el for el in self._elements}
        selected_set = set(self._selected_ids)

        # 1. Peer highlight boxes for currently aligned peer components during drag
        if self._snap_guides:
            peer_ids = {g.peer_id for g in self._snap_guides if g.peer_id}
            for pid in peer_ids:
                pel = el_map.get(pid)
                if pel is None:
                    continue
                sr = self._canvas_rect_to_screen(pel.rect, scale, ox, oy).adjusted(-2, -2, 2, 2)
                pen = QPen(QColor("#FF5C8A"), 1.2, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(QColor(255, 92, 138, 22))
                painter.drawRoundedRect(sr, 3.0, 3.0)

        # 2. Hover outline (when not already selected and not dragging)
        if self._hovered_id and self._hovered_id not in selected_set and not self._element_dragging:
            hel = el_map.get(self._hovered_id)
            if hel is not None:
                sr = self._canvas_rect_to_screen(hel.rect, scale, ox, oy).adjusted(-2, -2, 2, 2)
                pen = QPen(QColor(212, 163, 89, 200), 1.2, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(QColor(212, 163, 89, 18))
                painter.drawRoundedRect(sr, 3.0, 3.0)
                self._paint_tag_pill(painter, sr.left(), sr.top() - 22, hel.label, ui_font, QColor(24, 24, 30, 215), QColor("#E5C48D"))

        # 3. Selected element(s) crisp bounding box + handles
        selected_els = [el_map[eid] for eid in self._selected_ids if eid in el_map]
        for idx, sel in enumerate(selected_els):
            sr = self._canvas_rect_to_screen(sel.rect, scale, ox, oy).adjusted(-2.5, -2.5, 2.5, 2.5)
            pen = QPen(QColor("#E8B968"), 1.6)
            painter.setPen(pen)
            painter.setBrush(QColor(232, 185, 104, 16))
            painter.drawRoundedRect(sr, 2.5, 2.5)

            # 4 crisp corner handles
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor("#D4A359"), 1.2))
            hs = 3.0
            for pt in (sr.topLeft(), sr.topRight(), sr.bottomLeft(), sr.bottomRight()):
                painter.drawRect(QRectF(pt.x() - hs, pt.y() - hs, hs * 2, hs * 2))

            if idx == 0:
                tag = sel.label if len(selected_els) == 1 else f"{sel.label} 等 {len(selected_els)} 项"
                tag_y = sr.top() - 23 if sr.top() >= 28 else sr.bottom() + 5
                self._paint_tag_pill(painter, sr.left(), tag_y, tag, ui_font, QColor("#D4A359"), QColor("#141418"))

        # 4. Glowing smart alignment guide lines during drag
        if self._snap_guides:
            guide_labels: list[str] = []
            for g in self._snap_guides:
                col = QColor("#FF5C8A") if g.kind == "peer" else QColor("#4FC3F7")
                pen = QPen(col, 1.35)
                if g.kind == "canvas":
                    pen.setStyle(Qt.PenStyle.DashLine)
                    pen.setDashPattern([5, 4])
                painter.setPen(pen)
                if g.orientation == "vertical":
                    sx = ox + g.position * scale
                    sy1 = oy + g.span_start * scale
                    sy2 = oy + g.span_end * scale
                    painter.drawLine(QPointF(sx, sy1), QPointF(sx, sy2))
                else:
                    sy = oy + g.position * scale
                    sx1 = ox + g.span_start * scale
                    sx2 = ox + g.span_end * scale
                    painter.drawLine(QPointF(sx1, sy), QPointF(sx2, sy))
                if g.label and g.label not in guide_labels:
                    guide_labels.append(g.label)

            if guide_labels:
                summary = "  ·  ".join(guide_labels[:2])
                self._paint_top_center_badge(painter, f"对齐：{summary}", ui_font)

    def _paint_tag_pill(
        self,
        painter: QPainter,
        x: float,
        y: float,
        text: str,
        ui_font: str,
        bg: QColor,
        fg: QColor,
    ) -> None:
        font = QFont(ui_font, 8, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        w = fm.horizontalAdvance(text) + 12
        h = 18
        px = max(6.0, min(float(self.width()) - w - 6.0, x))
        py = max(6.0, min(float(self.height()) - h - 6.0, y))
        rect = QRectF(px, py, w, h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 4.0, 4.0)
        painter.setPen(fg)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_top_center_badge(self, painter: QPainter, text: str, ui_font: str) -> None:
        font = QFont(ui_font, 9, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        w = fm.horizontalAdvance(text) + 22
        h = 25
        rect = QRectF((self.width() - w) * 0.5, 12.0, w, h)
        path = QPainterPath()
        path.addRoundedRect(rect, 12.5, 12.5)
        painter.fillPath(path, QColor(18, 20, 28, 232))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#FF5C8A"), 1.15))
        painter.drawPath(path)
        painter.setPen(QColor("#FFE4EE"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_empty_state(self, painter: QPainter) -> None:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        w = self.width()
        h = self.height()

        card_w = min(460, max(280, w - 80))
        card_h = 148
        card_rect = QRectF((w - card_w) * 0.5, (h - card_h) * 0.5, card_w, card_h)

        pen = QPen(QColor("#2F2F3B"))
        pen.setWidthF(1.2)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor("#15151A"))
        painter.drawRoundedRect(card_rect, 14.0, 14.0)

        ui_font = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"
        title_font = QFont(ui_font, 15, QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor("#C9B084"))
        title_rect = QRectF(card_rect.left() + 16, card_rect.top() + 34, card_rect.width() - 32, 34)
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, "拖拽照片或文件夹到此处导入")

        sub_font = QFont(ui_font, 9)
        painter.setFont(sub_font)
        painter.setPen(QColor("#8A8A96"))
        sub_rect = QRectF(card_rect.left() + 16, card_rect.top() + 80, card_rect.width() - 32, 32)
        painter.drawText(
            sub_rect,
            Qt.AlignmentFlag.AlignCenter,
            "支持 JPG / JPEG / PNG / TIFF · 点击画布水印即可直接拖拽对齐",
        )

    def _paint_loading_pill(self, painter: QPainter, text: str) -> None:
        ui_font = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"
        font = QFont(ui_font, 9)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(text)
        pill_w = tw + 24
        pill_h = 26
        rect = QRectF(self.width() - pill_w - 16, 14, pill_w, pill_h)
        path = QPainterPath()
        path.addRoundedRect(rect, 13.0, 13.0)
        painter.fillPath(path, QColor(20, 20, 26, 205))
        painter.setPen(QPen(QColor(212, 163, 89, 140), 1.0))
        painter.drawPath(path)
        painter.setPen(QColor("#E6C892"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self._has_image:
            return
        delta = event.angleDelta().y()
        if delta > 0:
            self.zoom_step(1.15, anchor=event.position())
        elif delta < 0:
            self.zoom_step(1.0 / 1.15, anchor=event.position())
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self._has_image:
            super().mousePressEvent(event)
            return

        # Middle button always pans canvas
        if event.button() == Qt.MouseButton.MiddleButton:
            self._start_pan(event.position())
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            hit = self._hit_test(event.position())
            if hit is not None:
                shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                if shift_held:
                    if hit.element_id in self._selected_ids:
                        self._selected_ids.remove(hit.element_id)
                    else:
                        self._selected_ids.append(hit.element_id)
                elif hit.element_id not in self._selected_ids:
                    self._selected_ids = [hit.element_id]
                self.selection_changed.emit(list(self._selected_ids))

                if hit.movable and self._selected_ids:
                    self._element_dragging = True
                    self._drag_moved_any = False
                    self._drag_start_canvas = self._screen_to_canvas(event.position())
                    self._drag_start_elements = [
                        CanvasElement(
                            element_id=e.element_id,
                            label=e.label,
                            kind=e.kind,
                            rect=QRectF(e.rect),
                            region=e.region,
                            region_rect=QRectF(e.region_rect),
                            movable=e.movable,
                            z_index=e.z_index,
                            ai_index=e.ai_index,
                        )
                        for e in self._elements
                    ]
                    self._drag_applied_dx = 0.0
                    self._drag_applied_dy = 0.0
                    self._snap_guides = []
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                self.update()
                event.accept()
                return

            # Clicked empty canvas/photo area: clear element selection and pan
            if self._selected_ids:
                self._selected_ids = []
                self._snap_guides = []
                self.selection_changed.emit([])
                self.update()
            self._start_pan(event.position())
            event.accept()
            return

        super().mousePressEvent(event)

    def _start_pan(self, pos: QPointF) -> None:
        if self._fit_mode:
            scale, _, _ = self._compute_transform()
            self._zoom = scale
            self._pan_x = 0.0
            self._pan_y = 0.0
            self._fit_mode = False
        self._panning = True
        self._drag_last = pos
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._element_dragging and self._drag_start_canvas is not None and self._layout is not None:
            scale, _, _ = self._compute_transform()
            cur_canvas = self._screen_to_canvas(event.position())
            raw_dx = cur_canvas.x() - self._drag_start_canvas.x()
            raw_dy = cur_canvas.y() - self._drag_start_canvas.y()
            alt_held = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            snapped_dx, snapped_dy, guides = compute_smart_snap(
                set(self._selected_ids),
                raw_dx,
                raw_dy,
                self._drag_start_elements,
                self._layout,
                threshold_px=8.0 / max(0.08, scale),
                enable_snap=not alt_held,
            )
            step_dx = snapped_dx - self._drag_applied_dx
            step_dy = snapped_dy - self._drag_applied_dy
            self._snap_guides = guides
            if abs(step_dx) > 1e-4 or abs(step_dy) > 1e-4:
                self._drag_applied_dx = snapped_dx
                self._drag_applied_dy = snapped_dy
                self._drag_moved_any = True
                self.elements_dragged.emit(list(self._selected_ids), step_dx, step_dy)
            else:
                self.update()
            event.accept()
            return

        if self._panning and self._drag_last is not None:
            pos = event.position()
            self._pan_x += pos.x() - self._drag_last.x()
            self._pan_y += pos.y() - self._drag_last.y()
            self._drag_last = pos
            self.update()
            event.accept()
            return

        if self._has_image:
            hit = self._hit_test(event.position())
            new_hover = hit.element_id if hit is not None else ""
            if new_hover != self._hovered_id:
                self._hovered_id = new_hover
                self.setCursor(
                    Qt.CursorShape.SizeAllCursor if new_hover else Qt.CursorShape.OpenHandCursor
                )
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._element_dragging and event.button() == Qt.MouseButton.LeftButton:
            self._element_dragging = False
            self._drag_start_canvas = None
            self._drag_start_elements = []
            self._snap_guides = []
            hit = self._hit_test(event.position())
            self._hovered_id = hit.element_id if hit is not None else ""
            self.setCursor(Qt.CursorShape.SizeAllCursor if hit is not None else Qt.CursorShape.OpenHandCursor)
            self.update()
            if self._drag_moved_any:
                self.drag_finished.emit()
            event.accept()
            return

        if self._panning and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._panning = False
            self._drag_last = None
            if self._has_image:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_id:
            self._hovered_id = ""
            self.update()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._has_image:
            if self._hit_test(event.position()) is None:
                self.fit_to_window()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._has_image and self._fit_mode:
            self._sync_zoom_readout()
        self.update()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths: list[Path] = []
        for url in event.mimeData().urls():
            if url.isLocalFile():
                paths.append(Path(url.toLocalFile()))
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
