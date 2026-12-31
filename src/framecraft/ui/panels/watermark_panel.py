"""Streamlined contextual watermark inspector: shows only the selected canvas component's controls."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from framecraft.core.font_manager import FontManager
from framecraft.core.logo_manager import get_logo_choices, import_user_logo
from framecraft.models.ai_blueprint import (
    ELEMENT_TYPE_LABELS,
    FONT_STYLE_LABELS,
    REGION_LABELS,
    VALID_FONT_STYLES,
    VALID_REGIONS,
    sanitize_blueprint,
)
from framecraft.models.config import (
    FILM_STOCK_PRESETS,
    SEPARATOR_OPTIONS,
    THEME_STYLE_OPTIONS,
    WATERMARK_ORDER_OPTIONS,
    AppConfig,
    normalize_watermark_order,
)
from framecraft.models.photo_item import PhotoItem
from framecraft.ui.widgets.acr_slider import AcrSlider
from framecraft.ui.widgets.anchor_selector import AnchorSelector
from framecraft.ui.widgets.color_button import ColorButton


_PAGE_BRAND = 0
_PAGE_EXIF = 1
_PAGE_SIGNATURE = 2
_PAGE_THEME = 3
_PAGE_MULTI = 4


class WatermarkPanel(QWidget):
    """Contextual component inspector driven by direct canvas selection or compact layer switcher."""

    config_changed = Signal()
    open_ai_studio_requested = Signal()
    component_focus_requested = Signal(str)  # Emits "native:brand" | "ai:<idx>" | "" to highlight on canvas
    align_requested = Signal(str)            # Emits "left"|"h_center"|"right"|"top"|"v_center"|"bottom"|"reset_pos"

    def __init__(
        self,
        config: AppConfig,
        font_manager: FontManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = config
        self._fm = font_manager
        self._current_photo: PhotoItem | None = None
        self._syncing = False
        self._active_page: int = _PAGE_BRAND
        self._selected_canvas_ids: list[str] = []

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(2, 2, 2, 6)

        # 1. Compact Layer Switcher & Quick Toggles Card (replaces bloated double-nested tabs)
        layer_card = QFrame()
        layer_card.setObjectName("layerStripCard")
        layer_card.setStyleSheet(
            "QFrame#layerStripCard { background-color:#1A1A20; border:1px solid #2A2A34; border-radius:9px; }"
            "QLabel { border:none; background:transparent; }"
        )
        lc_lay = QVBoxLayout(layer_card)
        lc_lay.setContentsMargins(10, 8, 10, 8)
        lc_lay.setSpacing(7)

        toggle_row = QHBoxLayout()
        toggle_row.setSpacing(8)
        self._chk_brand_en = QCheckBox("品牌")
        self._chk_exif_en = QCheckBox("参数")
        self._chk_sig_en = QCheckBox("签名")
        self._chk_brand_en.toggled.connect(self._on_quick_toggles)
        self._chk_exif_en.toggled.connect(self._on_quick_toggles)
        self._chk_sig_en.toggled.connect(self._on_quick_toggles)
        toggle_row.addWidget(self._chk_brand_en)
        toggle_row.addWidget(self._chk_exif_en)
        toggle_row.addWidget(self._chk_sig_en)
        toggle_row.addStretch(1)
        lc_lay.addLayout(toggle_row)

        # Compact segmented selector buttons (click to focus or let canvas click switch automatically)
        seg_row = QHBoxLayout()
        seg_row.setSpacing(4)
        self._btn_seg_brand = self._make_seg_btn("品牌", _PAGE_BRAND, "native:brand")
        self._btn_seg_exif = self._make_seg_btn("参数", _PAGE_EXIF, "native:exif")
        self._btn_seg_sig = self._make_seg_btn("签名", _PAGE_SIGNATURE, "native:signature")
        self._btn_seg_theme = self._make_seg_btn("特色 / AI", _PAGE_THEME, "")
        self._seg_buttons = {
            _PAGE_BRAND: self._btn_seg_brand,
            _PAGE_EXIF: self._btn_seg_exif,
            _PAGE_SIGNATURE: self._btn_seg_sig,
            _PAGE_THEME: self._btn_seg_theme,
        }
        for b in self._seg_buttons.values():
            seg_row.addWidget(b, 1)
        lc_lay.addLayout(seg_row)
        root.addWidget(layer_card)

        # 2. Contextual Active-Selection Banner + 1-Click Alignment Toolbar
        self._ctx_card = QFrame()
        self._ctx_card.setObjectName("ctxAlignCard")
        self._ctx_card.setStyleSheet(
            "QFrame#ctxAlignCard { background-color:#1D1A15; border:1px solid #5D4A2A; border-radius:9px; }"
            "QLabel { border:none; background:transparent; }"
        )
        ctx_lay = QVBoxLayout(self._ctx_card)
        ctx_lay.setContentsMargins(10, 7, 10, 8)
        ctx_lay.setSpacing(6)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(6)
        self._lbl_ctx_title = QLabel("✦ 点击画布上的文字或图标即可选中拖拽")
        self._lbl_ctx_title.setStyleSheet("color:#F0CF95; font-weight:600; font-size:12px;")
        self._btn_ctx_clear = QPushButton("×")
        self._btn_ctx_clear.setObjectName("subtleButton")
        self._btn_ctx_clear.setFixedSize(24, 24)
        self._btn_ctx_clear.setStyleSheet("padding:0px; font-size:14px; font-weight:600;")
        self._btn_ctx_clear.setToolTip("取消画布选中")
        self._btn_ctx_clear.clicked.connect(lambda: self.component_focus_requested.emit(""))
        hdr_row.addWidget(self._lbl_ctx_title, 1)
        hdr_row.addWidget(self._btn_ctx_clear)
        ctx_lay.addLayout(hdr_row)

        align_row = QHBoxLayout()
        align_row.setSpacing(4)
        for text, tip, act in (
            ("左", "左对齐", "left"),
            ("居中", "水平居中对齐", "h_center"),
            ("右", "右对齐", "right"),
            ("顶", "顶对齐", "top"),
            ("中线", "垂直居中对齐", "v_center"),
            ("底", "底对齐", "bottom"),
            ("重置", "恢复默认位置", "reset_pos"),
        ):
            b = QPushButton(text)
            b.setObjectName("compactButton")
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, a=act: self.align_requested.emit(a))
            align_row.addWidget(b, 1)
        ctx_lay.addLayout(align_row)
        self._ctx_card.setVisible(False)
        root.addWidget(self._ctx_card)

        self._idle_hint = QLabel("👆 直接点击画布文字/图标可选中拖拽，自动对齐联动（Shift 多选）")
        self._idle_hint.setObjectName("infoPill")
        self._idle_hint.setWordWrap(True)
        root.addWidget(self._idle_hint)

        # 3. Focused Contextual Inspector Body (shows ONLY the active component's editable controls)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_brand_page())
        self._stack.addWidget(self._build_exif_page())
        self._stack.addWidget(self._build_signature_page())
        self._stack.addWidget(self._build_theme_page())
        self._stack.addWidget(self._build_multi_select_page())
        root.addWidget(self._stack, 1)

        # Compact collapsible footer for rarely changed stack order (only relevant when >=2 native layers active)
        self._order_card = QWidget()
        order_row = QHBoxLayout(self._order_card)
        order_row.setContentsMargins(4, 2, 4, 0)
        order_row.setSpacing(6)
        lbl_order = QLabel("同位堆叠")
        lbl_order.setObjectName("mutedLabel")
        self._cb_stack_order = QComboBox()
        self._cb_stack_order.setToolTip("当多个原生水印处于同一锚点时，从上到下的排布顺序")
        for label, order_list in WATERMARK_ORDER_OPTIONS:
            self._cb_stack_order.addItem(label, tuple(order_list))
        self._cb_stack_order.currentIndexChanged.connect(self._on_stack_order_changed)
        order_row.addWidget(lbl_order)
        order_row.addWidget(self._cb_stack_order, 1)
        root.addWidget(self._order_card)

        self._set_active_page(_PAGE_BRAND)
        self.sync_from_config(config)

    def _make_seg_btn(self, text: str, page_idx: int, native_id: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setObjectName("compactButton")
        btn.clicked.connect(lambda: self._on_seg_clicked(page_idx, native_id))
        return btn

    def _on_seg_clicked(self, page_idx: int, native_id: str) -> None:
        self._set_active_page(page_idx)
        if native_id:
            self.component_focus_requested.emit(native_id)
        elif page_idx == _PAGE_THEME and self._cfg.theme.style == "ai_custom":
            idx = self._cb_ai_el.currentIndex()
            bp = self._ensure_ai_blueprint()
            els = bp.get("elements", [])
            if 0 <= idx < len(els):
                el_id = str(els[idx].get("id") or f"el_{idx}")
                self.component_focus_requested.emit(f"ai:{el_id}")

    def _set_active_page(self, page_idx: int) -> None:
        self._active_page = page_idx
        self._stack.setCurrentIndex(page_idx)
        for pid, btn in self._seg_buttons.items():
            active = pid == page_idx
            btn.blockSignals(True)
            btn.setChecked(active)
            btn.setStyleSheet(
                "QPushButton { background-color:#2E261A; border:1px solid #C89A54; color:#F5D9A6; font-weight:600; }"
                if active
                else ""
            )
            btn.blockSignals(False)
        self._update_order_visibility()

    def _update_order_visibility(self) -> None:
        native_on = sum(
            1 for f in (self._cfg.brand.enabled, self._cfg.exif.enabled, self._cfg.signature.enabled) if f
        )
        self._order_card.setVisible(native_on >= 2 and self._active_page in (_PAGE_BRAND, _PAGE_EXIF, _PAGE_SIGNATURE))

    # ---------------- External Canvas Selection Sync ----------------
    def set_canvas_selection(self, selected_ids: list[str], labels: dict[str, str] | None = None) -> None:
        """Called by MainWindow whenever user clicks/multi-selects component(s) directly on the canvas."""
        self._selected_canvas_ids = list(selected_ids)
        labels = labels or {}

        if not selected_ids:
            self._ctx_card.setVisible(False)
            self._idle_hint.setVisible(True)
            if self._active_page == _PAGE_MULTI:
                self._set_active_page(_PAGE_THEME if self._cfg.theme.style != "none" else _PAGE_BRAND)
            return

        self._idle_hint.setVisible(False)
        self._ctx_card.setVisible(True)

        if len(selected_ids) > 1:
            names = [labels.get(eid, eid) for eid in selected_ids]
            self._lbl_ctx_title.setText(f"✦ 已联动选中 {len(selected_ids)} 个组件")
            self._lbl_multi_summary.setText(
                "已选中组件：\n• " + "\n• ".join(names) + "\n\n可直接拖动任意选中项同步移动，或点击上方对齐按钮一键互相对齐。"
            )
            self._set_active_page(_PAGE_MULTI)
            return

        eid = selected_ids[0]
        pretty = labels.get(eid, eid)
        self._lbl_ctx_title.setText(f"✦ 正在编辑：{pretty}")

        if eid == "native:brand":
            self._set_active_page(_PAGE_BRAND)
        elif eid == "native:exif":
            self._set_active_page(_PAGE_EXIF)
        elif eid == "native:signature":
            self._set_active_page(_PAGE_SIGNATURE)
        elif eid.startswith("theme:"):
            self._set_active_page(_PAGE_THEME)
        elif eid.startswith("ai:"):
            key = eid.split(":", 1)[1]
            self._set_active_page(_PAGE_THEME)
            bp = self._ensure_ai_blueprint()
            elements = bp.get("elements", [])
            ai_idx = -1
            for i, el in enumerate(elements):
                if isinstance(el, dict) and str(el.get("id", "")) == key:
                    ai_idx = i
                    break
            if ai_idx == -1:
                try:
                    cand_i = int(key)
                    if 0 <= cand_i < len(elements):
                        ai_idx = cand_i
                except ValueError:
                    pass
            if 0 <= ai_idx < self._cb_ai_el.count():
                self._syncing = True
                self._cb_ai_el.setCurrentIndex(ai_idx)
                self._load_ai_element_into_fields(elements[ai_idx])
                self._syncing = False

    def sync_positions_only(self, cfg: AppConfig) -> None:
        """Ultra-fast slider sync during live canvas dragging without rebuilding combos."""
        self._cfg = cfg
        was_sync = self._syncing
        self._syncing = True
        self._sl_brand_ox.set_value(cfg.brand.offset_x_pct)
        self._sl_brand_oy.set_value(cfg.brand.offset_y_pct)
        self._sl_exif_ox.set_value(cfg.exif.offset_x_pct)
        self._sl_exif_oy.set_value(cfg.exif.offset_y_pct)
        self._sl_sig_ox.set_value(cfg.signature.offset_x_pct)
        self._sl_sig_oy.set_value(cfg.signature.offset_y_pct)
        if cfg.theme.style == "ai_custom" and isinstance(cfg.theme.ai_blueprint, dict):
            els = cfg.theme.ai_blueprint.get("elements", [])
            idx = self._cb_ai_el.currentIndex()
            if 0 <= idx < len(els):
                el = els[idx]
                if el.get("type") not in ("sprockets", "corner_brackets", "line"):
                    self._sl_ai_el_x.set_value(float(el.get("x_pct", 50.0)))
                    self._sl_ai_el_y.set_value(float(el.get("y_pct", 50.0)))
        self._syncing = was_sync

    # ---------------- Brand Page ----------------
    def _build_brand_page(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(6, 6, 6, 6)
        form.setSpacing(9)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        style_row = QHBoxLayout()
        self._rb_brand_logo = QRadioButton("品牌图标")
        self._rb_brand_text = QRadioButton("品牌文字")
        g = QButtonGroup(self)
        g.addButton(self._rb_brand_logo)
        g.addButton(self._rb_brand_text)
        self._rb_brand_logo.toggled.connect(self._on_brand_changed)
        style_row.addWidget(self._rb_brand_logo)
        style_row.addWidget(self._rb_brand_text)
        form.addRow("样式", style_row)

        logo_row = QHBoxLayout()
        logo_row.setSpacing(6)
        self._cb_brand_logo = QComboBox()
        self._cb_brand_logo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cb_brand_logo.setMinimumContentsLength(10)
        self._cb_brand_logo.setMaxVisibleItems(18)
        self._populate_logo_combo()
        self._cb_brand_logo.currentIndexChanged.connect(self._on_brand_changed)
        btn_import_logo = QPushButton("导入")
        btn_import_logo.setObjectName("compactButton")
        btn_import_logo.setToolTip("导入自定义 SVG / PNG 品牌图标")
        btn_import_logo.clicked.connect(self._import_logo)
        logo_row.addWidget(self._cb_brand_logo, 1)
        logo_row.addWidget(btn_import_logo)
        self._lbl_brand_logo_row = QLabel("图标")
        self._brand_logo_wrap = QWidget()
        logo_row.setContentsMargins(0, 0, 0, 0)
        self._brand_logo_wrap.setLayout(logo_row)
        form.addRow(self._lbl_brand_logo_row, self._brand_logo_wrap)

        self._chk_brand_preserve_color = QCheckBox("彩色图标保持原色")
        self._chk_brand_preserve_color.toggled.connect(self._on_brand_changed)
        form.addRow(self._chk_brand_preserve_color)

        self._sl_brand_scale = AcrSlider(0.8, 12.0, 2.3, decimals=1, step=0.1, suffix="%")
        self._sl_brand_scale.value_changed.connect(self._on_brand_changed)
        form.addRow("大小", self._sl_brand_scale)

        self._col_brand = ColorButton("#1A1A1A")
        self._col_brand.color_changed.connect(self._on_brand_changed)
        form.addRow("颜色", self._col_brand)

        self._sl_brand_op = AcrSlider(5.0, 100.0, 92.0, decimals=0, step=1.0, suffix="%")
        self._sl_brand_op.value_changed.connect(self._on_brand_changed)
        form.addRow("透明", self._sl_brand_op)

        self._anc_brand = AnchorSelector("frame_top_center")
        self._anc_brand.anchor_changed.connect(self._on_brand_changed)
        form.addRow("区域", self._anc_brand)

        self._lbl_brand_font = QLabel("字体")
        self._cb_brand_font = QComboBox()
        self._cb_brand_font.setMaxVisibleItems(16)
        self._cb_brand_font.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cb_brand_font.setMinimumContentsLength(10)
        self._populate_font_combo(self._cb_brand_font)
        self._cb_brand_font.currentIndexChanged.connect(self._on_brand_changed)
        form.addRow(self._lbl_brand_font, self._cb_brand_font)

        self._ed_brand_manual = QLineEdit()
        self._ed_brand_manual.setPlaceholderText("留空自动读 EXIF，或手动填入 (如 Leica)")
        self._ed_brand_manual.textChanged.connect(self._on_brand_changed)
        form.addRow("手动品牌", self._ed_brand_manual)

        self._sl_brand_ox = AcrSlider(-100.0, 100.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_brand_oy = AcrSlider(-100.0, 100.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_brand_ox.value_changed.connect(self._on_brand_changed)
        self._sl_brand_oy.value_changed.connect(self._on_brand_changed)
        form.addRow("X 偏移", self._sl_brand_ox)
        form.addRow("Y 偏移", self._sl_brand_oy)
        return w

    # ---------------- EXIF Page ----------------
    def _build_exif_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(9)

        fields_box = QGridLayout()
        fields_box.setHorizontalSpacing(10)
        fields_box.setVerticalSpacing(5)
        self._chk_model = QCheckBox("机型")
        self._chk_lens = QCheckBox("镜头")
        self._chk_focal = QCheckBox("焦距")
        self._chk_aperture = QCheckBox("光圈")
        self._chk_shutter = QCheckBox("快门")
        self._chk_iso = QCheckBox("ISO")
        self._chk_date = QCheckBox("日期")
        for chk in (
            self._chk_model,
            self._chk_lens,
            self._chk_focal,
            self._chk_aperture,
            self._chk_shutter,
            self._chk_iso,
            self._chk_date,
        ):
            chk.toggled.connect(self._on_exif_changed)
        fields_box.addWidget(self._chk_model, 0, 0)
        fields_box.addWidget(self._chk_lens, 0, 1)
        fields_box.addWidget(self._chk_focal, 0, 2)
        fields_box.addWidget(self._chk_aperture, 0, 3)
        fields_box.addWidget(self._chk_shutter, 1, 0)
        fields_box.addWidget(self._chk_iso, 1, 1)
        fields_box.addWidget(self._chk_date, 1, 2)
        lay.addLayout(fields_box)

        form = QFormLayout()
        form.setSpacing(8)

        self._cb_exif_font = QComboBox()
        self._cb_exif_font.setMaxVisibleItems(16)
        self._cb_exif_font.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cb_exif_font.setMinimumContentsLength(10)
        self._populate_font_combo(self._cb_exif_font)
        self._cb_exif_font.currentIndexChanged.connect(self._on_exif_changed)
        form.addRow("字体", self._cb_exif_font)

        self._sl_exif_scale = AcrSlider(0.8, 6.0, 1.85, decimals=2, step=0.05, suffix="%")
        self._sl_exif_scale.value_changed.connect(self._on_exif_changed)
        form.addRow("字号", self._sl_exif_scale)

        self._col_exif = ColorButton("#1A1A1A")
        self._col_exif.color_changed.connect(self._on_exif_changed)
        form.addRow("颜色", self._col_exif)

        self._sl_exif_op = AcrSlider(5.0, 100.0, 92.0, decimals=0, step=1.0, suffix="%")
        self._sl_exif_op.value_changed.connect(self._on_exif_changed)
        form.addRow("透明", self._sl_exif_op)

        self._sl_exif_ls = AcrSlider(95.0, 150.0, 110.0, decimals=0, step=1.0, suffix="%")
        self._sl_exif_ls.value_changed.connect(self._on_exif_changed)
        form.addRow("字距", self._sl_exif_ls)

        self._cb_exif_sep = QComboBox()
        for label, sep in SEPARATOR_OPTIONS:
            self._cb_exif_sep.addItem(label, sep)
        self._cb_exif_sep.currentIndexChanged.connect(self._on_exif_changed)
        form.addRow("间隔", self._cb_exif_sep)

        self._anc_exif = AnchorSelector("frame_bottom_center")
        self._anc_exif.anchor_changed.connect(self._on_exif_changed)
        form.addRow("区域", self._anc_exif)

        self._ed_exif_photo_override = QLineEdit()
        self._ed_exif_photo_override.setPlaceholderText("仅覆盖当前照片参数文字")
        self._ed_exif_photo_override.textChanged.connect(self._on_photo_exif_override_changed)
        form.addRow("单图覆盖", self._ed_exif_photo_override)

        self._ed_exif_fallback = QLineEdit()
        self._ed_exif_fallback.setPlaceholderText("无 EXIF 时显示的兜底文字")
        self._ed_exif_fallback.textChanged.connect(self._on_exif_changed)
        form.addRow("无EXIF兜底", self._ed_exif_fallback)

        self._sl_exif_ox = AcrSlider(-100.0, 100.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_exif_oy = AcrSlider(-100.0, 100.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_exif_ox.value_changed.connect(self._on_exif_changed)
        self._sl_exif_oy.value_changed.connect(self._on_exif_changed)
        form.addRow("X 偏移", self._sl_exif_ox)
        form.addRow("Y 偏移", self._sl_exif_oy)

        lay.addLayout(form)
        return w

    # ---------------- Signature Page ----------------
    def _build_signature_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(9)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        self._rb_sig_text = QRadioButton("文字签名")
        self._rb_sig_img = QRadioButton("PNG 签名图")
        g = QButtonGroup(self)
        g.addButton(self._rb_sig_text)
        g.addButton(self._rb_sig_img)
        self._rb_sig_text.toggled.connect(self._on_sig_changed)
        mode_row.addWidget(self._rb_sig_text)
        mode_row.addWidget(self._rb_sig_img)
        lay.addLayout(mode_row)

        self._sig_text_box = QWidget()
        tf = QFormLayout(self._sig_text_box)
        tf.setContentsMargins(0, 0, 0, 0)
        tf.setSpacing(8)
        self._ed_sig_text = QLineEdit()
        self._ed_sig_text.setPlaceholderText("输入个人签名文字")
        self._ed_sig_text.textChanged.connect(self._on_sig_changed)
        tf.addRow("签名文案", self._ed_sig_text)

        font_row = QHBoxLayout()
        font_row.setSpacing(6)
        self._cb_sig_font = QComboBox()
        self._cb_sig_font.setMaxVisibleItems(16)
        self._cb_sig_font.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cb_sig_font.setMinimumContentsLength(10)
        self._populate_font_combo(self._cb_sig_font)
        self._cb_sig_font.currentIndexChanged.connect(self._on_sig_changed)
        btn_import_font = QPushButton("导入")
        btn_import_font.setObjectName("compactButton")
        btn_import_font.setToolTip("导入本地 TTF/OTF 字体")
        btn_import_font.clicked.connect(self._import_font)
        font_row.addWidget(self._cb_sig_font, 1)
        font_row.addWidget(btn_import_font)
        tf.addRow("字体", font_row)
        lay.addWidget(self._sig_text_box)

        self._sig_img_box = QWidget()
        imf = QFormLayout(self._sig_img_box)
        imf.setContentsMargins(0, 0, 0, 0)
        imf.setSpacing(8)
        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        self._ed_sig_img_path = QLineEdit()
        self._ed_sig_img_path.setPlaceholderText("选择透明底 PNG 签名图")
        self._ed_sig_img_path.textChanged.connect(self._on_sig_changed)
        btn_pick_png = QPushButton("选择 PNG")
        btn_pick_png.setObjectName("compactButton")
        btn_pick_png.clicked.connect(self._pick_signature_png)
        path_row.addWidget(self._ed_sig_img_path, 1)
        path_row.addWidget(btn_pick_png)
        imf.addRow("签名图片", path_row)

        self._chk_sig_tint = QCheckBox("单色着色")
        self._chk_sig_tint.toggled.connect(self._on_sig_changed)
        imf.addRow(self._chk_sig_tint)
        lay.addWidget(self._sig_img_box)

        common = QFormLayout()
        common.setSpacing(8)
        self._sl_sig_scale = AcrSlider(1.0, 12.0, 3.2, decimals=1, step=0.1, suffix="%")
        self._sl_sig_scale.value_changed.connect(self._on_sig_changed)
        common.addRow("大小", self._sl_sig_scale)

        self._col_sig = ColorButton("#1A1A1A")
        self._col_sig.color_changed.connect(self._on_sig_changed)
        common.addRow("颜色", self._col_sig)

        self._sl_sig_op = AcrSlider(5.0, 100.0, 95.0, decimals=0, step=1.0, suffix="%")
        self._sl_sig_op.value_changed.connect(self._on_sig_changed)
        common.addRow("透明", self._sl_sig_op)

        self._anc_sig = AnchorSelector("frame_bottom_center")
        self._anc_sig.anchor_changed.connect(self._on_sig_changed)
        common.addRow("区域", self._anc_sig)

        self._sl_sig_ox = AcrSlider(-100.0, 100.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_sig_oy = AcrSlider(-100.0, 100.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_sig_ox.value_changed.connect(self._on_sig_changed)
        self._sl_sig_oy.value_changed.connect(self._on_sig_changed)
        common.addRow("X 偏移", self._sl_sig_ox)
        common.addRow("Y 偏移", self._sl_sig_oy)
        lay.addLayout(common)
        return w

    # ---------------- Theme / AI Component Page ----------------
    def _build_theme_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(9)

        top_form = QFormLayout()
        top_form.setSpacing(8)
        self._cb_theme_style = QComboBox()
        for label, key in THEME_STYLE_OPTIONS:
            self._cb_theme_style.addItem(label, key)
        self._cb_theme_style.currentIndexChanged.connect(self._on_theme_style_selected)
        top_form.addRow("主题样式", self._cb_theme_style)
        lay.addLayout(top_form)

        self._theme_hint = QLabel("在上方「预设」一键切换特色主题，或点击顶部「✨ AI 复刻水印」自定义专属水印。")
        self._theme_hint.setObjectName("infoPill")
        self._theme_hint.setWordWrap(True)
        lay.addWidget(self._theme_hint)

        self._film_chips_box = QWidget()
        fc_grid = QGridLayout(self._film_chips_box)
        fc_grid.setContentsMargins(0, 0, 0, 2)
        fc_grid.setSpacing(5)
        for idx, stock in enumerate(FILM_STOCK_PRESETS):
            btn = QPushButton(stock)
            btn.setObjectName("compactButton")
            btn.clicked.connect(lambda _c=False, s=stock: self._apply_film_stock(s))
            fc_grid.addWidget(btn, idx // 2, idx % 2)
        lay.addWidget(self._film_chips_box)

        self._theme_fields_box = QWidget()
        tf = QFormLayout(self._theme_fields_box)
        tf.setContentsMargins(0, 0, 0, 0)
        tf.setSpacing(8)

        self._lbl_theme_title = QLabel("主文案")
        self._ed_theme_title = QLineEdit()
        self._ed_theme_title.textChanged.connect(self._on_theme_changed)
        tf.addRow(self._lbl_theme_title, self._ed_theme_title)

        self._lbl_theme_sub = QLabel("副文案")
        self._ed_theme_sub = QLineEdit()
        self._ed_theme_sub.textChanged.connect(self._on_theme_changed)
        tf.addRow(self._lbl_theme_sub, self._ed_theme_sub)

        self._lbl_theme_num = QLabel("编号/时间")
        self._ed_theme_num = QLineEdit()
        self._ed_theme_num.textChanged.connect(self._on_theme_changed)
        tf.addRow(self._lbl_theme_num, self._ed_theme_num)

        self._col_theme_accent = ColorButton("#D4A359")
        self._col_theme_accent.color_changed.connect(self._on_theme_changed)
        tf.addRow("配色", self._col_theme_accent)

        self._sl_theme_op = AcrSlider(10.0, 100.0, 100.0, decimals=0, step=1.0, suffix="%")
        self._sl_theme_op.value_changed.connect(self._on_theme_changed)
        tf.addRow("透明", self._sl_theme_op)

        self._chk_theme_exif = QCheckBox("附带 EXIF 拍摄参数")
        self._chk_theme_exif.toggled.connect(self._on_theme_changed)
        tf.addRow(self._chk_theme_exif)

        self._chk_theme_sig = QCheckBox("附带个人签名")
        self._chk_theme_sig.toggled.connect(self._on_theme_changed)
        tf.addRow(self._chk_theme_sig)

        self._chk_theme_quartz_in = QCheckBox("印在照片右下角")
        self._chk_theme_quartz_in.toggled.connect(self._on_theme_changed)
        tf.addRow(self._chk_theme_quartz_in)
        lay.addWidget(self._theme_fields_box)

        # Focused AI Blueprint Component Editor (Selected Element FIRST, global settings collapsible!)
        self._ai_custom_box = QWidget()
        ai_lay = QVBoxLayout(self._ai_custom_box)
        ai_lay.setContentsMargins(0, 2, 0, 0)
        ai_lay.setSpacing(8)

        # Compact single-row AI header (removes redundant duplicate banner)
        ai_hdr = QHBoxLayout()
        ai_hdr.setSpacing(6)
        self._lbl_ai_bp_name = QLabel("✨ AI 蓝图")
        self._lbl_ai_bp_name.setStyleSheet("color:#E2C088; font-weight:600; font-size:12px;")
        btn_ai_open = QPushButton("✨ AI 对话微调")
        btn_ai_open.setObjectName("compactButton")
        btn_ai_open.clicked.connect(self.open_ai_studio_requested.emit)
        ai_hdr.addWidget(self._lbl_ai_bp_name, 1)
        ai_hdr.addWidget(btn_ai_open)
        ai_lay.addLayout(ai_hdr)

        # Active element picker (automatically synced when clicking any element on canvas!)
        el_sel_row = QHBoxLayout()
        el_sel_row.setSpacing(5)
        self._cb_ai_el = QComboBox()
        self._cb_ai_el.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cb_ai_el.setMinimumContentsLength(8)
        self._cb_ai_el.currentIndexChanged.connect(self._on_ai_element_selected)
        self._chk_ai_el_en = QCheckBox("显示")
        self._chk_ai_el_en.toggled.connect(self._on_ai_element_edited)
        self._btn_ai_el_del = QPushButton("删")
        self._btn_ai_el_del.setObjectName("subtleButton")
        self._btn_ai_el_del.setFixedWidth(34)
        self._btn_ai_el_del.setStyleSheet("padding:2px 4px;")
        self._btn_ai_el_del.setToolTip("删除当前选中的水印元素")
        self._btn_ai_el_del.clicked.connect(self._on_ai_element_deleted)
        el_sel_row.addWidget(self._cb_ai_el, 1)
        el_sel_row.addWidget(self._chk_ai_el_en)
        el_sel_row.addWidget(self._btn_ai_el_del)
        ai_lay.addLayout(el_sel_row)

        self._ai_el_form_box = QWidget()
        ef = QFormLayout(self._ai_el_form_box)
        ef.setContentsMargins(0, 2, 0, 0)
        ef.setSpacing(8)

        self._lbl_ai_el_text = QLabel("文案")
        self._ed_ai_el_text = QLineEdit()
        self._ed_ai_el_text.setToolTip("支持动态占位符：{{model}} {{brand}} {{lens}} {{focal}} {{aperture}} {{shutter}} {{iso}} {{date}} {{exif}} {{signature}}")
        self._ed_ai_el_text.textChanged.connect(self._on_ai_element_edited)
        ef.addRow(self._lbl_ai_el_text, self._ed_ai_el_text)

        self._lbl_ai_el_font = QLabel("字体")
        font_sub = QHBoxLayout()
        font_sub.setSpacing(6)
        self._cb_ai_el_font = QComboBox()
        for fkey in VALID_FONT_STYLES:
            self._cb_ai_el_font.addItem(FONT_STYLE_LABELS.get(fkey, fkey), fkey)
        self._cb_ai_el_font.currentIndexChanged.connect(self._on_ai_element_edited)
        self._chk_ai_el_bold = QCheckBox("粗体")
        self._chk_ai_el_bold.toggled.connect(self._on_ai_element_edited)
        self._chk_ai_el_shadow = QCheckBox("投影")
        self._chk_ai_el_shadow.toggled.connect(self._on_ai_element_edited)
        font_sub.addWidget(self._cb_ai_el_font, 1)
        font_sub.addWidget(self._chk_ai_el_bold)
        font_sub.addWidget(self._chk_ai_el_shadow)
        self._ai_el_font_wrap = QWidget()
        font_sub.setContentsMargins(0, 0, 0, 0)
        self._ai_el_font_wrap.setLayout(font_sub)
        ef.addRow(self._lbl_ai_el_font, self._ai_el_font_wrap)

        self._lbl_ai_el_size = QLabel("字号/尺寸")
        self._sl_ai_el_size = AcrSlider(0.5, 40.0, 2.2, decimals=1, step=0.2, suffix="%")
        self._sl_ai_el_size.value_changed.connect(self._on_ai_element_edited)
        ef.addRow(self._lbl_ai_el_size, self._sl_ai_el_size)

        self._lbl_ai_el_color = QLabel("颜色")
        self._col_ai_el = ColorButton("#1A1A1A")
        self._col_ai_el.color_changed.connect(self._on_ai_element_edited)
        ef.addRow(self._lbl_ai_el_color, self._col_ai_el)

        self._sl_ai_el_op = AcrSlider(5.0, 100.0, 100.0, decimals=0, step=1.0, suffix="%")
        self._sl_ai_el_op.value_changed.connect(self._on_ai_element_edited)
        ef.addRow("透明", self._sl_ai_el_op)

        self._lbl_ai_el_align = QLabel("对齐")
        self._cb_ai_el_align = QComboBox()
        self._cb_ai_el_align.addItem("左对齐", "left")
        self._cb_ai_el_align.addItem("居中", "center")
        self._cb_ai_el_align.addItem("右对齐", "right")
        self._cb_ai_el_align.currentIndexChanged.connect(self._on_ai_element_edited)
        ef.addRow(self._lbl_ai_el_align, self._cb_ai_el_align)

        self._cb_ai_el_region = QComboBox()
        for rkey in VALID_REGIONS:
            self._cb_ai_el_region.addItem(REGION_LABELS.get(rkey, rkey), rkey)
        self._cb_ai_el_region.currentIndexChanged.connect(self._on_ai_element_edited)
        ef.addRow("区域", self._cb_ai_el_region)

        self._lbl_ai_el_x = QLabel("X 位置")
        self._sl_ai_el_x = AcrSlider(-20.0, 120.0, 50.0, decimals=1, step=0.5, suffix="%")
        self._sl_ai_el_x.value_changed.connect(self._on_ai_element_edited)
        ef.addRow(self._lbl_ai_el_x, self._sl_ai_el_x)

        self._lbl_ai_el_y = QLabel("Y 位置")
        self._sl_ai_el_y = AcrSlider(-20.0, 120.0, 50.0, decimals=1, step=0.5, suffix="%")
        self._sl_ai_el_y.value_changed.connect(self._on_ai_element_edited)
        ef.addRow(self._lbl_ai_el_y, self._sl_ai_el_y)

        ai_lay.addWidget(self._ai_el_form_box)

        # Collapsible global blueprint controls (keeps per-element editing uncluttered!)
        self._btn_ai_global_toggle = QPushButton("▸ 整体缩放与边框装饰（展开）")
        self._btn_ai_global_toggle.setObjectName("subtleButton")
        self._btn_ai_global_toggle.setCheckable(True)
        self._btn_ai_global_toggle.toggled.connect(self._on_ai_global_toggle)
        ai_lay.addWidget(self._btn_ai_global_toggle)

        self._ai_global_box = QWidget()
        ai_global = QFormLayout(self._ai_global_box)
        ai_global.setContentsMargins(0, 2, 0, 0)
        ai_global.setSpacing(8)
        self._sl_ai_scale = AcrSlider(40.0, 220.0, 100.0, decimals=0, step=2.0, suffix="%")
        self._sl_ai_scale.value_changed.connect(self._on_ai_global_changed)
        ai_global.addRow("整体缩放", self._sl_ai_scale)

        self._sl_ai_op = AcrSlider(10.0, 100.0, 100.0, decimals=0, step=1.0, suffix="%")
        self._sl_ai_op.value_changed.connect(self._on_ai_global_changed)
        ai_global.addRow("整体透明", self._sl_ai_op)

        self._sl_ai_ox = AcrSlider(-30.0, 30.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_ai_oy = AcrSlider(-30.0, 30.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_ai_ox.value_changed.connect(self._on_ai_global_changed)
        self._sl_ai_oy.value_changed.connect(self._on_ai_global_changed)
        ai_global.addRow("整体 X 移", self._sl_ai_ox)
        ai_global.addRow("整体 Y 移", self._sl_ai_oy)

        self._cb_ai_deco = QComboBox()
        self._cb_ai_deco.addItem("无装饰边框", "none")
        self._cb_ai_deco.addItem("中式双细线", "double_line")
        self._cb_ai_deco.addItem("邮票锯齿边", "postage_stamp")
        self._cb_ai_deco.addItem("登机牌票根", "ticket_card")
        self._cb_ai_deco.currentIndexChanged.connect(self._on_ai_global_changed)
        ai_global.addRow("边框装饰", self._cb_ai_deco)
        self._ai_global_box.setVisible(False)
        ai_lay.addWidget(self._ai_global_box)

        lay.addWidget(self._ai_custom_box)
        lay.addStretch(1)
        return w

    # ---------------- Multi-Selection Page ----------------
    def _build_multi_select_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(10)
        self._lbl_multi_summary = QLabel("已选中多个组件。")
        self._lbl_multi_summary.setObjectName("infoPill")
        self._lbl_multi_summary.setWordWrap(True)
        lay.addWidget(self._lbl_multi_summary)
        lay.addStretch(1)
        return w

    def _on_ai_global_toggle(self, checked: bool) -> None:
        self._ai_global_box.setVisible(checked)
        self._btn_ai_global_toggle.setText("▾ 整体缩放与边框装饰（收起）" if checked else "▸ 整体缩放与边框装饰（展开）")

    def _refresh_theme_field_labels(self, style: str) -> None:
        is_ai = style == "ai_custom"
        active = style != "none" and not is_ai
        self._theme_hint.setVisible(style == "none")
        self._theme_fields_box.setVisible(active)
        self._ai_custom_box.setVisible(is_ai)
        self._film_chips_box.setVisible(style == "film35mm")
        if is_ai:
            self._sync_ai_blueprint_inspector()
            return
        if not active:
            return

        show_title = True
        show_sub = True
        show_num = False
        show_exif = True
        show_sig = False
        show_quartz = False

        if style == "natgeo":
            self._lbl_theme_title.setText("刊头文字")
            self._ed_theme_title.setPlaceholderText("默认 NATIONAL GEOGRAPHIC")
            self._lbl_theme_sub.setText("地点年份")
            self._ed_theme_sub.setPlaceholderText("如 YUNNAN, CHINA · 2026（留空自动取日期）")
        elif style == "film35mm":
            self._lbl_theme_title.setText("胶片型号")
            self._ed_theme_title.setPlaceholderText("如 KODAK PORTRA 400")
            self._lbl_theme_sub.setText("片边代码")
            self._ed_theme_sub.setPlaceholderText("如 5052  EM 400")
            self._lbl_theme_num.setText("胶片帧号")
            self._ed_theme_num.setPlaceholderText("如 24A")
            show_num = True
        elif style == "cinema":
            self._lbl_theme_title.setText("中文主字幕")
            self._ed_theme_title.setPlaceholderText("输入电影中文字幕")
            self._lbl_theme_sub.setText("英文副字幕")
            self._ed_theme_sub.setPlaceholderText("输入英文副字幕（可选）")
            self._lbl_theme_num.setText("录制时间码")
            self._ed_theme_num.setPlaceholderText("如 00:14:28:12")
            show_num = True
        elif style == "museum":
            self._lbl_theme_title.setText("作品标题")
            self._ed_theme_title.setPlaceholderText("如 光影纪事 · 静谧时刻")
            self._lbl_theme_sub.setText("补充说明")
            self._ed_theme_sub.setPlaceholderText("无 EXIF 时显示的右侧副标题（可选）")
            self._lbl_theme_num.setText("藏品编号")
            self._ed_theme_num.setPlaceholderText("如 NO. 024")
            show_num = True
            show_sig = True
        elif style == "quartz":
            show_title = False
            self._lbl_theme_sub.setText("日期文案")
            self._ed_theme_sub.setPlaceholderText("留空自动读取 EXIF 日期（如 '26  12  29）")
            show_exif = False
            show_quartz = True
        elif style == "viewfinder":
            self._lbl_theme_title.setText("左上标识")
            self._ed_theme_title.setPlaceholderText("如 [ RAW 14-BIT ]  ·  AF-S")
            show_sub = False
        elif style == "pantone":
            self._lbl_theme_title.setText("色卡标题")
            self._ed_theme_title.setPlaceholderText("默认 COLOR PALETTE")
            self._lbl_theme_sub.setText("无EXIF副标")
            self._ed_theme_sub.setPlaceholderText("无 EXIF 时显示的副标题（可选）")
        elif style == "chinese_scroll":
            self._lbl_theme_title.setText("竖排题字")
            self._ed_theme_title.setPlaceholderText("如 雪岭映碧湖")
            self._lbl_theme_sub.setText("竖排落款")
            self._ed_theme_sub.setPlaceholderText("如 丙午冬月  晚来榕摄")
            self._lbl_theme_num.setText("朱砂印文")
            self._ed_theme_num.setPlaceholderText("2~4字印文（如 晚来榕印）")
            show_num = True
            show_exif = False
        elif style == "music_player":
            self._lbl_theme_title.setText("歌名/作品")
            self._ed_theme_title.setPlaceholderText("如 山海与微风的黄昏")
            self._lbl_theme_sub.setText("歌手/作者")
            self._ed_theme_sub.setPlaceholderText("如 LIN JIAN WAN LAI RONG")
            self._lbl_theme_num.setText("播放进度")
            self._ed_theme_num.setPlaceholderText("如 01:24 / 03:48")
            show_num = True
        elif style == "postage_stamp":
            self._lbl_theme_title.setText("邮票抬头")
            self._ed_theme_title.setPlaceholderText("如 CHINA POST · YUNNAN")
            self._lbl_theme_sub.setText("左下副标")
            self._ed_theme_sub.setPlaceholderText("如 山河纪事")
            self._lbl_theme_num.setText("邮票面值")
            self._ed_theme_num.setPlaceholderText("如 80 FEN")
            show_num = True
        elif style == "boarding_pass":
            self._lbl_theme_title.setText("航线代码")
            self._ed_theme_title.setPlaceholderText("如 PEK  ✈  LJG")
            self._lbl_theme_sub.setText("票眉标题")
            self._ed_theme_sub.setPlaceholderText("如 BOARDING PASS · PHOTOGRAPHY LOG")
            self._lbl_theme_num.setText("票根编号")
            self._ed_theme_num.setPlaceholderText("如 FC · 2026 · 1229 · 024A")
            show_num = True
        elif style == "newspaper":
            self._lbl_theme_title.setText("报纸报头")
            self._ed_theme_title.setPlaceholderText("如 THE DAILY CHRONICLE")
            self._lbl_theme_sub.setText("新闻大标题")
            self._ed_theme_sub.setPlaceholderText("如 GOLDEN HOUR OVER THE ALPINE PEAK")
            self._lbl_theme_num.setText("刊号信息")
            self._ed_theme_num.setPlaceholderText("如 VOL. XXVI · NO. 363")
            show_num = True
        elif style == "magazine":
            self._lbl_theme_title.setText("杂志刊头")
            self._ed_theme_title.setPlaceholderText("如 KINFOLK / SOLITUDE / VOGUE")
            self._lbl_theme_sub.setText("专题导语")
            self._ed_theme_sub.setPlaceholderText("如 The Quiet Light of Alpine Winters")
            self._lbl_theme_num.setText("刊期栏")
            self._ed_theme_num.setPlaceholderText("如 ISSUE 09 / WINTER 2026")
            show_num = True

        self._lbl_theme_title.setVisible(show_title)
        self._ed_theme_title.setVisible(show_title)
        self._lbl_theme_sub.setVisible(show_sub)
        self._ed_theme_sub.setVisible(show_sub)
        self._lbl_theme_num.setVisible(show_num)
        self._ed_theme_num.setVisible(show_num)
        self._chk_theme_exif.setVisible(show_exif)
        self._chk_theme_sig.setVisible(show_sig)
        self._chk_theme_quartz_in.setVisible(show_quartz)

    def _apply_film_stock(self, stock: str) -> None:
        self._ed_theme_title.setText(stock)

    def _on_theme_style_selected(self) -> None:
        if self._syncing:
            return
        style = self._cb_theme_style.currentData() or "none"
        th = self._cfg.theme
        prev_style = th.style
        th.style = style
        defaults = {
            "natgeo": ("NATIONAL GEOGRAPHIC", "CHINA · 2026", "", "#111111"),
            "film35mm": ("KODAK PORTRA 400", "5052  EM 400", "24A", "#E79C3A"),
            "cinema": ("山海与微风之间，时间慢了下来。", "BETWEEN MOUNTAINS AND BREEZE, TIME STANDS STILL.", "00:14:28:12", "#F3E8C8"),
            "museum": ("光影纪事 · 静谧时刻", "", "NO. 024", "#9A855B"),
            "quartz": ("", "", "", "#FF4A1C"),
            "viewfinder": ("[ RAW 14-BIT ]  ·  AF-S", "", "", "#D4A359"),
            "pantone": ("COLOR PALETTE", "", "", "#1B1B1B"),
            "chinese_scroll": ("雪岭映碧湖", "丙午冬月  晚来榕摄", "晚来榕印", "#B62B23"),
            "music_player": ("山海与微风的黄昏", "LIN JIAN WAN LAI RONG", "01:24 / 03:48", "#E85A6A"),
            "postage_stamp": ("CHINA POST   ·   YUNNAN", "山河纪事", "80 FEN", "#8C3A2B"),
            "boarding_pass": ("PEK  ✈  LJG", "BOARDING PASS  ·  PHOTOGRAPHY LOG", "FC · 2026 · 1229 · 024A", "#1B1D22"),
            "newspaper": ("THE DAILY CHRONICLE", "GOLDEN HOUR OVER THE ALPINE PEAK", "VOL. XXVI  ·  NO. 363", "#1D1B18"),
            "magazine": ("KINFOLK", "The Quiet Light of Alpine Winters", "ISSUE 09   /   WINTER 2026", "#141414"),
        }
        if style != prev_style:
            # Drop legacy un-namespaced slot offsets so switching themes never inherits another theme's drag offset
            if isinstance(th.item_offsets, dict):
                th.item_offsets = {k: v for k, v in th.item_offsets.items() if ":" in str(k)}
        if style != prev_style and style in defaults:
            d_title, d_sub, d_num, d_col = defaults[style]
            self._syncing = True
            th.title, th.subtitle, th.frame_number, th.accent_color = d_title, d_sub, d_num, d_col
            self._ed_theme_title.setText(d_title)
            self._ed_theme_sub.setText(d_sub)
            self._ed_theme_num.setText(d_num)
            self._col_theme_accent.set_color(d_col, emit_signal=False)
            self._syncing = False
        self._refresh_theme_field_labels(style)
        self.config_changed.emit()

    def _on_theme_changed(self, *_args) -> None:
        if self._syncing:
            return
        th = self._cfg.theme
        th.style = self._cb_theme_style.currentData() or "none"
        th.title = self._ed_theme_title.text()
        th.subtitle = self._ed_theme_sub.text()
        th.frame_number = self._ed_theme_num.text()
        th.accent_color = self._col_theme_accent.color()
        th.opacity = self._sl_theme_op.value() / 100.0
        th.show_exif = self._chk_theme_exif.isChecked()
        th.show_signature = self._chk_theme_sig.isChecked()
        th.quartz_on_photo = self._chk_theme_quartz_in.isChecked()
        self.config_changed.emit()

    # ---------------- AI Custom Blueprint Live Editor ----------------
    def _ensure_ai_blueprint(self) -> dict:
        if not isinstance(self._cfg.theme.ai_blueprint, dict):
            self._cfg.theme.ai_blueprint = sanitize_blueprint(None)
        return self._cfg.theme.ai_blueprint

    def _sync_ai_blueprint_inspector(self) -> None:
        bp = self._ensure_ai_blueprint()
        was_sync = self._syncing
        self._syncing = True
        self._lbl_ai_bp_name.setText(f"✨ {bp.get('name', 'AI 创意水印')}")
        self._sl_ai_scale.set_value(float(bp.get("scale", 1.0)) * 100.0)
        self._sl_ai_op.set_value(float(self._cfg.theme.opacity) * 100.0)
        self._sl_ai_ox.set_value(float(bp.get("offset_x_pct", 0.0)))
        self._sl_ai_oy.set_value(float(bp.get("offset_y_pct", 0.0)))
        d_idx = self._cb_ai_deco.findData(bp.get("border_decoration", "none"))
        self._cb_ai_deco.setCurrentIndex(max(0, d_idx))

        prev_idx = self._cb_ai_el.currentIndex()
        self._cb_ai_el.clear()
        elements = bp.get("elements", [])
        for i, el in enumerate(elements):
            t_lbl = ELEMENT_TYPE_LABELS.get(el.get("type", ""), el.get("type", ""))
            self._cb_ai_el.addItem(f"{i + 1}. {el.get('name', t_lbl)} [{t_lbl}]", i)

        has_els = len(elements) > 0
        self._cb_ai_el.setEnabled(has_els)
        self._chk_ai_el_en.setEnabled(has_els)
        self._btn_ai_el_del.setEnabled(has_els)
        self._ai_el_form_box.setVisible(has_els)
        if has_els:
            sel = max(0, min(prev_idx if prev_idx >= 0 else 0, len(elements) - 1))
            self._cb_ai_el.setCurrentIndex(sel)
            self._load_ai_element_into_fields(elements[sel])
        self._syncing = was_sync

    def _load_ai_element_into_fields(self, el: dict) -> None:
        et = el.get("type", "")
        self._chk_ai_el_en.setChecked(bool(el.get("enabled", True)))
        r_idx = self._cb_ai_el_region.findData(el.get("region", "frame_bottom"))
        self._cb_ai_el_region.setCurrentIndex(max(0, r_idx))
        self._cb_ai_el_region.setEnabled(et not in ("sprockets", "corner_brackets"))

        has_text = et in ("text", "seal", "barcode")
        self._lbl_ai_el_text.setVisible(has_text)
        self._ed_ai_el_text.setVisible(has_text)
        if has_text:
            self._lbl_ai_el_text.setText("条码" if et == "barcode" else ("印文" if et == "seal" else "文案"))
            self._ed_ai_el_text.setText(str(el.get("seed" if et == "barcode" else "text", "")))

        is_text = et == "text"
        self._lbl_ai_el_font.setVisible(is_text)
        self._ai_el_font_wrap.setVisible(is_text)
        if is_text:
            f_idx = self._cb_ai_el_font.findData(el.get("font_style", "sans"))
            self._cb_ai_el_font.setCurrentIndex(max(0, f_idx))
            self._chk_ai_el_bold.setChecked(bool(el.get("bold", False)))
            self._chk_ai_el_shadow.setChecked(bool(el.get("shadow", False)))

        has_align = et in ("text", "brand_logo", "signature_image", "palette")
        self._lbl_ai_el_align.setVisible(has_align)
        self._cb_ai_el_align.setVisible(has_align)
        if has_align:
            a_idx = self._cb_ai_el_align.findData(el.get("align", "center"))
            self._cb_ai_el_align.setCurrentIndex(max(0, a_idx))

        has_size = et in ("text", "brand_logo", "signature_image", "circle", "seal", "svg", "rect")
        self._lbl_ai_el_size.setVisible(has_size)
        self._sl_ai_el_size.setVisible(has_size)
        if has_size:
            if et == "circle":
                self._lbl_ai_el_size.setText("圆半径")
                self._sl_ai_el_size.set_value(float(el.get("r_pct", 2.0)))
            elif et == "svg":
                self._lbl_ai_el_size.setText("图标宽度")
                self._sl_ai_el_size.set_value(float(el.get("w_pct", 10.0)))
            elif et == "rect":
                self._lbl_ai_el_size.setText("色带高度")
                self._sl_ai_el_size.set_value(float(el.get("h_pct", 6.0)))
            else:
                self._lbl_ai_el_size.setText("字号/尺寸")
                self._sl_ai_el_size.set_value(float(el.get("size_pct", 2.2)))

        has_col = et in ("text", "line", "brand_logo", "signature_image", "barcode", "sprockets", "corner_brackets", "seal", "rect", "circle") or (
            et == "svg" and bool(el.get("color"))
        )
        self._lbl_ai_el_color.setVisible(has_col)
        self._col_ai_el.setVisible(has_col)
        if has_col:
            c_val = el.get("color") or el.get("fill") or el.get("stroke") or "#1A1A1A"
            self._col_ai_el.set_color(str(c_val), emit_signal=False)

        self._sl_ai_el_op.set_value(float(el.get("opacity", 1.0)) * 100.0)

        has_xy = et not in ("sprockets", "corner_brackets", "line")
        self._lbl_ai_el_x.setVisible(has_xy)
        self._sl_ai_el_x.setVisible(has_xy)
        self._lbl_ai_el_y.setVisible(has_xy)
        self._sl_ai_el_y.setVisible(has_xy)
        if has_xy:
            self._sl_ai_el_x.set_value(float(el.get("x_pct", 50.0)))
            self._sl_ai_el_y.set_value(float(el.get("y_pct", 50.0)))

    def _on_ai_global_changed(self, *_args) -> None:
        if self._syncing:
            return
        bp = self._ensure_ai_blueprint()
        bp["scale"] = self._sl_ai_scale.value() / 100.0
        bp["offset_x_pct"] = self._sl_ai_ox.value()
        bp["offset_y_pct"] = self._sl_ai_oy.value()
        bp["border_decoration"] = self._cb_ai_deco.currentData() or "none"
        self._cfg.theme.opacity = self._sl_ai_op.value() / 100.0
        self.config_changed.emit()

    def _on_ai_element_selected(self) -> None:
        if self._syncing:
            return
        bp = self._ensure_ai_blueprint()
        elements = bp.get("elements", [])
        idx = self._cb_ai_el.currentIndex()
        if 0 <= idx < len(elements):
            self._syncing = True
            self._load_ai_element_into_fields(elements[idx])
            self._syncing = False
            el_id = str(elements[idx].get("id") or f"el_{idx}")
            self.component_focus_requested.emit(f"ai:{el_id}")

    def _on_ai_element_edited(self, *_args) -> None:
        if self._syncing:
            return
        bp = self._ensure_ai_blueprint()
        elements = bp.get("elements", [])
        idx = self._cb_ai_el.currentIndex()
        if not (0 <= idx < len(elements)):
            return
        el = elements[idx]
        et = el.get("type", "")
        el["enabled"] = self._chk_ai_el_en.isChecked()
        if et not in ("sprockets", "corner_brackets"):
            el["region"] = self._cb_ai_el_region.currentData() or el.get("region", "frame_bottom")
        if et == "barcode":
            el["seed"] = self._ed_ai_el_text.text()
        elif et in ("text", "seal"):
            el["text"] = self._ed_ai_el_text.text()
        if et == "text":
            el["font_style"] = self._cb_ai_el_font.currentData() or "sans"
            el["bold"] = self._chk_ai_el_bold.isChecked()
            el["shadow"] = self._chk_ai_el_shadow.isChecked()
        if et in ("text", "brand_logo", "signature_image", "palette"):
            el["align"] = self._cb_ai_el_align.currentData() or "center"
        if et == "circle":
            el["r_pct"] = self._sl_ai_el_size.value()
        elif et == "svg":
            old_w = max(0.5, float(el.get("w_pct", 10.0)))
            new_w = self._sl_ai_el_size.value()
            ratio = new_w / old_w
            el["w_pct"] = new_w
            el["h_pct"] = max(0.5, min(100.0, float(el.get("h_pct", 8.0)) * ratio))
        elif et == "rect":
            el["h_pct"] = self._sl_ai_el_size.value()
        elif et in ("text", "brand_logo", "signature_image", "seal"):
            el["size_pct"] = self._sl_ai_el_size.value()
        if et in ("rect", "circle"):
            if el.get("fill"):
                el["fill"] = self._col_ai_el.color()
            else:
                el["stroke"] = self._col_ai_el.color()
        elif et == "svg" and el.get("color"):
            el["color"] = self._col_ai_el.color()
        elif et in ("text", "line", "brand_logo", "signature_image", "barcode", "sprockets", "corner_brackets", "seal"):
            el["color"] = self._col_ai_el.color()
        el["opacity"] = self._sl_ai_el_op.value() / 100.0
        if et not in ("sprockets", "corner_brackets", "line"):
            el["x_pct"] = self._sl_ai_el_x.value()
            el["y_pct"] = self._sl_ai_el_y.value()
        self.config_changed.emit()

    def _on_ai_element_deleted(self) -> None:
        bp = self._ensure_ai_blueprint()
        elements = bp.get("elements", [])
        idx = self._cb_ai_el.currentIndex()
        if 0 <= idx < len(elements):
            elements.pop(idx)
            self._sync_ai_blueprint_inspector()
            self.config_changed.emit()
            self.component_focus_requested.emit("")

    def _populate_logo_combo(self) -> None:
        current = self._cb_brand_logo.currentData()
        self._cb_brand_logo.blockSignals(True)
        self._cb_brand_logo.clear()
        for label, key in get_logo_choices():
            self._cb_brand_logo.addItem(label, key)
        if current:
            idx = self._cb_brand_logo.findData(current)
            if idx >= 0:
                self._cb_brand_logo.setCurrentIndex(idx)
        self._cb_brand_logo.blockSignals(False)

    def _populate_font_combo(self, combo: QComboBox) -> None:
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for label, fam in self._fm.get_font_choices():
            combo.addItem(label, fam)
        if current:
            idx = combo.findData(current)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def select_theme_tab(self, active: bool) -> None:
        """Auto-focus the Theme/AI contextual view when applying a theme/AI preset."""
        if active:
            self._set_active_page(_PAGE_THEME)
        elif self._active_page == _PAGE_THEME:
            self._set_active_page(_PAGE_BRAND)

    def refresh_fonts(self) -> None:
        self._fm.rescan()
        for cb in (self._cb_brand_font, self._cb_exif_font, self._cb_sig_font):
            self._populate_font_combo(cb)

    def set_current_photo(self, photo: PhotoItem | None) -> None:
        self._current_photo = photo
        self._syncing = True
        self._ed_exif_photo_override.setEnabled(photo is not None)
        self._ed_exif_photo_override.setText(photo.manual_exif_override if photo else "")
        self._syncing = False

    def _refresh_brand_field_visibility(self) -> None:
        is_logo = self._rb_brand_logo.isChecked()
        self._lbl_brand_logo_row.setVisible(is_logo)
        self._brand_logo_wrap.setVisible(is_logo)
        self._chk_brand_preserve_color.setVisible(is_logo)
        self._lbl_brand_font.setVisible(not is_logo)
        self._cb_brand_font.setVisible(not is_logo)

    def sync_from_config(self, cfg: AppConfig) -> None:
        self._cfg = cfg
        self._syncing = True

        self._chk_brand_en.setChecked(cfg.brand.enabled)
        self._chk_exif_en.setChecked(cfg.exif.enabled)
        self._chk_sig_en.setChecked(cfg.signature.enabled)

        cur_order = tuple(normalize_watermark_order(cfg.watermark_order))
        ord_idx = self._cb_stack_order.findData(cur_order)
        self._cb_stack_order.setCurrentIndex(max(0, ord_idx))

        # Brand
        self._rb_brand_logo.setChecked(cfg.brand.style == "logo")
        self._rb_brand_text.setChecked(cfg.brand.style == "text")
        self._populate_logo_combo()
        logo_idx = self._cb_brand_logo.findData(cfg.brand.logo_choice or "auto")
        self._cb_brand_logo.setCurrentIndex(max(0, logo_idx))
        self._chk_brand_preserve_color.setChecked(cfg.brand.preserve_logo_color)
        self._anc_brand.set_anchor(cfg.brand.anchor)
        self._sl_brand_scale.set_value(cfg.brand.scale_pct)
        self._col_brand.set_color(cfg.brand.color, emit_signal=False)
        self._sl_brand_op.set_value(cfg.brand.opacity * 100.0)
        self._sl_brand_ox.set_value(cfg.brand.offset_x_pct)
        self._sl_brand_oy.set_value(cfg.brand.offset_y_pct)
        b_font = cfg.brand.font_family or self._fm.get_default_exif_font()
        idx = self._cb_brand_font.findData(b_font)
        if idx >= 0:
            self._cb_brand_font.setCurrentIndex(idx)
        self._ed_brand_manual.setText(cfg.brand.manual_brand)
        self._refresh_brand_field_visibility()

        # EXIF
        self._chk_model.setChecked(cfg.exif.show_model)
        self._chk_lens.setChecked(cfg.exif.show_lens)
        self._chk_focal.setChecked(cfg.exif.show_focal)
        self._chk_aperture.setChecked(cfg.exif.show_aperture)
        self._chk_shutter.setChecked(cfg.exif.show_shutter)
        self._chk_iso.setChecked(cfg.exif.show_iso)
        self._chk_date.setChecked(cfg.exif.show_date)
        sep_idx = self._cb_exif_sep.findData(cfg.exif.separator)
        if sep_idx >= 0:
            self._cb_exif_sep.setCurrentIndex(sep_idx)
        e_font = cfg.exif.font_family or self._fm.get_default_exif_font()
        e_idx = self._cb_exif_font.findData(e_font)
        if e_idx >= 0:
            self._cb_exif_font.setCurrentIndex(e_idx)
        self._anc_exif.set_anchor(cfg.exif.anchor)
        self._sl_exif_scale.set_value(cfg.exif.scale_pct)
        self._sl_exif_ls.set_value(getattr(cfg.exif, "letter_spacing_pct", 110.0))
        self._col_exif.set_color(cfg.exif.color, emit_signal=False)
        self._sl_exif_op.set_value(cfg.exif.opacity * 100.0)
        self._sl_exif_ox.set_value(cfg.exif.offset_x_pct)
        self._sl_exif_oy.set_value(cfg.exif.offset_y_pct)
        self._ed_exif_fallback.setText(cfg.exif.manual_fallback_text)

        # Signature
        self._rb_sig_text.setChecked(cfg.signature.mode == "text")
        self._rb_sig_img.setChecked(cfg.signature.mode == "image")
        self._sig_text_box.setVisible(cfg.signature.mode == "text")
        self._sig_img_box.setVisible(cfg.signature.mode == "image")
        self._ed_sig_text.setText(cfg.signature.text)
        s_font = cfg.signature.font_family or self._fm.get_default_signature_font()
        s_idx = self._cb_sig_font.findData(s_font)
        if s_idx >= 0:
            self._cb_sig_font.setCurrentIndex(s_idx)
        self._ed_sig_img_path.setText(cfg.signature.image_path)
        self._chk_sig_tint.setChecked(cfg.signature.tint_image)
        self._anc_sig.set_anchor(cfg.signature.anchor)
        self._sl_sig_scale.set_value(cfg.signature.scale_pct)
        self._col_sig.set_color(cfg.signature.color, emit_signal=False)
        self._sl_sig_op.set_value(cfg.signature.opacity * 100.0)
        self._sl_sig_ox.set_value(cfg.signature.offset_x_pct)
        self._sl_sig_oy.set_value(cfg.signature.offset_y_pct)

        # Theme Watermark
        th = cfg.theme
        th_idx = self._cb_theme_style.findData(th.style or "none")
        self._cb_theme_style.setCurrentIndex(max(0, th_idx))
        self._ed_theme_title.setText(th.title)
        self._ed_theme_sub.setText(th.subtitle)
        self._ed_theme_num.setText(th.frame_number)
        default_accent = {
            "natgeo": "#111111",
            "film35mm": "#E79C3A",
            "cinema": "#F3E8C8",
            "museum": "#9A855B",
            "quartz": "#FF4A1C",
            "viewfinder": "#D4A359",
            "pantone": "#1B1B1B",
            "chinese_scroll": "#B62B23",
            "music_player": "#E85A6A",
            "postage_stamp": "#8C3A2B",
            "boarding_pass": "#1B1D22",
            "newspaper": "#1D1B18",
            "magazine": "#141414",
        }.get(th.style, "#D4A359")
        self._col_theme_accent.set_color(th.accent_color or default_accent, emit_signal=False)
        self._sl_theme_op.set_value(th.opacity * 100.0)
        self._chk_theme_exif.setChecked(th.show_exif)
        self._chk_theme_sig.setChecked(th.show_signature)
        self._chk_theme_quartz_in.setChecked(th.quartz_on_photo)
        self._refresh_theme_field_labels(th.style or "none")
        self._update_order_visibility()

        self._syncing = False

    def _on_quick_toggles(self) -> None:
        if self._syncing:
            return
        self._cfg.brand.enabled = self._chk_brand_en.isChecked()
        self._cfg.exif.enabled = self._chk_exif_en.isChecked()
        self._cfg.signature.enabled = self._chk_sig_en.isChecked()
        self._update_order_visibility()
        self.config_changed.emit()

    def _on_stack_order_changed(self) -> None:
        if self._syncing:
            return
        data = self._cb_stack_order.currentData()
        if data:
            self._cfg.watermark_order = list(data)
            self.config_changed.emit()

    def _on_brand_changed(self, *_args) -> None:
        if self._syncing:
            return
        b = self._cfg.brand
        b.style = "logo" if self._rb_brand_logo.isChecked() else "text"
        self._refresh_brand_field_visibility()
        b.logo_choice = self._cb_brand_logo.currentData() or "auto"
        b.preserve_logo_color = self._chk_brand_preserve_color.isChecked()
        b.anchor = self._anc_brand.anchor()
        b.scale_pct = self._sl_brand_scale.value()
        b.color = self._col_brand.color()
        b.opacity = self._sl_brand_op.value() / 100.0
        b.offset_x_pct = self._sl_brand_ox.value()
        b.offset_y_pct = self._sl_brand_oy.value()
        b.font_family = self._cb_brand_font.currentData() or ""
        b.manual_brand = self._ed_brand_manual.text()
        self.config_changed.emit()

    def _on_exif_changed(self, *_args) -> None:
        if self._syncing:
            return
        e = self._cfg.exif
        e.show_model = self._chk_model.isChecked()
        e.show_lens = self._chk_lens.isChecked()
        e.show_focal = self._chk_focal.isChecked()
        e.show_aperture = self._chk_aperture.isChecked()
        e.show_shutter = self._chk_shutter.isChecked()
        e.show_iso = self._chk_iso.isChecked()
        e.show_date = self._chk_date.isChecked()
        e.separator = self._cb_exif_sep.currentData() or "   "
        e.font_family = self._cb_exif_font.currentData() or ""
        e.anchor = self._anc_exif.anchor()
        e.scale_pct = self._sl_exif_scale.value()
        e.letter_spacing_pct = self._sl_exif_ls.value()
        e.color = self._col_exif.color()
        e.opacity = self._sl_exif_op.value() / 100.0
        e.offset_x_pct = self._sl_exif_ox.value()
        e.offset_y_pct = self._sl_exif_oy.value()
        e.manual_fallback_text = self._ed_exif_fallback.text()
        self.config_changed.emit()

    def _on_photo_exif_override_changed(self, text: str) -> None:
        if self._syncing or self._current_photo is None:
            return
        self._current_photo.manual_exif_override = text
        self.config_changed.emit()

    def _on_sig_changed(self, *_args) -> None:
        if self._syncing:
            return
        s = self._cfg.signature
        s.mode = "text" if self._rb_sig_text.isChecked() else "image"
        self._sig_text_box.setVisible(s.mode == "text")
        self._sig_img_box.setVisible(s.mode == "image")
        s.text = self._ed_sig_text.text()
        s.font_family = self._cb_sig_font.currentData() or ""
        s.image_path = self._ed_sig_img_path.text().strip()
        s.tint_image = self._chk_sig_tint.isChecked()
        s.anchor = self._anc_sig.anchor()
        s.scale_pct = self._sl_sig_scale.value()
        s.color = self._col_sig.color()
        s.opacity = self._sl_sig_op.value() / 100.0
        s.offset_x_pct = self._sl_sig_ox.value()
        s.offset_y_pct = self._sl_sig_oy.value()
        self.config_changed.emit()

    def _import_logo(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "导入品牌图标文件", "", "图标文件 (*.svg *.png)"
        )
        if not path_str:
            return
        key = import_user_logo(Path(path_str))
        if key:
            self._populate_logo_combo()
            idx = self._cb_brand_logo.findData(key)
            if idx >= 0:
                self._cb_brand_logo.setCurrentIndex(idx)
            self._rb_brand_logo.setChecked(True)

    def _import_font(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "导入字体文件", "", "字体文件 (*.ttf *.otf *.ttc)"
        )
        if not path_str:
            return
        family = self._fm.import_user_font(Path(path_str))
        if family:
            self.refresh_fonts()
            idx = self._cb_sig_font.findData(family)
            if idx >= 0:
                self._cb_sig_font.setCurrentIndex(idx)

    def _pick_signature_png(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "选择透明底 PNG 签名图", "", "PNG 透明图片 (*.png)"
        )
        if path_str:
            self._ed_sig_img_path.setText(path_str)
