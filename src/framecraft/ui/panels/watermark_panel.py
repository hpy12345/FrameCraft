"""Three independent watermark layers panel with ACR-style smooth sliders + manual input."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from framecraft.core.font_manager import FontManager
from framecraft.core.logo_manager import get_logo_choices, import_user_logo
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


class WatermarkPanel(QGroupBox):
    config_changed = Signal()

    def __init__(
        self,
        config: AppConfig,
        font_manager: FontManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("水印系统", parent)
        self._cfg = config
        self._fm = font_manager
        self._current_photo: PhotoItem | None = None
        self._syncing = False

        root = QVBoxLayout(self)
        root.setSpacing(11)
        root.setContentsMargins(12, 14, 12, 14)

        toggle_bar = QHBoxLayout()
        toggle_bar.setSpacing(8)
        self._chk_brand_en = QCheckBox("相机品牌")
        self._chk_exif_en = QCheckBox("相机参数")
        self._chk_sig_en = QCheckBox("个人签名")
        self._chk_brand_en.toggled.connect(self._on_quick_toggles)
        self._chk_exif_en.toggled.connect(self._on_quick_toggles)
        self._chk_sig_en.toggled.connect(self._on_quick_toggles)
        toggle_bar.addWidget(self._chk_brand_en)
        toggle_bar.addWidget(self._chk_exif_en)
        toggle_bar.addWidget(self._chk_sig_en)
        toggle_bar.addStretch(1)
        root.addLayout(toggle_bar)

        order_row = QHBoxLayout()
        order_row.setSpacing(6)
        lbl_order = QLabel("同位顺序")
        lbl_order.setObjectName("mutedLabel")
        self._cb_stack_order = QComboBox()
        self._cb_stack_order.setToolTip("当多个水印处于同一位置时，从上到下的排布顺序")
        for label, order_list in WATERMARK_ORDER_OPTIONS:
            self._cb_stack_order.addItem(label, tuple(order_list))
        self._cb_stack_order.currentIndexChanged.connect(self._on_stack_order_changed)
        order_row.addWidget(lbl_order)
        order_row.addWidget(self._cb_stack_order, 1)
        root.addLayout(order_row)

        self._tabs = QTabWidget()
        self._tabs.setObjectName("watermarkSubTabs")
        self._tabs.setDocumentMode(True)
        self._tabs.setUsesScrollButtons(False)
        self._tabs.tabBar().setExpanding(True)
        self._tabs.tabBar().setDrawBase(False)
        self._tabs.addTab(self._build_brand_tab(), "品牌")
        self._tabs.addTab(self._build_exif_tab(), "参数")
        self._tabs.addTab(self._build_signature_tab(), "签名")
        self._tabs.addTab(self._build_theme_tab(), "特色")
        self._tabs.setCurrentIndex(0)
        root.addWidget(self._tabs)

        self.sync_from_config(config)

    # ---------------- Brand Tab ----------------
    def _build_brand_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(12, 16, 12, 12)
        form.setSpacing(10)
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
        self._cb_brand_logo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._cb_brand_logo.setMinimumContentsLength(10)
        self._cb_brand_logo.setMaxVisibleItems(18)
        self._populate_logo_combo()
        self._cb_brand_logo.currentIndexChanged.connect(self._on_brand_changed)
        btn_import_logo = QPushButton("导入图标")
        btn_import_logo.setToolTip("导入自定义 SVG / PNG 品牌图标")
        btn_import_logo.clicked.connect(self._import_logo)
        logo_row.addWidget(self._cb_brand_logo, 1)
        logo_row.addWidget(btn_import_logo)
        form.addRow("图标选择", logo_row)

        self._chk_brand_preserve_color = QCheckBox("彩色图标保持原色")
        self._chk_brand_preserve_color.toggled.connect(self._on_brand_changed)
        form.addRow(self._chk_brand_preserve_color)

        self._anc_brand = AnchorSelector("frame_top_center")
        self._anc_brand.anchor_changed.connect(self._on_brand_changed)
        form.addRow("定位", self._anc_brand)

        self._sl_brand_scale = AcrSlider(0.8, 10.0, 2.3, decimals=1, step=0.1, suffix="%")
        self._sl_brand_scale.value_changed.connect(self._on_brand_changed)
        form.addRow("大小", self._sl_brand_scale)

        self._col_brand = ColorButton("#1A1A1A")
        self._col_brand.color_changed.connect(self._on_brand_changed)
        form.addRow("颜色", self._col_brand)

        self._sl_brand_op = AcrSlider(5.0, 100.0, 92.0, decimals=0, step=1.0, suffix="%")
        self._sl_brand_op.value_changed.connect(self._on_brand_changed)
        form.addRow("不透明度", self._sl_brand_op)

        self._sl_brand_ox = AcrSlider(-40.0, 40.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_brand_oy = AcrSlider(-40.0, 40.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_brand_ox.value_changed.connect(self._on_brand_changed)
        self._sl_brand_oy.value_changed.connect(self._on_brand_changed)
        form.addRow("X 微调", self._sl_brand_ox)
        form.addRow("Y 微调", self._sl_brand_oy)

        self._cb_brand_font = QComboBox()
        self._cb_brand_font.setMaxVisibleItems(16)
        self._cb_brand_font.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._cb_brand_font.setMinimumContentsLength(10)
        self._populate_font_combo(self._cb_brand_font)
        self._cb_brand_font.currentIndexChanged.connect(self._on_brand_changed)
        form.addRow("文字字体", self._cb_brand_font)

        self._ed_brand_manual = QLineEdit()
        self._ed_brand_manual.setPlaceholderText("留空自动读 EXIF，或手动填入 (如 Leica)")
        self._ed_brand_manual.textChanged.connect(self._on_brand_changed)
        form.addRow("手动品牌", self._ed_brand_manual)
        return w

    # ---------------- EXIF Tab ----------------
    def _build_exif_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(11)

        fields_box = QGridLayout()
        fields_box.setHorizontalSpacing(10)
        fields_box.setVerticalSpacing(6)
        self._chk_model = QCheckBox("品牌机型")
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
        fields_box.addWidget(self._chk_aperture, 1, 0)
        fields_box.addWidget(self._chk_shutter, 1, 1)
        fields_box.addWidget(self._chk_iso, 1, 2)
        fields_box.addWidget(self._chk_date, 2, 0)
        lay.addLayout(fields_box)

        form = QFormLayout()
        form.setSpacing(8)

        self._cb_exif_sep = QComboBox()
        for label, sep in SEPARATOR_OPTIONS:
            self._cb_exif_sep.addItem(label, sep)
        self._cb_exif_sep.currentIndexChanged.connect(self._on_exif_changed)
        form.addRow("参数间隔", self._cb_exif_sep)

        self._cb_exif_font = QComboBox()
        self._cb_exif_font.setMaxVisibleItems(16)
        self._cb_exif_font.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._cb_exif_font.setMinimumContentsLength(10)
        self._populate_font_combo(self._cb_exif_font)
        self._cb_exif_font.currentIndexChanged.connect(self._on_exif_changed)
        form.addRow("字体", self._cb_exif_font)

        self._anc_exif = AnchorSelector("frame_bottom_center")
        self._anc_exif.anchor_changed.connect(self._on_exif_changed)
        form.addRow("定位", self._anc_exif)

        self._sl_exif_scale = AcrSlider(0.8, 6.0, 1.85, decimals=2, step=0.05, suffix="%")
        self._sl_exif_scale.value_changed.connect(self._on_exif_changed)
        form.addRow("字号", self._sl_exif_scale)

        self._sl_exif_ls = AcrSlider(95.0, 150.0, 110.0, decimals=0, step=1.0, suffix="%")
        self._sl_exif_ls.value_changed.connect(self._on_exif_changed)
        form.addRow("字符字距", self._sl_exif_ls)

        self._col_exif = ColorButton("#1A1A1A")
        self._col_exif.color_changed.connect(self._on_exif_changed)
        form.addRow("颜色", self._col_exif)

        self._sl_exif_op = AcrSlider(5.0, 100.0, 92.0, decimals=0, step=1.0, suffix="%")
        self._sl_exif_op.value_changed.connect(self._on_exif_changed)
        form.addRow("不透明度", self._sl_exif_op)

        self._sl_exif_ox = AcrSlider(-40.0, 40.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_exif_oy = AcrSlider(-40.0, 40.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_exif_ox.value_changed.connect(self._on_exif_changed)
        self._sl_exif_oy.value_changed.connect(self._on_exif_changed)
        form.addRow("X 微调", self._sl_exif_ox)
        form.addRow("Y 微调", self._sl_exif_oy)

        self._ed_exif_photo_override = QLineEdit()
        self._ed_exif_photo_override.setPlaceholderText("仅覆盖当前照片参数文字")
        self._ed_exif_photo_override.textChanged.connect(self._on_photo_exif_override_changed)
        form.addRow("当前图覆盖", self._ed_exif_photo_override)

        self._ed_exif_fallback = QLineEdit()
        self._ed_exif_fallback.setPlaceholderText("照片缺失 EXIF 时显示的兜底文字")
        self._ed_exif_fallback.textChanged.connect(self._on_exif_changed)
        form.addRow("无EXIF兜底", self._ed_exif_fallback)

        lay.addLayout(form)
        return w

    # ---------------- Signature Tab ----------------
    def _build_signature_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(11)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        self._rb_sig_text = QRadioButton("文字签名")
        self._rb_sig_img = QRadioButton("PNG 签名图")
        self._rb_sig_img.setToolTip("导入透明底 PNG 签名图片")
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
        tf.setSpacing(11)
        self._ed_sig_text = QLineEdit()
        self._ed_sig_text.setPlaceholderText("输入个人签名文字")
        self._ed_sig_text.textChanged.connect(self._on_sig_changed)
        tf.addRow("签名文案", self._ed_sig_text)

        font_row = QHBoxLayout()
        font_row.setSpacing(6)
        self._cb_sig_font = QComboBox()
        self._cb_sig_font.setMaxVisibleItems(16)
        self._cb_sig_font.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._cb_sig_font.setMinimumContentsLength(10)
        self._populate_font_combo(self._cb_sig_font)
        self._cb_sig_font.currentIndexChanged.connect(self._on_sig_changed)
        btn_import_font = QPushButton("导入字体")
        btn_import_font.setToolTip("导入本地 TTF/OTF 字体（放入程序同级 assets/fonts/ 可自动加载）")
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
        self._anc_sig = AnchorSelector("frame_bottom_center")
        self._anc_sig.anchor_changed.connect(self._on_sig_changed)
        common.addRow("定位", self._anc_sig)

        self._sl_sig_scale = AcrSlider(1.0, 12.0, 3.2, decimals=1, step=0.1, suffix="%")
        self._sl_sig_scale.value_changed.connect(self._on_sig_changed)
        common.addRow("字号/缩放", self._sl_sig_scale)

        self._col_sig = ColorButton("#1A1A1A")
        self._col_sig.color_changed.connect(self._on_sig_changed)
        common.addRow("颜色", self._col_sig)

        self._sl_sig_op = AcrSlider(5.0, 100.0, 95.0, decimals=0, step=1.0, suffix="%")
        self._sl_sig_op.value_changed.connect(self._on_sig_changed)
        common.addRow("不透明度", self._sl_sig_op)

        self._sl_sig_ox = AcrSlider(-40.0, 40.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_sig_oy = AcrSlider(-40.0, 40.0, 0.0, decimals=1, step=0.2, suffix="%")
        self._sl_sig_ox.value_changed.connect(self._on_sig_changed)
        self._sl_sig_oy.value_changed.connect(self._on_sig_changed)
        common.addRow("X 微调", self._sl_sig_ox)
        common.addRow("Y 微调", self._sl_sig_oy)
        lay.addLayout(common)
        return w

    # ---------------- Theme Watermark Tab ----------------
    def _build_theme_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(11)

        top_form = QFormLayout()
        top_form.setSpacing(10)
        self._cb_theme_style = QComboBox()
        for label, key in THEME_STYLE_OPTIONS:
            self._cb_theme_style.addItem(label, key)
        self._cb_theme_style.currentIndexChanged.connect(self._on_theme_style_selected)
        top_form.addRow("主题样式", self._cb_theme_style)
        lay.addLayout(top_form)

        self._theme_hint = QLabel("可在上方「样式预设」一键切换国家地理、胶片齿孔、电影字幕、美术馆展签、发光日期、取景器、潘通色卡、中式卷轴、音乐唱片、邮票、登机牌、报纸或杂志封面。")
        self._theme_hint.setObjectName("infoPill")
        self._theme_hint.setWordWrap(True)
        lay.addWidget(self._theme_hint)

        # Quick film stock chips (shown for film35mm)
        self._film_chips_box = QWidget()
        fc_grid = QGridLayout(self._film_chips_box)
        fc_grid.setContentsMargins(0, 0, 0, 2)
        fc_grid.setSpacing(6)
        for idx, stock in enumerate(FILM_STOCK_PRESETS):
            btn = QPushButton(stock)
            btn.setObjectName("compactButton")
            btn.clicked.connect(lambda _c=False, s=stock: self._apply_film_stock(s))
            fc_grid.addWidget(btn, idx // 2, idx % 2)
        lay.addWidget(self._film_chips_box)

        self._theme_fields_box = QWidget()
        tf = QFormLayout(self._theme_fields_box)
        tf.setContentsMargins(0, 0, 0, 0)
        tf.setSpacing(10)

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
        tf.addRow("点缀配色", self._col_theme_accent)

        self._sl_theme_op = AcrSlider(10.0, 100.0, 100.0, decimals=0, step=1.0, suffix="%")
        self._sl_theme_op.value_changed.connect(self._on_theme_changed)
        tf.addRow("不透明度", self._sl_theme_op)

        self._chk_theme_exif = QCheckBox("自动附带 EXIF 拍摄参数")
        self._chk_theme_exif.toggled.connect(self._on_theme_changed)
        tf.addRow(self._chk_theme_exif)

        self._chk_theme_sig = QCheckBox("附带个人签名（支持文字与 PNG 签名）")
        self._chk_theme_sig.toggled.connect(self._on_theme_changed)
        tf.addRow(self._chk_theme_sig)

        self._chk_theme_quartz_in = QCheckBox("印在照片右下角（还原真实胶片机背）")
        self._chk_theme_quartz_in.toggled.connect(self._on_theme_changed)
        tf.addRow(self._chk_theme_quartz_in)

        lay.addWidget(self._theme_fields_box)
        lay.addStretch(1)
        return w

    def _refresh_theme_field_labels(self, style: str) -> None:
        active = style != "none"
        self._theme_hint.setVisible(not active)
        self._theme_fields_box.setVisible(active)
        self._film_chips_box.setVisible(style == "film35mm")
        if not active:
            return

        # Default visibility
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
        """Auto-focus the '特色' tab when applying a theme preset, or return to '品牌' when leaving."""
        if active:
            self._tabs.setCurrentIndex(3)
        elif self._tabs.currentIndex() == 3:
            self._tabs.setCurrentIndex(0)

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

        self._syncing = False

    def _on_quick_toggles(self) -> None:
        if self._syncing:
            return
        self._cfg.brand.enabled = self._chk_brand_en.isChecked()
        self._cfg.exif.enabled = self._chk_exif_en.isChecked()
        self._cfg.signature.enabled = self._chk_sig_en.isChecked()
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
