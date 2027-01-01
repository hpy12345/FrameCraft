"""Streamlined flat Frame settings panel (no redundant outer QGroupBox inside the Frame tab)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from framecraft.core.frame_math import compute_frame_margins
from framecraft.models.config import FRAME_COLOR_PRESETS, FrameConfig
from framecraft.models.photo_item import PhotoItem
from framecraft.ui.widgets.acr_slider import AcrSlider
from framecraft.ui.widgets.color_button import ColorButton


def _color_dot_icon(hex_color: str) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(QColor("transparent"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(hex_color))
    p.setPen(QColor("#787886"))
    p.drawRoundedRect(1, 1, 12, 12, 3, 3)
    p.end()
    return QIcon(pm)


class FramePanel(QWidget):
    config_changed = Signal()
    auto_color_requested = Signal()

    def __init__(self, cfg: FrameConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._current_photo: PhotoItem | None = None
        self._theme_style: str = "none"
        self._syncing = False
        self._preset_buttons: list[tuple[str, QPushButton]] = []

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(6, 4, 6, 8)

        # Clean top enable toggle (replaces double-bordered QGroupBox header)
        self._chk_enabled = QCheckBox("启用外扩画框")
        self._chk_enabled.setStyleSheet("font-weight:600; color:#E2C088;")
        self._chk_enabled.toggled.connect(self._on_enabled_toggled)
        root.addWidget(self._chk_enabled)

        self._body = QWidget()
        body_lay = QVBoxLayout(self._body)
        body_lay.setContentsMargins(0, 2, 0, 0)
        body_lay.setSpacing(11)

        # Frame background style: Solid color vs Frosted-glass ambient blur
        style_row = QHBoxLayout()
        lbl_style = QLabel("背景")
        lbl_style.setObjectName("mutedLabel")
        self._rb_style_solid = QRadioButton("纯色画框")
        self._rb_style_blur = QRadioButton("毛玻璃模糊")
        self._style_group = QButtonGroup(self)
        self._style_group.addButton(self._rb_style_solid)
        self._style_group.addButton(self._rb_style_blur)
        self._rb_style_solid.toggled.connect(self._on_style_changed)
        style_row.addWidget(lbl_style)
        style_row.addWidget(self._rb_style_solid)
        style_row.addWidget(self._rb_style_blur)
        style_row.addStretch(1)
        body_lay.addLayout(style_row)

        # Solid color box (presets + custom picker + auto-palette)
        self._solid_box = QWidget()
        solid_lay = QVBoxLayout(self._solid_box)
        solid_lay.setContentsMargins(0, 0, 0, 0)
        solid_lay.setSpacing(9)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        for label, hex_val in FRAME_COLOR_PRESETS:
            btn = QPushButton(label)
            btn.setObjectName("presetChip")
            btn.setIcon(_color_dot_icon(hex_val))
            btn.setToolTip(f"{label} ({hex_val})")
            btn.clicked.connect(lambda _checked=False, h=hex_val: self._apply_preset(h))
            preset_row.addWidget(btn, 1)
            self._preset_buttons.append((hex_val.upper(), btn))
        solid_lay.addLayout(preset_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        lbl_col = QLabel("颜色")
        lbl_col.setObjectName("mutedLabel")
        self._color_btn = ColorButton(cfg.color)
        self._color_btn.color_changed.connect(self._on_color_changed)
        self._btn_auto_color = QPushButton("✨ 随图取色")
        self._btn_auto_color.setObjectName("compactButton")
        self._btn_auto_color.setToolTip("根据当前照片主色调，一键循环推荐 3 套高对比画框与水印配色（浅调画廊 / 深调暗房 / 氛围衬色）")
        self._btn_auto_color.clicked.connect(self.auto_color_requested.emit)
        color_row.addWidget(lbl_col)
        color_row.addWidget(self._color_btn, 1)
        color_row.addWidget(self._btn_auto_color)
        solid_lay.addLayout(color_row)
        body_lay.addWidget(self._solid_box)

        # Frosted-glass blur controls box
        self._blur_box = QWidget()
        blur_form = QFormLayout(self._blur_box)
        blur_form.setContentsMargins(0, 2, 0, 2)
        blur_form.setSpacing(9)
        self._sl_blur_radius = AcrSlider(8.0, 80.0, 32.0, decimals=0, step=1.0, suffix=" px")
        self._sl_blur_radius.value_changed.connect(self._on_blur_params_changed)
        self._sl_blur_dim = AcrSlider(-60.0, 40.0, -18.0, decimals=0, step=1.0, suffix="%")
        self._sl_blur_dim.value_changed.connect(self._on_blur_params_changed)
        blur_form.addRow("模糊半径", self._sl_blur_radius)
        blur_form.addRow("背景明暗", self._sl_blur_dim)
        body_lay.addWidget(self._blur_box)

        # Inner photo edge finish (none / hairline / gallery shadow)
        inner_row = QHBoxLayout()
        lbl_inner = QLabel("内框质感")
        lbl_inner.setObjectName("mutedLabel")
        self._cb_inner_style = QComboBox()
        self._cb_inner_style.addItem("无", "none")
        self._cb_inner_style.addItem("极细内边线", "hairline")
        self._cb_inner_style.addItem("画廊微投影", "shadow")
        self._cb_inner_style.currentIndexChanged.connect(self._on_inner_style_changed)
        inner_row.addWidget(lbl_inner)
        inner_row.addWidget(self._cb_inner_style, 1)
        body_lay.addLayout(inner_row)

        # Proportion mode: Adaptive / Polaroid wide-chin / Custom
        mode_row = QHBoxLayout()
        self._rb_adaptive = QRadioButton("自适应比例")
        self._rb_polaroid = QRadioButton("拍立得宽底")
        self._rb_custom = QRadioButton("自定义边距")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self._rb_adaptive)
        self._mode_group.addButton(self._rb_polaroid)
        self._mode_group.addButton(self._rb_custom)
        self._rb_adaptive.toggled.connect(self._on_mode_changed)
        self._rb_polaroid.toggled.connect(self._on_mode_changed)
        self._rb_custom.toggled.connect(self._on_mode_changed)
        mode_row.addWidget(self._rb_adaptive)
        mode_row.addWidget(self._rb_polaroid)
        mode_row.addWidget(self._rb_custom)
        mode_row.addStretch(1)
        body_lay.addLayout(mode_row)

        # Custom margins box
        self._custom_box = QWidget()
        cb_lay = QVBoxLayout(self._custom_box)
        cb_lay.setContentsMargins(0, 2, 0, 0)
        cb_lay.setSpacing(6)

        unit_row = QHBoxLayout()
        unit_lbl = QLabel("边距单位")
        unit_lbl.setObjectName("mutedLabel")
        self._unit_combo = QComboBox()
        self._unit_combo.addItem("百分比 (%)", "percent")
        self._unit_combo.addItem("像素 (px)", "px")
        self._unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        unit_row.addWidget(unit_lbl)
        unit_row.addWidget(self._unit_combo, 1)
        cb_lay.addLayout(unit_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._sp_left = self._make_margin_spin()
        self._sp_right = self._make_margin_spin()
        self._sp_top = self._make_margin_spin()
        self._sp_bottom = self._make_margin_spin()

        self._sp_left.valueChanged.connect(lambda v: self._on_margin_changed("left", v))
        self._sp_right.valueChanged.connect(lambda v: self._on_margin_changed("right", v))
        self._sp_top.valueChanged.connect(lambda v: self._on_margin_changed("top", v))
        self._sp_bottom.valueChanged.connect(lambda v: self._on_margin_changed("bottom", v))

        grid.addWidget(QLabel("左"), 0, 0)
        grid.addWidget(self._sp_left, 0, 1)
        grid.addWidget(QLabel("右"), 0, 2)
        grid.addWidget(self._sp_right, 0, 3)
        grid.addWidget(QLabel("上"), 1, 0)
        grid.addWidget(self._sp_top, 1, 1)
        grid.addWidget(QLabel("下"), 1, 2)
        grid.addWidget(self._sp_bottom, 1, 3)
        cb_lay.addLayout(grid)

        lock_row = QHBoxLayout()
        self._chk_lock_h = QCheckBox("左右对称")
        self._chk_lock_v = QCheckBox("上下对称")
        self._chk_lock_h.toggled.connect(self._on_locks_changed)
        self._chk_lock_v.toggled.connect(self._on_locks_changed)
        lock_row.addWidget(self._chk_lock_h)
        lock_row.addWidget(self._chk_lock_v)
        lock_row.addStretch(1)
        cb_lay.addLayout(lock_row)
        body_lay.addWidget(self._custom_box)

        root.addWidget(self._body)

        # Single unified dimension & aspect readout pill (replaces 2 separate stacked readouts)
        self._info_pill = QLabel("导入照片后自动识别画幅与输出尺寸")
        self._info_pill.setObjectName("infoPill")
        self._info_pill.setWordWrap(True)
        self._info_pill.setToolTip(
            "自适应外扩总增量（左右/上下平分）：\n"
            "3:2 → 宽 +10% / 高 +15%\n"
            "2:3 → 宽 +12% / 高 +8%\n"
            "16:9 → 宽 +9% / 高 +16%\n"
            "1:1 → 宽 +8% / 高 +8%\n"
            "21:9 → 宽 +6% / 高 +14%\n"
            "拍立得宽底：上/左/右 5.5% 短边，底部加厚 18.5% 短边。"
        )
        root.addWidget(self._info_pill)

        self.sync_from_config(cfg)

    def isChecked(self) -> bool:
        return self._chk_enabled.isChecked()

    def setChecked(self, checked: bool) -> None:
        self._chk_enabled.setChecked(checked)

    def _make_margin_spin(self) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setDecimals(1)
        sp.setRange(0.0, 40.0)
        sp.setSingleStep(0.5)
        sp.setSuffix(" %")
        return sp

    def sync_from_config(self, cfg: FrameConfig) -> None:
        self._cfg = cfg
        self._syncing = True
        self._chk_enabled.setChecked(cfg.enabled)
        self._body.setEnabled(cfg.enabled)

        is_blur = cfg.style == "blur"
        self._rb_style_solid.setChecked(not is_blur)
        self._rb_style_blur.setChecked(is_blur)
        self._solid_box.setVisible(not is_blur)
        self._blur_box.setVisible(is_blur)

        self._color_btn.set_color(cfg.color, emit_signal=False)
        self._update_preset_highlight(cfg.color)
        self._sl_blur_radius.set_value(cfg.blur_radius)
        self._sl_blur_dim.set_value(cfg.blur_dim_pct)

        inner_idx = self._cb_inner_style.findData(cfg.inner_style)
        self._cb_inner_style.setCurrentIndex(max(0, inner_idx))

        self._rb_adaptive.setChecked(cfg.mode == "adaptive")
        self._rb_polaroid.setChecked(cfg.mode == "polaroid")
        self._rb_custom.setChecked(cfg.mode == "custom")
        self._custom_box.setVisible(cfg.mode == "custom")

        idx = self._unit_combo.findData(cfg.custom_unit)
        self._unit_combo.setCurrentIndex(max(0, idx))
        self._update_spin_ranges(cfg.custom_unit)

        self._sp_left.setValue(cfg.custom_left)
        self._sp_right.setValue(cfg.custom_right)
        self._sp_top.setValue(cfg.custom_top)
        self._sp_bottom.setValue(cfg.custom_bottom)
        self._chk_lock_h.setChecked(cfg.lock_horizontal)
        self._chk_lock_v.setChecked(cfg.lock_vertical)
        self._syncing = False
        self.update_photo_readout(self._current_photo)

    def _update_spin_ranges(self, unit: str) -> None:
        is_px = unit == "px"
        for sp in (self._sp_left, self._sp_right, self._sp_top, self._sp_bottom):
            sp.setDecimals(0 if is_px else 1)
            sp.setRange(0.0, 4000.0 if is_px else 50.0)
            sp.setSingleStep(20.0 if is_px else 0.5)
            sp.setSuffix(" px" if is_px else " %")

    def _update_preset_highlight(self, hex_val: str) -> None:
        cur = (hex_val or "").upper()
        for preset_hex, btn in self._preset_buttons:
            btn.setProperty("active", "true" if cur == preset_hex else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def update_photo_readout(self, photo: PhotoItem | None, theme_style: str | None = None) -> None:
        self._current_photo = photo
        if theme_style is not None:
            self._theme_style = theme_style
        if photo is None:
            self._info_pill.setText("导入照片后自动识别画幅与输出尺寸")
            return
        if not self._cfg.enabled:
            self._info_pill.setText(f"画框已关闭 · 原图输出 {photo.width}×{photo.height} px")
            return
        layout = compute_frame_margins(photo.width, photo.height, self._cfg, theme_style=self._theme_style)
        if self._cfg.mode in ("adaptive", "polaroid"):
            self._info_pill.setText(
                f"{layout.matched_ratio_name}（+{layout.total_w_pct:.1f}% / +{layout.total_h_pct:.1f}%）"
                f" · 输出 {layout.canvas_w}×{layout.canvas_h} px"
            )
        else:
            self._info_pill.setText(f"输出尺寸：{photo.width}×{photo.height} → {layout.canvas_w}×{layout.canvas_h} px")

    def _on_enabled_toggled(self, checked: bool) -> None:
        self._body.setEnabled(checked)
        if self._syncing:
            return
        self._cfg.enabled = checked
        self.update_photo_readout(self._current_photo)
        self.config_changed.emit()

    def _on_style_changed(self) -> None:
        if self._syncing:
            return
        is_blur = self._rb_style_blur.isChecked()
        self._cfg.style = "blur" if is_blur else "solid"
        self._solid_box.setVisible(not is_blur)
        self._blur_box.setVisible(is_blur)
        self.config_changed.emit()

    def _on_blur_params_changed(self) -> None:
        if self._syncing:
            return
        self._cfg.blur_radius = self._sl_blur_radius.value()
        self._cfg.blur_dim_pct = self._sl_blur_dim.value()
        self.config_changed.emit()

    def _on_inner_style_changed(self) -> None:
        if self._syncing:
            return
        self._cfg.inner_style = self._cb_inner_style.currentData() or "none"
        self.config_changed.emit()

    def _apply_preset(self, hex_val: str) -> None:
        self._cfg.color = hex_val.upper()
        self._color_btn.set_color(hex_val, emit_signal=False)
        self._update_preset_highlight(hex_val)
        self.config_changed.emit()

    def _on_color_changed(self, hex_val: str) -> None:
        if self._syncing:
            return
        self._cfg.color = hex_val.upper()
        self._update_preset_highlight(hex_val)
        self.config_changed.emit()

    def _on_mode_changed(self) -> None:
        if self._syncing:
            return
        if self._rb_adaptive.isChecked():
            mode = "adaptive"
        elif self._rb_polaroid.isChecked():
            mode = "polaroid"
        else:
            mode = "custom"
        self._cfg.mode = mode
        self._custom_box.setVisible(mode == "custom")
        self.update_photo_readout(self._current_photo)
        self.config_changed.emit()

    def _on_unit_changed(self) -> None:
        if self._syncing:
            return
        unit = self._unit_combo.currentData()
        self._cfg.custom_unit = unit
        self._syncing = True
        self._update_spin_ranges(unit)
        if unit == "px":
            if self._current_photo:
                w, h = self._current_photo.width, self._current_photo.height
                self._sp_left.setValue(round(w * 0.05))
                self._sp_right.setValue(round(w * 0.05))
                self._sp_top.setValue(round(h * 0.075))
                self._sp_bottom.setValue(round(h * 0.075))
            else:
                self._sp_left.setValue(200)
                self._sp_right.setValue(200)
                self._sp_top.setValue(260)
                self._sp_bottom.setValue(260)
        else:
            self._sp_left.setValue(5.0)
            self._sp_right.setValue(5.0)
            self._sp_top.setValue(7.5)
            self._sp_bottom.setValue(7.5)
        self._cfg.custom_left = self._sp_left.value()
        self._cfg.custom_right = self._sp_right.value()
        self._cfg.custom_top = self._sp_top.value()
        self._cfg.custom_bottom = self._sp_bottom.value()
        self._syncing = False
        self.update_photo_readout(self._current_photo)
        self.config_changed.emit()

    def _on_margin_changed(self, side: str, val: float) -> None:
        if self._syncing:
            return
        self._syncing = True
        if side == "left":
            self._cfg.custom_left = val
            if self._cfg.lock_horizontal:
                self._cfg.custom_right = val
                self._sp_right.setValue(val)
        elif side == "right":
            self._cfg.custom_right = val
            if self._cfg.lock_horizontal:
                self._cfg.custom_left = val
                self._sp_left.setValue(val)
        elif side == "top":
            self._cfg.custom_top = val
            if self._cfg.lock_vertical:
                self._cfg.custom_bottom = val
                self._sp_bottom.setValue(val)
        elif side == "bottom":
            self._cfg.custom_bottom = val
            if self._cfg.lock_vertical:
                self._cfg.custom_top = val
                self._sp_top.setValue(val)
        self._syncing = False
        self.update_photo_readout(self._current_photo)
        self.config_changed.emit()

    def _on_locks_changed(self) -> None:
        if self._syncing:
            return
        self._cfg.lock_horizontal = self._chk_lock_h.isChecked()
        self._cfg.lock_vertical = self._chk_lock_v.isChecked()
