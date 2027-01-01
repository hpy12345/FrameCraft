"""Compact style preset bar: wide selector + Save + clean '⋯' overflow menu."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QWidget,
)

from framecraft.models.config import AppConfig
from framecraft.models.presets import PresetManager, StylePreset


class StylePresetBar(QFrame):
    preset_applied = Signal(object)  # Emits StylePreset
    status_message = Signal(str)
    reset_defaults_requested = Signal()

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
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(6)

        lbl = QLabel("预设")
        lbl.setObjectName("mutedLabel")
        lay.addWidget(lbl)

        self._combo = QComboBox()
        self._combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._combo.setMinimumContentsLength(12)
        self._combo.currentIndexChanged.connect(self._on_selected)

        self._btn_save = QPushButton("保存")
        self._btn_save.setObjectName("compactButton")
        self._btn_save.setToolTip("将当前参数直接保存到所选样式（内置与自定义样式均支持修改保存）")
        self._btn_save.clicked.connect(self._on_save_current)

        self._btn_more = QPushButton("⋯")
        self._btn_more.setObjectName("compactButton")
        self._btn_more.setFixedWidth(30)
        self._btn_more.setStyleSheet(
            "QPushButton { padding: 3px 0px; font-size: 14px; font-weight: 600; }"
            "QPushButton::menu-indicator { image: none; width: 0px; }"
        )
        self._btn_more.setToolTip("更多预设操作：另存、还原/删除、导入/导出分享、恢复出厂默认")

        more_menu = QMenu(self)
        act_save_as = more_menu.addAction("另存为新样式…")
        act_save_as.triggered.connect(self._on_save_as)
        self._act_delete_or_reset = more_menu.addAction("还原出厂样式")
        self._act_delete_or_reset.triggered.connect(self._on_delete_or_reset)
        more_menu.addSeparator()
        act_exp = more_menu.addAction("导出当前预设 (.json)…")
        act_imp = more_menu.addAction("导入预设 (.json)…")
        act_exp.triggered.connect(self._on_export_preset)
        act_imp.triggered.connect(self._on_import_preset)
        more_menu.addSeparator()
        act_reset_all = more_menu.addAction("恢复全部出厂默认…")
        act_reset_all.triggered.connect(self.reset_defaults_requested.emit)
        self._btn_more.setMenu(more_menu)

        lay.addWidget(self._combo, 1)
        lay.addWidget(self._btn_save)
        lay.addWidget(self._btn_more)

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
            self._act_delete_or_reset.setText("删除当前样式")
            self._act_delete_or_reset.setEnabled(False)
            return
        if preset.is_builtin:
            self._act_delete_or_reset.setText("还原内置样式为出厂设置")
            self._act_delete_or_reset.setEnabled(preset.is_modified)
        else:
            self._act_delete_or_reset.setText("删除当前自定义样式…")
            self._act_delete_or_reset.setEnabled(True)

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

    def _on_export_preset(self) -> None:
        name = self._combo.currentData()
        if not name:
            return
        safe_stem = "".join(c if c not in '\\/:*?"<>|' else "_" for c in str(name)).strip() or "preset"
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "导出单个样式预设",
            f"{safe_stem}.json",
            "影框印记预设 (*.json)",
        )
        if not path_str:
            return
        try:
            out = self._pm.export_single_preset(str(name), Path(path_str))
            self.status_message.emit(f"✓ 已导出预设：{out.name}")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def _on_import_preset(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "导入样式预设",
            "",
            "影框印记预设 (*.json)",
        )
        if not path_str:
            return
        try:
            imported = self._pm.import_single_preset(Path(path_str))
            self.refresh(select_name=imported.name)
            self.preset_applied.emit(imported)
            self.status_message.emit(f"✓ 已导入并应用预设：{imported.name}")
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", f"无法导入预设文件：{exc}")
