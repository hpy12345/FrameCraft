"""Left filmstrip photo list: zero-widget QStyledItemDelegate with export checkboxes & per-photo override badge."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from framecraft.core.image_service import ImageService
from framecraft.models.photo_item import PhotoItem

_PHOTO_ROLE = int(Qt.ItemDataRole.UserRole) + 1


def _checkbox_rect_for_item(item_rect: QRect) -> QRectF:
    """Return the exact checkbox rect inside a list item's geometry."""
    card = QRectF(item_rect).adjusted(7.0, 3.0, -7.0, -3.0)
    size = 15.0
    cx = card.left() + 8.0
    cy = card.top() + (card.height() - size) * 0.5
    return QRectF(cx, cy, size, size)


class _PhotoItemDelegate(QStyledItemDelegate):
    """Paints each filmstrip card directly with QPainter — zero child QWidgets per row."""

    def __init__(self, thumb_cache: dict[str, QPixmap], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._thumb_cache = thumb_cache
        ui_font = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"
        self._font_name = QFont(ui_font, 8, QFont.Weight.DemiBold)
        self._font_meta = QFont(ui_font, 7)
        self._font_badge = QFont(ui_font, 7)
        self._font_pill = QFont(ui_font, 7, QFont.Weight.DemiBold)

    def sizeHint(self, _option: QStyleOptionViewItem, _index) -> QSize:
        return QSize(244, 66)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        item: PhotoItem | None = index.data(_PHOTO_ROLE)
        if item is None:
            return

        painter.save()
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.TextAntialiasing
        )

        card = QRectF(option.rect).adjusted(7.0, 3.0, -7.0, -3.0)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)

        # Card background & border
        if is_selected:
            painter.setBrush(QColor("#26221B"))
            painter.setPen(QPen(QColor("#4A3E2B"), 1.0))
            painter.drawRoundedRect(card, 7.0, 7.0)
            accent = QRectF(card.left(), card.top() + 4.0, 3.0, card.height() - 8.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#D4A359"))
            painter.drawRoundedRect(accent, 1.5, 1.5)
        elif is_hover:
            painter.setBrush(QColor("#202028"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(card, 7.0, 7.0)

        # Export selection checkbox (always full opacity so easy to re-enable!)
        cb_rect = _checkbox_rect_for_item(option.rect)
        if item.export_selected:
            painter.setPen(QPen(QColor("#D4A359"), 1.0))
            painter.setBrush(QColor("#D4A359"))
            painter.drawRoundedRect(cb_rect, 3.5, 3.5)
            # Crisp dark checkmark
            pen_ck = QPen(QColor("#141416"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen_ck)
            p1 = QPointF(cb_rect.left() + 3.4, cb_rect.top() + 7.6)
            p2 = QPointF(cb_rect.left() + 6.4, cb_rect.top() + 10.7)
            p3 = QPointF(cb_rect.left() + 11.7, cb_rect.top() + 4.4)
            painter.drawPolyline([p1, p2, p3])
        else:
            painter.setPen(QPen(QColor("#545464"), 1.2))
            painter.setBrush(QColor("#15151A"))
            painter.drawRoundedRect(cb_rect, 3.5, 3.5)

        # Dim unchecked items slightly so export scope is obvious at a glance
        if not item.export_selected:
            painter.setOpacity(0.46)

        # Thumbnail slot (52x42 rounded box)
        thumb_rect = QRectF(cb_rect.right() + 7.0, card.top() + (card.height() - 42.0) * 0.5, 52.0, 42.0)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(thumb_rect, 4.0, 4.0)
        painter.fillPath(clip_path, QColor("#22222A"))

        pm = self._thumb_cache.get(str(item.path))
        if pm is not None and not pm.isNull():
            painter.save()
            painter.setClipPath(clip_path)
            pw = float(pm.width())
            ph = float(pm.height())
            scale = min(50.0 / max(1.0, pw), 40.0 / max(1.0, ph))
            dw = pw * scale
            dh = ph * scale
            dst = QRectF(
                thumb_rect.left() + (thumb_rect.width() - dw) * 0.5,
                thumb_rect.top() + (thumb_rect.height() - dh) * 0.5,
                dw,
                dh,
            )
            painter.drawPixmap(dst, pm, QRectF(pm.rect()))
            painter.restore()
        else:
            painter.setPen(QColor("#5A5A68"))
            painter.setFont(self._font_meta)
            painter.drawText(thumb_rect, Qt.AlignmentFlag.AlignCenter, "...")

        # Text column
        text_x = int(thumb_rect.right() + 8)
        text_w = max(20, int(card.right() - text_x - 6))
        top_y = int(card.top() + 6)

        # Optional per-photo override pill ("独立") on top-right
        name_w = text_w
        if item.has_override:
            pill_w = 30
            pill_rect = QRectF(card.right() - pill_w - 6, top_y + 1, pill_w, 15)
            painter.setPen(QPen(QColor("#D4A359"), 0.9))
            painter.setBrush(QColor("#332919"))
            painter.drawRoundedRect(pill_rect, 4.0, 4.0)
            painter.setFont(self._font_pill)
            painter.setPen(QColor("#F3D5A2"))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, "独立")
            name_w = max(16, text_w - pill_w - 4)

        # Line 1: Filename (middle-elided)
        painter.setFont(self._font_name)
        painter.setPen(QColor("#EAEAEF"))
        fm_name = QFontMetrics(self._font_name)
        elided_name = fm_name.elidedText(item.display_name, Qt.TextElideMode.ElideMiddle, name_w)
        painter.drawText(
            QRect(text_x, top_y, name_w, 17),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided_name,
        )

        # Line 2: Resolution · Aspect · 16bit
        meta_parts = [f"{item.width}×{item.height}", item.aspect_label]
        if item.bit_depth == 16:
            meta_parts.append("16bit")
        meta_text = " · ".join(p for p in meta_parts if p)
        painter.setFont(self._font_meta)
        painter.setPen(QColor("#9292A0"))
        fm_meta = QFontMetrics(self._font_meta)
        elided_meta = fm_meta.elidedText(meta_text, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(
            QRect(text_x, top_y + 17, text_w, 15),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided_meta,
        )

        # Line 3: EXIF & ICC badge
        exif_tag = item.exif.brand_display or ("有EXIF" if item.exif.has_exif else "无EXIF")
        exif_color = "#86C28E" if item.exif.has_exif else "#C99A6B"
        badge_text = f"● {exif_tag}  |  {item.icc_name}"
        painter.setFont(self._font_badge)
        painter.setPen(QColor(exif_color))
        elided_badge = fm_meta.elidedText(badge_text, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(
            QRect(text_x, top_y + 33, text_w, 15),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided_badge,
        )

        painter.restore()


class _DropListWidget(QListWidget):
    files_dropped = Signal(list)
    checkbox_toggled = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("photoList")
        self.setAcceptDrops(True)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSpacing(0)
        self.setStyleSheet(
            "QListWidget#photoList::item { background: transparent; border: none; margin: 0px; padding: 0px; }"
            "QListWidget#photoList::item:hover { background: transparent; border: none; }"
            "QListWidget#photoList::item:selected { background: transparent; border: none; }"
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            idx = self.indexAt(pos)
            if idx.isValid():
                item_rect = self.visualRect(idx)
                hit_rect = _checkbox_rect_for_item(item_rect).adjusted(-5.0, -5.0, 5.0, 5.0)
                if hit_rect.contains(event.position()):
                    self.checkbox_toggled.emit(idx.row())
                    event.accept()
                    return
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class PhotoListPanel(QWidget):
    photo_selected = Signal(int)
    files_dropped = Signal(list)
    remove_requested = Signal(int)
    remove_checked_requested = Signal()
    clear_requested = Signal()
    export_selection_changed = Signal(int, int)

    def __init__(
        self,
        parent: QWidget | None = None,
        image_service: ImageService | None = None,
    ) -> None:
        super().__init__(parent)
        self._image_service = image_service
        self._items: list[PhotoItem] = []
        self._row_by_path: dict[str, int] = {}
        self._thumb_cache: dict[str, QPixmap] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(12, 10, 12, 0)
        self._count_label = QLabel("照片列表")
        self._count_label.setObjectName("sectionHeader")
        self._sel_badge = QLabel("已选 0/0")
        self._sel_badge.setStyleSheet(
            "background-color:#24242D; border:1px solid #333340; border-radius:9px; "
            "color:#DEC89F; padding:1px 7px; font-size:10px;"
        )
        header.addWidget(self._count_label)
        header.addStretch(1)
        header.addWidget(self._sel_badge)
        layout.addLayout(header)

        # Quick checkbox selection bar
        sel_bar = QHBoxLayout()
        sel_bar.setContentsMargins(10, 0, 10, 2)
        sel_bar.setSpacing(5)
        btn_all = QPushButton("全选")
        btn_all.setObjectName("compactButton")
        btn_all.clicked.connect(lambda: self._set_all_export_selected(True))
        btn_none = QPushButton("全不选")
        btn_none.setObjectName("compactButton")
        btn_none.clicked.connect(lambda: self._set_all_export_selected(False))
        btn_inv = QPushButton("反选")
        btn_inv.setObjectName("compactButton")
        btn_inv.clicked.connect(self._invert_export_selected)
        sel_bar.addWidget(btn_all, 1)
        sel_bar.addWidget(btn_none, 1)
        sel_bar.addWidget(btn_inv, 1)
        layout.addLayout(sel_bar)

        self._list = _DropListWidget()
        self._delegate = _PhotoItemDelegate(self._thumb_cache, self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.files_dropped.connect(self.files_dropped.emit)
        self._list.currentRowChanged.connect(self._on_row_changed)
        self._list.checkbox_toggled.connect(self.toggle_export_selected)
        layout.addWidget(self._list, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(10, 2, 10, 10)
        footer.setSpacing(6)
        self._btn_remove = QPushButton("移除选中")
        self._btn_remove.setObjectName("subtleButton")
        self._btn_remove.clicked.connect(self._on_remove_clicked)
        self._btn_clear = QPushButton("清空")
        self._btn_clear.setObjectName("subtleButton")
        self._btn_clear.clicked.connect(self.clear_requested.emit)
        footer.addWidget(self._btn_remove, 1)
        footer.addWidget(self._btn_clear)
        layout.addLayout(footer)

    def _update_counts(self) -> None:
        total = len(self._items)
        checked = sum(1 for it in self._items if it.export_selected)
        self._sel_badge.setText(f"已选 {checked}/{total}")
        if checked > 0:
            self._btn_remove.setText(f"移除已勾选 ({checked})")
            self._btn_remove.setToolTip("移除列表中所有已打勾的照片")
        else:
            self._btn_remove.setText("移除当前项")
            self._btn_remove.setToolTip("移除当前高亮选中的照片")
        self.export_selection_changed.emit(checked, total)

    def toggle_export_selected(self, row: int) -> None:
        if not (0 <= row < len(self._items)):
            return
        self._items[row].export_selected = not self._items[row].export_selected
        self.refresh_row(row)
        self._update_counts()

    def _set_all_export_selected(self, value: bool) -> None:
        if not self._items:
            return
        for it in self._items:
            it.export_selected = value
        self._list.viewport().update()
        self._update_counts()

    def _invert_export_selected(self) -> None:
        if not self._items:
            return
        for it in self._items:
            it.export_selected = not it.export_selected
        self._list.viewport().update()
        self._update_counts()

    def refresh_row(self, row: int) -> None:
        """Repaint a single row (e.g. after toggling checkbox or per-photo override)."""
        if 0 <= row < self._list.count():
            li = self._list.item(row)
            if li is not None:
                self._list.update(self._list.indexFromItem(li))

    def _on_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._items):
            self.photo_selected.emit(row)

    def _on_remove_clicked(self) -> None:
        if any(it.export_selected for it in self._items):
            self.remove_checked_requested.emit()
            return
        row = self._list.currentRow()
        if row >= 0:
            self.remove_requested.emit(row)

    def get_cached_thumb(self, path_str: str) -> QPixmap | None:
        return self._thumb_cache.get(path_str)

    def set_thumbnail(self, path_str: str, pm: QPixmap) -> None:
        row = self._row_by_path.get(path_str)
        if row is None or row >= self._list.count():
            return
        self._thumb_cache[path_str] = pm
        self.refresh_row(row)

    def append_photos(self, new_items: list[PhotoItem], select_first_if_empty: bool = True) -> None:
        if not new_items:
            return
        was_empty = len(self._items) == 0
        self._list.blockSignals(True)
        for item in new_items:
            idx = len(self._items)
            self._items.append(item)
            li = QListWidgetItem()
            li.setData(_PHOTO_ROLE, item)
            li.setToolTip(str(item.path))
            li.setSizeHint(QSize(244, 66))
            self._list.addItem(li)
            key = str(item.path)
            self._row_by_path[key] = idx
            if self._image_service is not None and key not in self._thumb_cache:
                self._image_service.request_thumb(item.path, size=180)

        if was_empty and select_first_if_empty and self._items:
            self._list.setCurrentRow(0)
        self._list.blockSignals(False)
        self._update_counts()

    def remove_row(self, row: int, next_select: int) -> None:
        self.remove_rows([row], next_select=next_select)

    def remove_rows(self, rows: list[int], next_select: int) -> None:
        valid = sorted({r for r in rows if 0 <= r < len(self._items)}, reverse=True)
        if not valid:
            return
        self._list.blockSignals(True)
        for row in valid:
            removed = self._items.pop(row)
            self._thumb_cache.pop(str(removed.path), None)
            self._list.takeItem(row)
        self._row_by_path = {str(it.path): idx for idx, it in enumerate(self._items)}
        if self._items and 0 <= next_select < len(self._items):
            self._list.setCurrentRow(next_select)
        self._list.blockSignals(False)
        self._update_counts()

    def set_photos(self, items: list[PhotoItem], select_row: int = 0) -> None:
        self._items = []
        self._row_by_path.clear()
        if not items:
            self._thumb_cache.clear()
        self._list.blockSignals(True)
        self._list.clear()
        self._list.blockSignals(False)
        self.append_photos(items, select_first_if_empty=False)
        if self._items:
            self._list.blockSignals(True)
            self._list.setCurrentRow(max(0, min(select_row, len(self._items) - 1)))
            self._list.blockSignals(False)
        self._update_counts()

    def current_row(self) -> int:
        return self._list.currentRow()

    def set_current_row(self, row: int) -> None:
        if 0 <= row < self._list.count():
            self._list.setCurrentRow(row)

    def shutdown(self) -> None:
        self._thumb_cache.clear()
