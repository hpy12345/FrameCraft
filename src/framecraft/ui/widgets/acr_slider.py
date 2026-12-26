"""Adobe Camera Raw (ACR) style smooth slider paired with manual numeric input and double-click reset."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QSlider,
    QWidget,
)


class _ResettableSlider(QSlider):
    double_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _NoWheelDoubleSpinBox(QDoubleSpinBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class AcrSlider(QWidget):
    """Smooth high-precision slider + editable flat numeric input (ACR style)."""

    value_changed = Signal(float)

    def __init__(
        self,
        min_val: float,
        max_val: float,
        default_val: float,
        decimals: int = 1,
        step: float = 0.1,
        suffix: str = "%",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._decimals = max(0, int(decimals))
        self._scale = float(10 ** self._decimals)
        self._default = float(default_val)
        self._syncing = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self._slider = _ResettableSlider()
        self._slider.setRange(
            int(round(min_val * self._scale)),
            int(round(max_val * self._scale)),
        )
        self._slider.setToolTip("拖动丝滑调节，双击滑杆恢复默认值")
        self._slider.double_clicked.connect(self.reset_to_default)
        self._slider.valueChanged.connect(self._on_slider_moved)

        self._spin = _NoWheelDoubleSpinBox()
        self._spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._spin.setDecimals(self._decimals)
        self._spin.setRange(min_val, max_val)
        self._spin.setSingleStep(step)
        self._spin.setSuffix(suffix)
        self._spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._spin.setFixedWidth(58)
        self._spin.setKeyboardTracking(False)
        self._spin.valueChanged.connect(self._on_spin_changed)

        lay.addWidget(self._slider, 1)
        lay.addWidget(self._spin)

        self.set_value(default_val, emit_signal=False)

    def value(self) -> float:
        return float(self._spin.value())

    def set_value(self, val: float, emit_signal: bool = False) -> None:
        clamped = max(self._spin.minimum(), min(self._spin.maximum(), float(val)))
        self._syncing = True
        self._spin.setValue(clamped)
        self._slider.setValue(int(round(clamped * self._scale)))
        self._syncing = False
        if emit_signal:
            self.value_changed.emit(clamped)

    def reset_to_default(self) -> None:
        self.set_value(self._default, emit_signal=True)

    def _on_slider_moved(self, int_val: int) -> None:
        if self._syncing:
            return
        real_val = int_val / self._scale
        self._syncing = True
        self._spin.setValue(real_val)
        self._syncing = False
        self.value_changed.emit(real_val)

    def _on_spin_changed(self, real_val: float) -> None:
        if self._syncing:
            return
        self._syncing = True
        self._slider.setValue(int(round(real_val * self._scale)))
        self._syncing = False
        self.value_changed.emit(float(real_val))
