"""Three-dropdown relative anchor selector: (画框/照片) · (顶部/底部) · (左侧/居中/右侧)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget


class AnchorSelector(QWidget):
    anchor_changed = Signal(str)

    def __init__(self, initial: str = "frame_bottom_center", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self._cb_area = QComboBox()
        self._cb_area.addItem("画框", "frame")
        self._cb_area.addItem("照片", "photo")

        self._cb_vert = QComboBox()
        self._cb_vert.addItem("顶部", "top")
        self._cb_vert.addItem("底部", "bottom")

        self._cb_horiz = QComboBox()
        self._cb_horiz.addItem("左侧", "left")
        self._cb_horiz.addItem("居中", "center")
        self._cb_horiz.addItem("右侧", "right")

        for cb in (self._cb_area, self._cb_vert, self._cb_horiz):
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(3)
            cb.currentIndexChanged.connect(self._on_changed)
            lay.addWidget(cb, 1)

        self.set_anchor(initial)

    def anchor(self) -> str:
        area = self._cb_area.currentData() or "frame"
        vert = self._cb_vert.currentData() or "bottom"
        horiz = self._cb_horiz.currentData() or "center"
        return f"{area}_{vert}_{horiz}"

    def set_anchor(self, value: str) -> None:
        parts = (value or "frame_bottom_center").split("_")
        area = parts[0] if len(parts) >= 1 else "frame"
        vert = parts[1] if len(parts) >= 2 else "bottom"
        horiz = parts[2] if len(parts) >= 3 else "center"

        self._syncing = True
        self._cb_area.setCurrentIndex(max(0, self._cb_area.findData(area)))
        self._cb_vert.setCurrentIndex(max(0, self._cb_vert.findData(vert)))
        self._cb_horiz.setCurrentIndex(max(0, self._cb_horiz.findData(horiz)))
        self._syncing = False

    def _on_changed(self) -> None:
        if not self._syncing:
            self.anchor_changed.emit(self.anchor())
