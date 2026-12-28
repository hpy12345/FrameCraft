"""Pure QWidget darkroom preview canvas: zero QGraphicsView, zero scrollbars, zero resize oscillation."""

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

from framecraft.core.frame_math import FrameLayout
from framecraft.core.renderer import PreviewPixmapStamp


def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


class PreviewCanvas(QWidget):
    """Bare-metal 120-FPS paintEvent canvas.

    Replaces QGraphicsView completely so scrollbar-toggle / resizeEvent feedback loops
    are architecturally impossible under any aspect ratio or Windows fractional DPI.
    """

    files_dropped = Signal(list)
    zoom_changed = Signal(float)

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
        self._dragging = False
        self._drag_last: QPointF | None = None
        self._last_emitted_zoom = -1.0
        self._loading_hint = ""

    def clear_preview(self) -> None:
        self._base_pixmap = None
        self._bg_pixmap = None
        self._layout = None
        self._stamps = []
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

    def update_scene_layers(
        self,
        layout: FrameLayout,
        frame_color: str,
        stamps: list[PreviewPixmapStamp],
        reset_fit: bool = False,
        bg_pixmap: QPixmap | None = None,
        inner_style: str = "none",
        is_dark_frame: bool = False,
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

        if reset_fit or was_empty:
            self._fit_mode = True
            self._pan_x = 0.0
            self._pan_y = 0.0

        self._sync_zoom_readout()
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

        # Gallery soft drop shadow cast by photo onto frame/mat (feathered to match export Gaussian falloff)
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

        if self._loading_hint:
            self._paint_loading_pill(painter, self._loading_hint)

        painter.end()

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
            "支持 JPG / JPEG / PNG / TIFF · 严禁修改原图 · 全分辨率无损外扩合成",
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
        if self._has_image and event.button() == Qt.MouseButton.LeftButton:
            if self._fit_mode:
                scale, _, _ = self._compute_transform()
                self._zoom = scale
                self._pan_x = 0.0
                self._pan_y = 0.0
                self._fit_mode = False
            self._dragging = True
            self._drag_last = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and self._drag_last is not None:
            pos = event.position()
            self._pan_x += pos.x() - self._drag_last.x()
            self._pan_y += pos.y() - self._drag_last.y()
            self._drag_last = pos
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self._drag_last = None
            if self._has_image:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._has_image:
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
