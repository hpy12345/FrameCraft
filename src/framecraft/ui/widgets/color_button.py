"""Color swatch + hex editor + localized Chinese QColorDialog picker widget."""

from __future__ import annotations

import re

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QWidget,
)

_HEX_RE = re.compile(r"^#?[0-9A-Fa-f]{6}$")


class ColorButton(QWidget):
    color_changed = Signal(str)

    def __init__(self, initial: str = "#1A1A1A", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = self._normalize(initial)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._swatch = QPushButton()
        self._swatch.setFixedSize(28, 24)
        self._swatch.setToolTip("点击打开调色盘")
        self._swatch.clicked.connect(self._open_dialog)

        self._hex_edit = QLineEdit(self._color)
        self._hex_edit.setMaxLength(7)
        self._hex_edit.setFixedWidth(74)
        self._hex_edit.editingFinished.connect(self._on_hex_edited)

        layout.addWidget(self._swatch)
        layout.addWidget(self._hex_edit)
        layout.addStretch(1)

        self._update_swatch()

    @staticmethod
    def _normalize(hex_str: str) -> str:
        s = (hex_str or "").strip()
        if not s.startswith("#"):
            s = "#" + s
        return s.upper() if _HEX_RE.match(s) else "#1A1A1A"

    def color(self) -> str:
        return self._color

    def set_color(self, hex_str: str, emit_signal: bool = False) -> None:
        norm = self._normalize(hex_str)
        if norm == self._color and self._hex_edit.text() == norm:
            return
        self._color = norm
        self._hex_edit.blockSignals(True)
        self._hex_edit.setText(norm)
        self._hex_edit.blockSignals(False)
        self._update_swatch()
        if emit_signal:
            self.color_changed.emit(self._color)

    def _update_swatch(self) -> None:
        self._swatch.setStyleSheet(
            f"background-color: {self._color}; border: 1px solid #6A6A78; border-radius: 4px;"
        )

    def _open_dialog(self) -> None:
        dlg = QColorDialog(QColor(self._color), self)
        dlg.setWindowTitle("选择颜色")
        dlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        if dlg.exec() == QColorDialog.DialogCode.Accepted:
            chosen = dlg.currentColor()
            if chosen.isValid():
                hex_val = chosen.name(QColor.NameFormat.HexRgb).upper()
                self.set_color(hex_val, emit_signal=True)

    def _on_hex_edited(self) -> None:
        raw = self._hex_edit.text().strip()
        if not raw.startswith("#"):
            raw = "#" + raw
        if _HEX_RE.match(raw):
            self.set_color(raw, emit_signal=True)
        else:
            self._hex_edit.setText(self._color)
