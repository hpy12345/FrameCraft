"""Compact style preset bar allowing 1-click saving of built-in and custom presets."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QWidget,
)

from framecraft.models.config import AppConfig
from framecraft.models.presets import PresetManager, StylePreset


class StylePresetBar(QFrame):
    preset_applied = Signal(object)  # Emits StylePreset
    status_message = Signal(str)

    def __init__(self, preset_manager: PresetManager, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pm = preset_manager
        self._cfg = config
        self._syncing = False
        self.setObjectName("presetCard")
        self.setStyleSheet(
            "QFrame#presetCard { background-color:#1D1D23; border:1px solid #2A2A34; border-radius:9px; }"
            "QLabel { border:none; background:transparent; }"
        )

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(6)

        lbl = QLabel("预设")
        lbl.setObjectName("mutedLabel")
        lay.addWidget(lbl)

        self._combo = QComboBox()
        self._combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._combo.setMinimumContentsLength(8)
        self._combo.currentIndexChanged.connect(self._on_selected)

        self._btn_save = QPushButton("保存")
        self._btn_save.setObjectName("compactButton")
        self._btn_save.setToolTip("将当前参数直接保存到所选样式（内置与自定义样式均支持修改保存）")
        self._btn_save.clicked.connect(self._on_save_current)

        self._btn_save_as = QPushButton("另存")
        self._btn_save_as.setObjectName("compactButton")
        self._btn_save_as.setToolTip("另存为一个新的自定义样式")
        self._btn_save_as.clicked.connect(self._on_save_as)

        self._btn_remove = QPushButton("删除")
        self._btn_remove.setObjectName("compactButton")
        self._btn_remove.clicked.connect(self._on_delete_or_reset)

        lay.addWidget(self._combo, 1)
        lay.addWidget(self._btn_save)
        lay.addWidget(self._btn_save_as)
        lay.addWidget(self._btn_remove)

        self.refresh()

    def set_config(self, config: AppConfig) -> None:
        self._cfg = config

    def refresh(self, select_name: str | None = None) -> None:
        self._syncing = True
        prev = select_name or self._combo.currentData()
        self._combo.clear()
        for p in self._pm.list_presets():
            if not p.is_builtin:
                label = f"★ {p.name}"
            elif p.is_modified:
                label = f"{p.name} *"
            else:
                label = p.name
            self._combo.addItem(label, p.name)
        if prev:
            idx = self._combo.findData(prev)
            if idx >= 0:
                self._combo.setCurrentIndex(idx)
        self._update_action_buttons()
        self._syncing = False

    def _update_action_buttons(self) -> None:
        name = self._combo.currentData()
        preset = self._pm.get_by_name(name) if name else None
        if preset is None:
            self._btn_remove.setText("删除")
            self._btn_remove.setEnabled(False)
            return
        if preset.is_builtin:
            self._btn_remove.setText("还原")
            self._btn_remove.setToolTip("将已修改的内置样式还原为出厂设置")
            self._btn_remove.setEnabled(preset.is_modified)
        else:
            self._btn_remove.setText("删除")
            self._btn_remove.setToolTip("删除当前自定义样式")
            self._btn_remove.setEnabled(True)

    def _on_selected(self) -> None:
        if self._syncing:
            return
        name = self._combo.currentData()
        preset = self._pm.get_by_name(name) if name else None
        self._update_action_buttons()
        if preset is not None:
            self.preset_applied.emit(preset)

    def _on_save_current(self) -> None:
        name = self._combo.currentData()
        if not name:
            self._on_save_as()
            return
        preset = self._pm.save_preset(name, self._cfg)
        self.refresh(select_name=preset.name)
        self.status_message.emit(f"✓ 已保存样式：{preset.name}")

    def _on_save_as(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            "另存为新样式",
            "请输入新样式名称：",
        )
        if not ok or not name.strip():
            return
        preset = self._pm.save_preset(name.strip(), self._cfg)
        self.refresh(select_name=preset.name)
        self.status_message.emit(f"✓ 已新建样式：{preset.name}")

    def _on_delete_or_reset(self) -> None:
        name = self._combo.currentData()
        if not name:
            return
        preset = self._pm.get_by_name(name)
        if preset is None:
            return
        if preset.is_builtin:
            restored = self._pm.reset_builtin(name)
            self.refresh(select_name=name)
            if restored is not None:
                self.preset_applied.emit(restored)
                self.status_message.emit(f"已还原内置样式：{name}")
            return

        box = QMessageBox(self)
        box.setWindowTitle("删除样式")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"确定删除自定义样式「{name}」吗？")
        btn_ok = box.addButton("确定删除", QMessageBox.ButtonRole.AcceptRole)
        btn_no = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_no)
        box.exec()
        if box.clickedButton() == btn_ok:
            self._pm.delete_custom(name)
            self.refresh()
            self.status_message.emit(f"已删除样式：{name}")
