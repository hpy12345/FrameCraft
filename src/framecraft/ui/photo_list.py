"""Left filmstrip photo list: zero-widget QStyledItemDelegate (O(1) layout) backed by shared ImageService."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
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


class _PhotoItemDelegate(QStyledItemDelegate):
    """Paints each filmstrip card directly with QPainter — zero child QWidgets per row."""

    def __init__(self, thumb_cache: dict[str, QPixmap], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._thumb_cache = thumb_cache
        self._font_name = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
        self._font_meta = QFont("Microsoft YaHei UI", 7)
        self._font_badge = QFont("Microsoft YaHei UI", 7)

    def sizeHint(self, _option: QStyleOptionViewItem, _index) -> QSize:
        return QSize(232, 66)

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

        card = QRectF(option.rect).adjusted(8.0, 3.0, -8.0, -3.0)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)

        # Card background & border
        if is_selected:
            painter.setBrush(QColor("#26221B"))
            painter.setPen(QPen(QColor("#4A3E2B"), 1.0))
            painter.drawRoundedRect(card, 7.0, 7.0)
            # 3px warm-gold left indicator bar
            accent = QRectF(card.left(), card.top() + 4.0, 3.0, card.height() - 8.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#D4A359"))
            painter.drawRoundedRect(accent, 1.5, 1.5)
        elif is_hover:
            painter.setBrush(QColor("#202028"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(card, 7.0, 7.0)

        # Thumbnail slot (56x44 rounded box)
        thumb_rect = QRectF(card.left() + 9.0, card.top() + (card.height() - 44.0) * 0.5, 56.0, 44.0)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(thumb_rect, 4.0, 4.0)
        painter.fillPath(clip_path, QColor("#22222A"))

        pm = self._thumb_cache.get(str(item.path))
        if pm is not None and not pm.isNull():
            painter.save()
            painter.setClipPath(clip_path)
            pw = float(pm.width())
            ph = float(pm.height())
            scale = min(54.0 / max(1.0, pw), 42.0 / max(1.0, ph))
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
        text_x = int(thumb_rect.right() + 9)
        text_w = max(20, int(card.right() - text_x - 6))
        top_y = int(card.top() + 6)

        # Line 1: Filename (middle-elided)
        painter.setFont(self._font_name)
        painter.setPen(QColor("#EAEAEF"))
        fm_name = QFontMetrics(self._font_name)
        elided_name = fm_name.elidedText(item.display_name, Qt.TextElideMode.ElideMiddle, text_w)
        painter.drawText(QRect(text_x, top_y, text_w, 17), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_name)

        # Line 2: Resolution · Aspect · 16bit
        meta_parts = [f"{item.width}×{item.height}", item.aspect_label]
        if item.bit_depth == 16:
            meta_parts.append("16bit")
        meta_text = " · ".join(p for p in meta_parts if p)
        painter.setFont(self._font_meta)
        painter.setPen(QColor("#9292A0"))
        fm_meta = QFontMetrics(self._font_meta)
        elided_meta = fm_meta.elidedText(meta_text, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(QRect(text_x, top_y + 17, text_w, 15), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_meta)

        # Line 3: EXIF & ICC badge
        exif_tag = item.exif.brand_display or ("有EXIF" if item.exif.has_exif else "无EXIF")
        exif_color = "#86C28E" if item.exif.has_exif else "#C99A6B"
        badge_text = f"● {exif_tag}  |  {item.icc_name}"
        painter.setFont(self._font_badge)
        painter.setPen(QColor(exif_color))
        elided_badge = fm_meta.elidedText(badge_text, Qt.TextElideMode.ElideRight, text_w)
        painter.drawText(QRect(text_x, top_y + 33, text_w, 15), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_badge)

        painter.restore()


class _DropListWidget(QListWidget):
    files_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("photoList")
        self.setAcceptDrops(True)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSpacing(0)
        # Prevent QSS item borders from conflicting with _PhotoItemDelegate's custom card painting
        self.setStyleSheet(
            "QListWidget#photoList::item { background: transparent; border: none; margin: 0px; padding: 0px; }"
            "QListWidget#photoList::item:hover { background: transparent; border: none; }"
            "QListWidget#photoList::item:selected { background: transparent; border: none; }"
        )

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
    clear_requested = Signal()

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
        header.setContentsMargins(12, 10, 12, 2)
        self._count_label = QLabel("照片列表 (0)")
        self._count_label.setObjectName("sectionHeader")
        header.addWidget(self._count_label)
        header.addStretch(1)
        layout.addLayout(header)

        self._list = _DropListWidget()
        self._delegate = _PhotoItemDelegate(self._thumb_cache, self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.files_dropped.connect(self.files_dropped.emit)
        self._list.currentRowChanged.connect(self._on_row_changed)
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

    def _on_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._items):
            self.photo_selected.emit(row)

    def _on_remove_clicked(self) -> None:
        row = self._list.currentRow()
        if row >= 0:
            self.remove_requested.emit(row)

    def get_cached_thumb(self, path_str: str) -> QPixmap | None:
        return self._thumb_cache.get(path_str)

    def set_thumbnail(self, path_str: str, pm: QPixmap) -> None:
        """Store decoded thumbnail and repaint ONLY that single row."""
        row = self._row_by_path.get(path_str)
        if row is None or row >= self._list.count():
            return
        self._thumb_cache[path_str] = pm
        li = self._list.item(row)
        if li is not None:
            idx = self._list.indexFromItem(li)
            self._list.update(idx)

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
            li.setSizeHint(QSize(232, 66))
            self._list.addItem(li)
            key = str(item.path)
            self._row_by_path[key] = idx
            if self._image_service is not None and key not in self._thumb_cache:
                self._image_service.request_thumb(item.path, size=180)

        self._count_label.setText(f"照片列表 ({len(self._items)})")
        if was_empty and select_first_if_empty and self._items:
            self._list.setCurrentRow(0)
        self._list.blockSignals(False)

    def remove_row(self, row: int, next_select: int) -> None:
        """Remove a single row in-place without rebuilding other rows."""
        if not (0 <= row < len(self._items)):
            return
        removed = self._items.pop(row)
        self._thumb_cache.pop(str(removed.path), None)
        self._list.blockSignals(True)
        self._list.takeItem(row)
        self._row_by_path = {str(it.path): idx for idx, it in enumerate(self._items)}
        self._count_label.setText(f"照片列表 ({len(self._items)})")
        if self._items and 0 <= next_select < len(self._items):
            self._list.setCurrentRow(next_select)
        self._list.blockSignals(False)

    def set_photos(self, items: list[PhotoItem], select_row: int = 0) -> None:
        self._items = []
        self._row_by_path.clear()
        if not items:
            self._thumb_cache.clear()
        self._list.blockSignals(True)
        self._list.clear()
        self._list.blockSignals(False)
        self.append_photos(items, select_first_if_empty=False)
        self._count_label.setText(f"照片列表 ({len(self._items)})")
        if self._items:
            self._list.blockSignals(True)
            self._list.setCurrentRow(max(0, min(select_row, len(self._items) - 1)))
            self._list.blockSignals(False)

    def current_row(self) -> int:
        return self._list.currentRow()

    def set_current_row(self, row: int) -> None:
        if 0 <= row < self._list.count():
            self._list.setCurrentRow(row)

    def shutdown(self) -> None:
        self._thumb_cache.clear()
