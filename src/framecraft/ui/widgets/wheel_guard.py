"""Event filter preventing accidental mouse-wheel changes on QComboBox, QSlider, and QSpinBox."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSlider, QAbstractSpinBox, QComboBox, QWidget

_GUARDED_TYPES = (QComboBox, QAbstractSlider, QAbstractSpinBox)


class WheelGuardFilter(QObject):
    """Ignores Wheel events on parameter controls so scrolling the inspector panel never mutates values."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel and isinstance(watched, _GUARDED_TYPES):
            event.ignore()
            return True
        return super().eventFilter(watched, event)


def install_wheel_guard(root: QWidget) -> WheelGuardFilter:
    """Attach WheelGuardFilter to all current (and future via helper) controls under root."""
    guard = WheelGuardFilter(root)
    apply_wheel_guard_children(root, guard)
    return guard


def apply_wheel_guard_children(root: QWidget, guard: WheelGuardFilter) -> None:
    for cls in _GUARDED_TYPES:
        for widget in root.findChildren(cls):
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            widget.removeEventFilter(guard)
            widget.installEventFilter(guard)
