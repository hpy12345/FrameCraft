"""Main desktop window: 3-tab pro darkroom inspector, per-photo independent editing, selective checkbox export."""

from __future__ import annotations

import copy
import queue
from collections import OrderedDict
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon, QImage, QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from framecraft import __app_name__, __app_name_en__, __version__
from framecraft.core.ai_client import encode_pil_image_data_url
from framecraft.core.canvas_elements import align_selected_elements, apply_canvas_delta_to_config
from framecraft.core.color_mgmt import generate_photo_color_schemes
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import compute_frame_margins
from framecraft.core.image_service import ImageService
from framecraft.core.renderer import (
    PhotoRenderer,
    build_blur_background_qpixmap,
    compose_preview_with_stamps,
    is_frame_dark,
)
from framecraft.models.ai_blueprint import apply_ai_response_to_config, snapshot_config_for_ai
from framecraft.models.config import (
    AppConfig,
    BrandWatermarkConfig,
    ExifWatermarkConfig,
    FrameConfig,
    SignatureWatermarkConfig,
    ThemeWatermarkConfig,
    _filter_kwargs,
    extract_visual_dict,
    normalize_watermark_order,
    resolve_photo_config,
)
from framecraft.models.photo_item import PhotoItem
from framecraft.models.presets import DEFAULT_GALLERY_PRESET_NAME, PresetManager, StylePreset
from framecraft.paths import get_app_icon_path
from framecraft.ui.ai_studio_dialog import AiWatermarkDialog
from framecraft.ui.panels.export_panel import BatchExportDialog, ExportPanel
from framecraft.ui.panels.frame_panel import FramePanel
from framecraft.ui.panels.preset_bar import StylePresetBar
from framecraft.ui.panels.watermark_panel import WatermarkPanel
from framecraft.ui.photo_list import PhotoListPanel
from framecraft.ui.preview_canvas import PreviewCanvas
from framecraft.ui.widgets.wheel_guard import install_wheel_guard

PREVIEW_MAX_EDGE = 1200


def _preview_target_size(photo: PhotoItem, max_edge: int = PREVIEW_MAX_EDGE) -> tuple[int, int]:
    w = max(1, photo.width)
    h = max(1, photo.height)
    scale = min(1.0, float(max_edge) / float(max(w, h)))
    return max(1, round(w * scale)), max(1, round(h * scale))


def _wrap_tab_scroll(widget: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setObjectName("inspectorTabScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    container = QWidget()
    container.setObjectName("inspectorTabScrollContent")
    lay = QVBoxLayout(container)
    lay.setContentsMargins(6, 10, 6, 12)
    lay.setSpacing(8)
    lay.addWidget(widget)
    lay.addStretch(1)
    scroll.setWidget(container)
    return scroll


class MainWindow(QMainWindow):
    def __init__(
        self,
        font_manager: FontManager,
        config: AppConfig,
        *,
        persist_settings: bool = True,
        preset_manager: PresetManager | None = None,
    ) -> None:
        super().__init__()
        self._fm = font_manager
        self._global_cfg = config
        self._active_cfg = config
        self._cfg = config  # Backwards-compatible alias pointing to active config
        self._preset_mgr = preset_manager if preset_manager is not None else PresetManager()
        self._renderer = PhotoRenderer(font_manager)
        self._photos: list[PhotoItem] = []
        self._current_index: int = -1
        self._skip_close_confirm: bool = False
        self._persist_settings_on_close: bool = persist_settings
        self._closing: bool = False
        self._scope_syncing: bool = False
        self._ai_dialog: AiWatermarkDialog | None = None
        self._last_preview_layout = None
        self._auto_color_idx: int = 0
        self._auto_color_photo_key: str = ""
        self._undo_stack: list[dict] = []
        self._redo_stack: list[dict] = []
        self._max_undo: int = 60
        self._last_visual_snapshot: dict = extract_visual_dict(self._active_cfg)

        # Generous 24-photo main-thread QPixmap LRU cache + single-entry blur bg cache
        self._pixmap_cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._max_pixmap_cache = 24
        self._prefetch_in_flight: set[str] = set()
        self._blur_bg_cache: tuple[tuple, QPixmap] | None = None

        # Single priority-ordered daemon worker (preview > import > thumbs > prefetch; 0 cross-thread Qt calls)
        self._image_service = ImageService()
        self._thumb_gen = 0
        self._preview_req_id = 0
        self._pending_reset_fit = False
        self._pending_load_photo: PhotoItem | None = None

        self._ensure_default_fonts(self._global_cfg)
        self._initial_default_sig_font = self._fm.get_default_signature_font()

        self.setWindowTitle(f"{__app_name__} · {__app_name_en__} v{__version__}")
        icon_path = get_app_icon_path()
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1460, 890)
        self.setMinimumSize(1120, 680)

        # Ultra-responsive 8ms coalescer for 120-FPS slider dragging
        self._overlay_timer = QTimer(self)
        self._overlay_timer.setSingleShot(True)
        self._overlay_timer.setInterval(8)
        self._overlay_timer.timeout.connect(self._refresh_scene_overlay)

        # 450ms undo coalescer merges continuous slider/keyboard edits into one clean Ctrl+Z step
        self._undo_commit_timer = QTimer(self)
        self._undo_commit_timer.setSingleShot(True)
        self._undo_commit_timer.setInterval(450)
        self._undo_commit_timer.timeout.connect(self._commit_undo_snapshot)

        # 15ms switch coalescer drops intermediate uncached clicks during fast scrolling/tapping
        self._switch_timer = QTimer(self)
        self._switch_timer.setSingleShot(True)
        self._switch_timer.setInterval(15)
        self._switch_timer.timeout.connect(self._dispatch_pending_preview_load)

        # Queue poller draining background results on main thread
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(16)
        self._poll_timer.timeout.connect(self._drain_messages)
        self._poll_timer.start()

        self._build_toolbar()
        self._build_body()
        self._build_statusbar()
        self._sync_scope_ui()
        load_warn = getattr(self._global_cfg, "_load_warning", "")
        if load_warn:
            self._show_status_toast(f"⚠ {load_warn}")

    def _ensure_default_fonts(self, cfg: AppConfig) -> None:
        if not cfg.signature.font_family:
            cfg.signature.font_family = self._fm.get_default_signature_font()
        if not cfg.exif.font_family:
            cfg.exif.font_family = self._fm.get_default_exif_font()
        if not cfg.brand.font_family:
            cfg.brand.font_family = self._fm.get_default_exif_font()

    def _build_toolbar(self) -> None:
        tb = QToolBar("主工具栏")
        tb.setMovable(False)
        self.addToolBar(tb)

        btn_add_files = QPushButton("导入照片")
        btn_add_files.clicked.connect(self._import_files)
        btn_add_dir = QPushButton("导入文件夹")
        btn_add_dir.clicked.connect(self._import_folder)

        btn_fit = QPushButton("适应")
        btn_fit.setToolTip("缩放至适应窗口（双击空白画布同样生效）")
        btn_fit.clicked.connect(lambda: self._canvas.fit_to_window())
        btn_100 = QPushButton("100%")
        btn_100.clicked.connect(lambda: self._canvas.set_zoom_actual())
        btn_zin = QPushButton("＋")
        btn_zin.setFixedWidth(32)
        btn_zin.clicked.connect(lambda: self._canvas.zoom_step(1.2))
        btn_zout = QPushButton("－")
        btn_zout.setFixedWidth(32)
        btn_zout.clicked.connect(lambda: self._canvas.zoom_step(1.0 / 1.2))

        self._btn_undo = QPushButton("↩")
        self._btn_undo.setObjectName("subtleButton")
        self._btn_undo.setFixedWidth(32)
        self._btn_undo.setEnabled(False)
        self._btn_undo.setToolTip("撤销上一步视觉调整 (Ctrl+Z)")
        self._btn_undo.clicked.connect(self.undo_visual_change)

        self._btn_redo = QPushButton("↪")
        self._btn_redo.setObjectName("subtleButton")
        self._btn_redo.setFixedWidth(32)
        self._btn_redo.setEnabled(False)
        self._btn_redo.setToolTip("重做视觉调整 (Ctrl+Shift+Z / Ctrl+Y)")
        self._btn_redo.clicked.connect(self.redo_visual_change)

        btn_ai = QPushButton("✨ AI 复刻")
        btn_ai.setToolTip("上传参考图或文字描述，接入 AI API 快速生成并多轮微调可编辑水印")
        btn_ai.setStyleSheet(
            "QPushButton { border:1px solid #8A6B3A; background-color:#262118; color:#F2D49E; font-weight:600; }"
            "QPushButton:hover { background-color:#332A1C; border-color:#D4A359; }"
        )
        btn_ai.clicked.connect(self._open_ai_studio)

        self._btn_toolbar_export = QPushButton("开始批量导出")
        self._btn_toolbar_export.setObjectName("primaryButton")
        self._btn_toolbar_export.clicked.connect(self._start_batch_export)

        tb.addWidget(btn_add_files)
        tb.addWidget(btn_add_dir)
        tb.addSeparator()
        tb.addWidget(btn_fit)
        tb.addWidget(btn_100)
        tb.addWidget(btn_zout)
        tb.addWidget(btn_zin)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)

        tb.addWidget(self._btn_undo)
        tb.addWidget(self._btn_redo)
        tb.addSeparator()
        tb.addWidget(btn_ai)
        tb.addWidget(self._btn_toolbar_export)

    def _build_scope_bar(self) -> QFrame:
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background-color:#1D1D23; border:1px solid #2A2A34; border-radius:9px; }"
            "QLabel { border:none; background:transparent; }"
            "QRadioButton { border:none; background:transparent; }"
        )
        lay = QHBoxLayout(card)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(10)

        lbl = QLabel("范围")
        lbl.setObjectName("mutedLabel")

        self._rb_scope_global = QRadioButton("全局同步")
        self._rb_scope_global.setToolTip("编辑全局参数；从「仅当前照片」切回此项将清除当前照片的独立参数")
        self._rb_scope_single = QRadioButton("仅当前照片")
        self._rb_scope_single.setToolTip("开启后，对画框与水印的所有调整仅作用于当前照片")
        self._scope_group = QButtonGroup(self)
        self._scope_group.addButton(self._rb_scope_global)
        self._scope_group.addButton(self._rb_scope_single)
        self._rb_scope_global.setChecked(True)
        self._rb_scope_global.toggled.connect(self._on_scope_toggled)

        lay.addWidget(lbl)
        lay.addWidget(self._rb_scope_global)
        lay.addWidget(self._rb_scope_single)
        lay.addStretch(1)
        self._scope_card = card
        return card

    def _build_body(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # Left filmstrip column
        self._photo_list = PhotoListPanel(image_service=self._image_service)
        self._photo_list.setMinimumWidth(256)
        self._photo_list.setMaximumWidth(332)
        self._photo_list.photo_selected.connect(lambda row: self._select_photo(row, reset_fit=True))
        self._photo_list.files_dropped.connect(self._add_paths)
        self._photo_list.remove_requested.connect(self._remove_photo)
        self._photo_list.remove_checked_requested.connect(self._remove_checked_photos)
        self._photo_list.clear_requested.connect(self._clear_photos)
        self._photo_list.export_selection_changed.connect(self._on_export_selection_changed)

        # Center darkroom canvas
        self._canvas = PreviewCanvas()
        self._canvas.files_dropped.connect(self._add_paths)
        self._canvas.zoom_changed.connect(self._on_zoom_changed)
        self._canvas.selection_changed.connect(self._on_canvas_selection_changed)
        self._canvas.elements_dragged.connect(self._on_canvas_elements_dragged)
        self._canvas.drag_finished.connect(self._on_canvas_drag_finished)

        # Right pro darkroom inspector (compact header + contextual inspector tabs)
        right_panel = QWidget()
        right_panel.setMinimumWidth(388)
        right_panel.setMaximumWidth(464)
        right_panel.setStyleSheet("QWidget#inspectorRoot { background-color:#16161B; }")
        right_panel.setObjectName("inspectorRoot")
        right_lay = QVBoxLayout(right_panel)
        right_lay.setContentsMargins(10, 8, 10, 10)
        right_lay.setSpacing(7)

        right_lay.addWidget(self._build_scope_bar())

        self._preset_bar = StylePresetBar(self._preset_mgr, self._active_cfg)
        self._preset_bar.preset_applied.connect(self._apply_preset)
        self._preset_bar.status_message.connect(self._show_status_toast)
        self._preset_bar.reset_defaults_requested.connect(self._reset_defaults)
        right_lay.addWidget(self._preset_bar)

        self._frame_panel = FramePanel(self._active_cfg.frame)
        self._frame_panel.config_changed.connect(self._on_config_changed)
        self._frame_panel.auto_color_requested.connect(self._apply_auto_color_scheme)

        self._watermark_panel = WatermarkPanel(self._active_cfg, self._fm)
        self._watermark_panel.config_changed.connect(self._on_config_changed)
        self._watermark_panel.open_ai_studio_requested.connect(self._open_ai_studio)
        self._watermark_panel.component_focus_requested.connect(self._on_panel_focus_requested)
        self._watermark_panel.align_requested.connect(self._on_align_requested)

        self._export_panel = ExportPanel(self._global_cfg.export)
        self._export_panel.config_changed.connect(self._on_export_config_changed)

        self._inspector_tabs = QTabWidget()
        self._inspector_tabs.setObjectName("mainInspectorTabs")
        self._inspector_tabs.setDocumentMode(True)
        self._inspector_tabs.setUsesScrollButtons(False)
        self._inspector_tabs.tabBar().setExpanding(True)
        self._inspector_tabs.tabBar().setDrawBase(False)
        self._inspector_tabs.addTab(_wrap_tab_scroll(self._frame_panel), "画框")
        self._inspector_tabs.addTab(_wrap_tab_scroll(self._watermark_panel), "水印")
        self._inspector_tabs.addTab(_wrap_tab_scroll(self._export_panel), "导出")
        self._inspector_tabs.setCurrentIndex(0)
        right_lay.addWidget(self._inspector_tabs, 1)

        self._wheel_guard = install_wheel_guard(right_panel)

        splitter.addWidget(self._photo_list)
        splitter.addWidget(self._canvas)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([272, 764, 424])

        self.setCentralWidget(splitter)

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self._status_photo = QLabel("就绪 · 拖拽照片即可开始")
        self._status_scope = QLabel("全局模式")
        self._status_scope.setStyleSheet("color:#9A9AA6;")
        self._status_zoom = QLabel("100%")
        sb.addWidget(self._status_photo, 1)
        sb.addPermanentWidget(self._status_scope)
        sb.addPermanentWidget(QLabel("  |  "))
        sb.addPermanentWidget(self._status_zoom)

    def _show_status_toast(self, text: str) -> None:
        clean = (text or "").replace("\n", " ").strip()
        if len(clean) > 48:
            clean = clean[:47] + "…"
        self.statusBar().showMessage(clean, 3000)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        fw = QApplication.focusWidget()

        if ctrl and key == Qt.Key.Key_Z and not isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
            if shift:
                self.redo_visual_change()
            else:
                self.undo_visual_change()
            event.accept()
            return
        if ctrl and key == Qt.Key.Key_Y and not isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
            self.redo_visual_change()
            event.accept()
            return

        if key == Qt.Key.Key_Escape and self._canvas.selected_ids():
            self._canvas.clear_selection(emit_signal=True)
            event.accept()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right):
            if not isinstance(fw, (QLineEdit, QAbstractSpinBox, QComboBox, QTextEdit, QPlainTextEdit, QAbstractSlider)):
                sel_ids = self._canvas.selected_ids()
                if sel_ids and self._last_preview_layout is not None:
                    step_frac = 0.01 if shift else 0.0025
                    cw = float(max(1, self._last_preview_layout.canvas_w))
                    ch = float(max(1, self._last_preview_layout.canvas_h))
                    dx = (-cw * step_frac) if key == Qt.Key.Key_Left else ((cw * step_frac) if key == Qt.Key.Key_Right else 0.0)
                    dy = (-ch * step_frac) if key == Qt.Key.Key_Up else ((ch * step_frac) if key == Qt.Key.Key_Down else 0.0)
                    self._on_canvas_elements_dragged(sel_ids, dx, dy)
                    self._undo_commit_timer.start()
                    event.accept()
                    return
                delta = -1 if key in (Qt.Key.Key_Up, Qt.Key.Key_Left) else 1
                self._step_photo(delta)
                event.accept()
                return
        super().keyPressEvent(event)

    # ---------------- Global Undo / Redo & Auto Color ----------------
    def _update_undo_buttons(self) -> None:
        if hasattr(self, "_btn_undo"):
            self._btn_undo.setEnabled(bool(self._undo_stack))
        if hasattr(self, "_btn_redo"):
            self._btn_redo.setEnabled(bool(self._redo_stack))

    def _reset_undo_baseline(self) -> None:
        self._undo_commit_timer.stop()
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._last_visual_snapshot = extract_visual_dict(self._active_cfg)
        self._update_undo_buttons()

    def _commit_undo_snapshot(self) -> None:
        self._undo_commit_timer.stop()
        cur = extract_visual_dict(self._active_cfg)
        if cur != self._last_visual_snapshot:
            self._undo_stack.append(copy.deepcopy(self._last_visual_snapshot))
            if len(self._undo_stack) > self._max_undo:
                self._undo_stack.pop(0)
            self._redo_stack.clear()
            self._last_visual_snapshot = cur
            self._update_undo_buttons()

    def _restore_visual_snapshot(self, snap: dict) -> None:
        self._undo_commit_timer.stop()
        self._active_cfg.frame = FrameConfig(**_filter_kwargs(FrameConfig, snap.get("frame")))
        self._active_cfg.brand = BrandWatermarkConfig(**_filter_kwargs(BrandWatermarkConfig, snap.get("brand")))
        self._active_cfg.exif = ExifWatermarkConfig(**_filter_kwargs(ExifWatermarkConfig, snap.get("exif")))
        self._active_cfg.signature = SignatureWatermarkConfig(
            **_filter_kwargs(SignatureWatermarkConfig, snap.get("signature"))
        )
        self._active_cfg.theme = ThemeWatermarkConfig(**copy.deepcopy(_filter_kwargs(ThemeWatermarkConfig, snap.get("theme"))))
        self._active_cfg.watermark_order = normalize_watermark_order(snap.get("watermark_order"))
        self._ensure_default_fonts(self._active_cfg)
        self._persist_active_override_if_needed()
        self._frame_panel.sync_from_config(self._active_cfg.frame)
        self._frame_panel.update_photo_readout(self._current_photo(), self._active_cfg.theme.style)
        self._watermark_panel.sync_from_config(self._active_cfg)
        self._refresh_scene_overlay(reset_fit=False)
        self._last_visual_snapshot = extract_visual_dict(self._active_cfg)
        self._update_undo_buttons()

    def undo_visual_change(self) -> bool:
        self._commit_undo_snapshot()
        if not self._undo_stack:
            self._show_status_toast("已到达最早一步，无可撤销操作")
            return False
        cur = extract_visual_dict(self._active_cfg)
        prev = self._undo_stack.pop()
        self._redo_stack.append(cur)
        self._restore_visual_snapshot(prev)
        self._show_status_toast(f"↩ 已撤销（还可撤回 {len(self._undo_stack)} 步）")
        return True

    def redo_visual_change(self) -> bool:
        if not self._redo_stack:
            self._show_status_toast("无可重做操作")
            return False
        cur = extract_visual_dict(self._active_cfg)
        nxt = self._redo_stack.pop()
        self._undo_stack.append(cur)
        self._restore_visual_snapshot(nxt)
        self._show_status_toast(f"↪ 已重做（还可重做 {len(self._redo_stack)} 步）")
        return True

    def _apply_auto_color_scheme(self) -> None:
        photo = self._current_photo()
        if photo is None:
            self._show_status_toast("请先导入并选中一张照片，再使用「随图取色」")
            return
        schemes = generate_photo_color_schemes(photo.path)
        if not schemes:
            return
        pkey = str(photo.path)
        if pkey != self._auto_color_photo_key:
            self._auto_color_photo_key = pkey
            self._auto_color_idx = 0
        scheme = schemes[self._auto_color_idx % len(schemes)]
        shown_idx = (self._auto_color_idx % len(schemes)) + 1
        self._auto_color_idx = (self._auto_color_idx + 1) % len(schemes)

        self._commit_undo_snapshot()
        self._active_cfg.frame.enabled = True
        self._active_cfg.frame.style = "solid"
        self._active_cfg.frame.color = scheme["frame_color"]
        self._active_cfg.brand.color = scheme["text_color"]
        self._active_cfg.exif.color = scheme["text_color"]
        self._active_cfg.signature.color = scheme["text_color"]
        if self._active_cfg.theme.style not in ("none", "ai_custom"):
            self._active_cfg.theme.accent_color = scheme["accent_color"]

        self._persist_active_override_if_needed()
        self._frame_panel.sync_from_config(self._active_cfg.frame)
        self._watermark_panel.sync_from_config(self._active_cfg)
        self._refresh_scene_overlay(reset_fit=False)
        self._commit_undo_snapshot()
        self._show_status_toast(
            f"✨ 随图取色 ({shown_idx}/{len(schemes)})：{scheme['name']} · 画框 {scheme['frame_color']} / 文字 {scheme['text_color']}"
        )

    def _current_photo(self) -> PhotoItem | None:
        if 0 <= self._current_index < len(self._photos):
            return self._photos[self._current_index]
        return None

    def _bind_active_config(self, cfg: AppConfig) -> None:
        self._ensure_default_fonts(cfg)
        self._active_cfg = cfg
        self._cfg = cfg
        self._preset_bar.set_config(cfg)
        self._frame_panel.sync_from_config(cfg.frame)
        self._frame_panel.update_photo_readout(self._current_photo(), cfg.theme.style)
        self._watermark_panel.sync_from_config(cfg)
        self._reset_undo_baseline()

    def _sync_scope_ui(self) -> None:
        photo = self._current_photo()
        has_photo = photo is not None
        is_single = bool(photo is not None and photo.has_override)

        self._scope_syncing = True
        self._rb_scope_single.setEnabled(has_photo)
        self._rb_scope_single.setChecked(is_single)
        self._rb_scope_global.setChecked(not is_single)
        self._scope_syncing = False

        if is_single:
            self._scope_card.setStyleSheet(
                "QFrame { background-color:#262118; border:1px solid #8A6B3A; border-radius:9px; }"
                "QLabel { border:none; background:transparent; color:#F2D49E; }"
                "QRadioButton { border:none; background:transparent; }"
            )
            self._status_scope.setText("● 独立微调中")
            self._status_scope.setStyleSheet("color:#E3B874; font-weight:600;")
        else:
            self._scope_card.setStyleSheet(
                "QFrame { background-color:#1D1D23; border:1px solid #2A2A34; border-radius:9px; }"
                "QLabel { border:none; background:transparent; }"
                "QRadioButton { border:none; background:transparent; }"
            )
            self._status_scope.setText("全局模式")
            self._status_scope.setStyleSheet("color:#9A9AA6;")

    def _on_scope_toggled(self) -> None:
        if self._scope_syncing:
            return
        photo = self._current_photo()
        if photo is None:
            self._sync_scope_ui()
            return

        if self._rb_scope_single.isChecked():
            if not photo.has_override:
                photo.override_config = extract_visual_dict(self._global_cfg)
            ov_cfg = resolve_photo_config(photo, self._global_cfg)
            self._bind_active_config(ov_cfg)
            self._photo_list.refresh_row(self._current_index)
            self._sync_scope_ui()
            self._show_status_toast(f"已开启独立微调：{photo.display_name}")
        else:
            self._revert_current_photo_to_global()

    def _revert_current_photo_to_global(self) -> None:
        photo = self._current_photo()
        if photo is None:
            return
        if photo.has_override:
            photo.override_config = None
            self._photo_list.refresh_row(self._current_index)
        self._bind_active_config(self._global_cfg)
        self._sync_scope_ui()
        self._refresh_scene_overlay(reset_fit=False)
        self._show_status_toast(f"已恢复全局参数：{photo.display_name}")

    def _persist_active_override_if_needed(self) -> None:
        photo = self._current_photo()
        if photo is not None and photo.has_override and self._active_cfg is not self._global_cfg:
            photo.override_config = extract_visual_dict(self._active_cfg)

    def _on_export_selection_changed(self, checked: int, total: int) -> None:
        if total > 0:
            self._btn_toolbar_export.setText(f"开始批量导出 ({checked}/{total})")
        else:
            self._btn_toolbar_export.setText("开始批量导出")

    def _step_photo(self, delta: int) -> None:
        if not self._photos:
            return
        new_idx = max(0, min(len(self._photos) - 1, self._current_index + delta))
        if new_idx != self._current_index:
            self._photo_list.set_current_row(new_idx)

    def _import_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择照片",
            "",
            "图片文件 (*.jpg *.jpeg *.png *.tif *.tiff)",
        )
        if files:
            self._add_paths([Path(f) for f in files])

    def _import_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择包含照片的文件夹")
        if folder:
            self._add_paths([Path(folder)])

    def _add_paths(self, raw_paths: list[Path]) -> None:
        if not raw_paths or self._closing:
            return
        existing = {str(p.path.absolute()).lower() for p in self._photos}
        exclude_dirs: list[Path] = []
        out_dir_str = (self._global_cfg.export.output_dir or "").strip()
        if out_dir_str:
            exclude_dirs.append(Path(out_dir_str))
        self._status_photo.setText("正在扫描并读取照片信息...")
        self._image_service.request_import(raw_paths, existing, exclude_dirs=exclude_dirs)

    def _drain_messages(self) -> None:
        """Process fast-lane previews first, then a bounded slice of background results per 16ms tick."""
        latest_preview: tuple[int, str, int, int, bytes | None] | None = None
        while True:
            try:
                latest_preview = self._image_service.preview_results.get_nowait()
            except queue.Empty:
                break
        if latest_preview is not None:
            req_id, path_str, w, h, raw_bytes = latest_preview
            if raw_bytes is None:
                if req_id == self._preview_req_id:
                    self._canvas.set_loading_hint("")
                    self._status_photo.setText(f"预览加载失败：{Path(path_str).name}")
            else:
                qimg = QImage(raw_bytes, w, h, w * 3, QImage.Format.Format_RGB888)
                pm = QPixmap.fromImage(qimg)
                self._put_cached_pixmap(path_str, pm)
                if req_id == self._preview_req_id and 0 <= self._current_index < len(self._photos):
                    cur_photo = self._photos[self._current_index]
                    if str(cur_photo.path) == path_str:
                        self._canvas.set_loading_hint("")
                        self._canvas.set_base_photo_pixmap(pm)
                        self._refresh_scene_overlay(reset_fit=self._pending_reset_fit)
                        self._schedule_adjacent_prefetch(self._current_index)

        prefetch_handled = 0
        thumb_handled = 0
        for _ in range(8):
            try:
                kind, payload = self._image_service.results.get_nowait()
            except queue.Empty:
                break

            if kind == "import_batch":
                items, done, total = payload
                existing_keys = {str(p.path.absolute()).lower() for p in self._photos}
                unique_items = []
                for it in items:
                    k = str(it.path.absolute()).lower()
                    if k not in existing_keys:
                        existing_keys.add(k)
                        unique_items.append(it)
                if unique_items:
                    was_empty = len(self._photos) == 0
                    self._photos.extend(unique_items)
                    self._photo_list.append_photos(unique_items, select_first_if_empty=True)
                    if was_empty and self._photos:
                        self._select_photo(0, reset_fit=True)
                self._status_photo.setText(f"正在导入照片 ({done}/{total})...")

            elif kind == "import_done":
                added, failed = payload
                if added == 0 and not failed:
                    self._status_photo.setText("未发现新的可导入照片")
                elif 0 <= self._current_index < len(self._photos):
                    self._update_status_for_photo(self._photos[self._current_index])
                    self._schedule_adjacent_prefetch(self._current_index)
                if failed:
                    QMessageBox.warning(
                        self,
                        "部分图片无法读取",
                        "以下文件读取失败，已跳过：\n" + "\n".join(failed[:8]),
                    )

            elif kind == "thumb":
                gen, path_str, w, h, raw_bytes = payload
                if gen != self._thumb_gen or raw_bytes is None:
                    continue
                qimg = QImage(raw_bytes, w, h, w * 3, QImage.Format.Format_RGB888)
                pm = QPixmap.fromImage(qimg)
                self._photo_list.set_thumbnail(path_str, pm)
                thumb_handled += 1
                if thumb_handled >= 2:
                    break

            elif kind == "prefetch":
                gen, path_str, w, h, raw_bytes = payload
                self._prefetch_in_flight.discard(path_str)
                if gen != self._thumb_gen:
                    continue
                if raw_bytes is not None and path_str not in self._pixmap_cache:
                    qimg = QImage(raw_bytes, w, h, w * 3, QImage.Format.Format_RGB888)
                    pm = QPixmap.fromImage(qimg)
                    self._put_cached_pixmap(path_str, pm)
                    if 0 <= self._current_index < len(self._photos):
                        if str(self._photos[self._current_index].path) == path_str:
                            self._canvas.set_loading_hint("")
                            self._canvas.set_base_photo_pixmap(pm)
                            self._refresh_scene_overlay(reset_fit=self._pending_reset_fit)
                prefetch_handled += 1
                if prefetch_handled >= 1:
                    break

    def _put_cached_pixmap(self, key: str, pm: QPixmap) -> None:
        self._pixmap_cache[key] = pm
        self._pixmap_cache.move_to_end(key)
        while len(self._pixmap_cache) > self._max_pixmap_cache:
            self._pixmap_cache.popitem(last=False)

    def _schedule_adjacent_prefetch(self, center_idx: int) -> None:
        if self._closing or not self._photos:
            return
        for n_idx in (center_idx + 1, center_idx - 1):
            if not (0 <= n_idx < len(self._photos)):
                continue
            target = self._photos[n_idx].path
            key = str(target)
            if key in self._pixmap_cache or key in self._prefetch_in_flight:
                continue
            self._prefetch_in_flight.add(key)
            self._image_service.request_prefetch(target, PREVIEW_MAX_EDGE)

    def _remove_rows_by_indices(self, rows: list[int]) -> None:
        valid = sorted({i for i in rows if 0 <= i < len(self._photos)})
        if not valid:
            return
        if len(valid) >= len(self._photos):
            self._clear_photos()
            return
        for row in reversed(valid):
            removed = self._photos.pop(row)
            key = str(removed.path)
            self._pixmap_cache.pop(key, None)
            self._prefetch_in_flight.discard(key)
            if self._blur_bg_cache is not None and self._blur_bg_cache[0][0] == key:
                self._blur_bg_cache = None
        next_row = min(valid[0], len(self._photos) - 1)
        self._photo_list.remove_rows(valid, next_select=next_row)
        self._select_photo(next_row, reset_fit=True)

    def _remove_checked_photos(self) -> None:
        checked_rows = [i for i, p in enumerate(self._photos) if p.export_selected]
        self._remove_rows_by_indices(checked_rows)

    def _remove_photo(self, row: int) -> None:
        if not (0 <= row < len(self._photos)):
            return
        removed = self._photos.pop(row)
        self._pixmap_cache.pop(str(removed.path), None)
        if self._blur_bg_cache is not None and self._blur_bg_cache[0][0] == str(removed.path):
            self._blur_bg_cache = None
        if not self._photos:
            self._current_index = -1
            self._thumb_gen = self._image_service.reset_thumb_generation()
            self._photo_list.set_photos([], 0)
            self._canvas.clear_preview()
            self._bind_active_config(self._global_cfg)
            self._sync_scope_ui()
            self._frame_panel.update_photo_readout(None)
            self._watermark_panel.set_current_photo(None)
            self._export_panel.update_filename_preview(None)
            self._status_photo.setText("就绪 · 拖拽照片即可开始")
            return
        next_row = min(row, len(self._photos) - 1)
        self._photo_list.remove_row(row, next_select=next_row)
        self._select_photo(next_row, reset_fit=True)

    def _clear_photos(self) -> None:
        self._photos.clear()
        self._current_index = -1
        self._pixmap_cache.clear()
        self._prefetch_in_flight.clear()
        self._blur_bg_cache = None
        self._renderer.clear_cache()
        self._thumb_gen = self._image_service.reset_thumb_generation()
        self._photo_list.set_photos([], 0)
        self._canvas.clear_preview()
        self._bind_active_config(self._global_cfg)
        self._sync_scope_ui()
        self._frame_panel.update_photo_readout(None)
        self._watermark_panel.set_current_photo(None)
        self._export_panel.update_filename_preview(None)
        self._status_photo.setText("就绪 · 拖拽照片即可开始")

    def _select_photo(self, row: int, reset_fit: bool = False) -> None:
        if not (0 <= row < len(self._photos)):
            return
        self._current_index = row
        photo = self._photos[row]

        # Bind either this photo's independent override config or the global config
        if photo.has_override:
            self._bind_active_config(resolve_photo_config(photo, self._global_cfg))
        elif self._active_cfg is not self._global_cfg:
            self._bind_active_config(self._global_cfg)
        self._sync_scope_ui()

        self._frame_panel.update_photo_readout(photo, self._active_cfg.theme.style)
        self._watermark_panel.set_current_photo(photo)
        self._export_panel.update_filename_preview(photo)
        self._request_photo_preview(photo, reset_fit=reset_fit)

    def _request_photo_preview(self, photo: PhotoItem, reset_fit: bool = False) -> None:
        key = str(photo.path)
        cached_pm = self._pixmap_cache.get(key)
        if cached_pm is not None:
            self._switch_timer.stop()
            self._pending_load_photo = None
            self._pixmap_cache.move_to_end(key)
            self._canvas.set_loading_hint("")
            self._canvas.set_base_photo_pixmap(cached_pm)
            self._refresh_scene_overlay(reset_fit=reset_fit)
            self._schedule_adjacent_prefetch(self._current_index)
            return

        thumb_pm = self._photo_list.get_cached_thumb(key)
        if thumb_pm is not None and not thumb_pm.isNull():
            pw, ph = _preview_target_size(photo, PREVIEW_MAX_EDGE)
            p_scale = pw / float(max(1, photo.width))
            layout = compute_frame_margins(
                pw,
                ph,
                self._active_cfg.frame,
                preview_scale=p_scale,
                theme_style=self._active_cfg.theme.style,
            )
            stamps = self._renderer.render_preview_qpixmaps(photo, layout, self._active_cfg)
            elements = self._renderer.compute_interactive_elements(photo, layout, self._active_cfg)
            self._last_preview_layout = layout
            bg_pm = self._get_preview_blur_bg(key, thumb_pm, layout)
            self._canvas.set_base_photo_pixmap(thumb_pm)
            self._canvas.set_loading_hint("高清加载中...")
            self._canvas.update_scene_layers(
                layout,
                self._active_cfg.frame.color,
                stamps,
                reset_fit=reset_fit,
                bg_pixmap=bg_pm,
                inner_style=self._active_cfg.frame.inner_style,
                is_dark_frame=is_frame_dark(self._active_cfg.frame),
                elements=elements,
            )
        else:
            self._canvas.set_loading_hint(f"加载中：{photo.display_name}")

        self._pending_load_photo = photo
        self._pending_reset_fit = reset_fit
        self._status_photo.setText(f"正在加载预览：{photo.display_name}...")
        self._switch_timer.start()

    def _dispatch_pending_preview_load(self) -> None:
        photo = self._pending_load_photo
        self._pending_load_photo = None
        if photo is None or self._closing:
            return
        key = str(photo.path)
        cached_pm = self._pixmap_cache.get(key)
        if cached_pm is not None:
            self._canvas.set_loading_hint("")
            self._canvas.set_base_photo_pixmap(cached_pm)
            self._refresh_scene_overlay(reset_fit=self._pending_reset_fit)
            self._schedule_adjacent_prefetch(self._current_index)
            return

        self._preview_req_id = self._image_service.request_preview(photo.path, PREVIEW_MAX_EDGE)

    def _get_preview_blur_bg(self, key: str, base_pm: QPixmap, layout) -> QPixmap | None:
        if not self._active_cfg.frame.enabled or self._active_cfg.frame.style != "blur":
            return None
        cache_key = (
            key,
            layout.canvas_w,
            layout.canvas_h,
            round(self._active_cfg.frame.blur_radius, 1),
            round(self._active_cfg.frame.blur_dim_pct, 1),
        )
        if self._blur_bg_cache is not None and self._blur_bg_cache[0] == cache_key:
            return self._blur_bg_cache[1]
        bg_pm = build_blur_background_qpixmap(
            base_pm,
            layout.canvas_w,
            layout.canvas_h,
            blur_radius=self._active_cfg.frame.blur_radius,
            dim_pct=self._active_cfg.frame.blur_dim_pct,
        )
        self._blur_bg_cache = (cache_key, bg_pm)
        return bg_pm

    def _refresh_scene_overlay(self, reset_fit: bool = False) -> None:
        if not (0 <= self._current_index < len(self._photos)):
            return
        photo = self._photos[self._current_index]
        key = str(photo.path)
        pm = self._pixmap_cache.get(key)
        if pm is not None and not pm.isNull():
            pw, ph = pm.width(), pm.height()
            src_for_blur = pm
        else:
            thumb_pm = self._photo_list.get_cached_thumb(key)
            if thumb_pm is None or thumb_pm.isNull():
                return
            pw, ph = _preview_target_size(photo, PREVIEW_MAX_EDGE)
            src_for_blur = thumb_pm
        try:
            p_scale = pw / float(max(1, photo.width))
            layout = compute_frame_margins(
                pw,
                ph,
                self._active_cfg.frame,
                preview_scale=p_scale,
                theme_style=self._active_cfg.theme.style,
            )
            stamps = self._renderer.render_preview_qpixmaps(photo, layout, self._active_cfg)
            elements = self._renderer.compute_interactive_elements(photo, layout, self._active_cfg)
            self._last_preview_layout = layout
            bg_pm = self._get_preview_blur_bg(key, src_for_blur, layout)
            self._canvas.update_scene_layers(
                layout,
                self._active_cfg.frame.color,
                stamps,
                reset_fit=reset_fit,
                bg_pixmap=bg_pm,
                inner_style=self._active_cfg.frame.inner_style,
                is_dark_frame=is_frame_dark(self._active_cfg.frame),
                elements=elements,
            )
            self._update_status_for_photo(photo)
        except Exception as exc:
            self._status_photo.setText(f"预览更新失败：{exc}")

    # ---------------- Direct Canvas Selection, Drag & Smart Alignment ----------------
    def _on_canvas_selection_changed(self, selected_ids: list[str]) -> None:
        labels = {el.element_id: el.label for el in self._canvas.interactive_elements()}
        self._watermark_panel.set_canvas_selection(selected_ids, labels)
        if selected_ids:
            self._inspector_tabs.setCurrentIndex(1)

    def _on_canvas_elements_dragged(self, selected_ids: list[str], dx_px: float, dy_px: float) -> None:
        if self._last_preview_layout is None or not selected_ids:
            return
        el_map = {el.element_id: el for el in self._canvas.interactive_elements()}
        changed = False
        for eid in selected_ids:
            el = el_map.get(eid)
            if el is not None and apply_canvas_delta_to_config(
                self._active_cfg, self._last_preview_layout, el, dx_px, dy_px
            ):
                changed = True
        if changed:
            self._persist_active_override_if_needed()
            self._watermark_panel.sync_positions_only(self._active_cfg)
            if not self._overlay_timer.isActive():
                self._overlay_timer.start()

    def _on_canvas_drag_finished(self) -> None:
        self._persist_active_override_if_needed()
        self._watermark_panel.sync_positions_only(self._active_cfg)
        self._commit_undo_snapshot()

    def _on_panel_focus_requested(self, element_id: str) -> None:
        if not element_id:
            self._canvas.clear_selection(emit_signal=True)
            return
        els = self._canvas.interactive_elements()
        labels = {el.element_id: el.label for el in els}
        if element_id in labels:
            self._canvas.set_selected_ids([element_id], emit_signal=False)
            self._watermark_panel.set_canvas_selection([element_id], labels)

    def _on_align_requested(self, action: str) -> None:
        if self._last_preview_layout is None:
            return
        sel_ids = self._canvas.selected_ids()
        if not sel_ids:
            return
        changed = align_selected_elements(
            action,
            sel_ids,
            self._canvas.interactive_elements(),
            self._active_cfg,
            self._last_preview_layout,
        )
        if changed:
            self._persist_active_override_if_needed()
            self._watermark_panel.sync_positions_only(self._active_cfg)
            self._refresh_scene_overlay(reset_fit=False)
            self._commit_undo_snapshot()
            names = {
                "left": "左对齐",
                "h_center": "水平居中对齐",
                "right": "右对齐",
                "top": "顶对齐",
                "v_center": "垂直居中对齐",
                "bottom": "底对齐",
                "reset_pos": "已恢复默认位置",
            }
            self._show_status_toast(f"✓ {names.get(action, '已对齐')}")

    def _apply_preset(self, preset: StylePreset) -> None:
        self._commit_undo_snapshot()
        preset.apply_to(self._active_cfg)
        self._ensure_default_fonts(self._active_cfg)
        self._persist_active_override_if_needed()
        self._canvas.clear_selection(emit_signal=False)
        self._watermark_panel.set_canvas_selection([], {})
        self._frame_panel.sync_from_config(self._active_cfg.frame)
        self._frame_panel.update_photo_readout(self._current_photo(), self._active_cfg.theme.style)
        self._watermark_panel.sync_from_config(self._active_cfg)
        self._watermark_panel.select_theme_tab(self._active_cfg.theme.style != "none")
        if self._active_cfg.theme.style != "none":
            self._inspector_tabs.setCurrentIndex(1)
        self._refresh_scene_overlay(reset_fit=False)
        self._commit_undo_snapshot()

    def _open_ai_studio(self) -> None:
        if self._ai_dialog is None:
            self._ai_dialog = AiWatermarkDialog(
                snapshot_provider=lambda: snapshot_config_for_ai(self._active_cfg, self._current_photo()),
                visual_backup_provider=lambda: extract_visual_dict(self._active_cfg),
                preview_data_url_provider=self._render_current_preview_data_url,
                parent=self,
            )
            self._ai_dialog.blueprint_generated.connect(self._on_ai_blueprint_generated)
            self._ai_dialog.rollback_requested.connect(self._on_ai_rollback)
            self._ai_dialog.save_preset_requested.connect(self._on_ai_save_preset)
        self._ai_dialog.show()
        self._ai_dialog.raise_()
        self._ai_dialog.activateWindow()

    def _render_current_preview_data_url(self, use_placeholder: bool = False) -> str | None:
        """Render the current watermark preview into a base64 JPEG for AI visual diffing.

        When use_placeholder=True (privacy default), renders onto a neutral darkroom canvas
        so zero user photo pixels are uploaded to any third-party AI API.
        """
        try:
            photo = self._current_photo()
            if photo is not None and not use_placeholder:
                pil_img, _ = self._renderer.render_preview(photo, self._active_cfg, max_edge=960)
                return encode_pil_image_data_url(pil_img, max_edge=960)

            # Privacy-preserving neutral placeholder matching current photo aspect ratio (or 3:2 default)
            if photo is not None and photo.width > 0 and photo.height > 0:
                if photo.width >= photo.height:
                    pw, ph = 960, max(320, int(round(960 * photo.height / photo.width)))
                else:
                    ph, pw = 960, max(320, int(round(960 * photo.width / photo.height)))
            else:
                pw, ph = 960, 640
            dummy_img = Image.new("RGB", (pw, ph), (42, 54, 68))
            dummy_photo = PhotoItem(path=Path("sample.jpg"), width=pw, height=ph)
            if photo is not None:
                dummy_photo.exif = photo.exif
            layout = compute_frame_margins(
                pw,
                ph,
                self._active_cfg.frame,
                theme_style=self._active_cfg.theme.style,
            )
            stamps = self._renderer.render_watermark_stamps(dummy_photo, layout, self._active_cfg)
            composed = compose_preview_with_stamps(
                dummy_img,
                layout,
                self._active_cfg.frame.color,
                stamps,
                frame_cfg=self._active_cfg.frame,
            )
            return encode_pil_image_data_url(composed, max_edge=960)
        except Exception:
            return None

    def _on_ai_blueprint_generated(self, payload: dict) -> None:
        self._commit_undo_snapshot()
        _bp, summary = apply_ai_response_to_config(payload, self._active_cfg)
        self._ensure_default_fonts(self._active_cfg)
        self._persist_active_override_if_needed()
        self._frame_panel.sync_from_config(self._active_cfg.frame)
        self._frame_panel.update_photo_readout(self._current_photo(), self._active_cfg.theme.style)
        self._watermark_panel.sync_from_config(self._active_cfg)
        self._inspector_tabs.setCurrentIndex(1)
        self._watermark_panel.select_theme_tab(True)
        self._refresh_scene_overlay(reset_fit=False)
        self._commit_undo_snapshot()
        self._show_status_toast(f"✨ {summary}")

    def _on_ai_rollback(self, prev_visual: dict) -> None:
        self._restore_visual_snapshot(prev_visual)
        self._show_status_toast("已撤回至上一轮水印配置")

    def _on_ai_save_preset(self, name: str) -> None:
        self._persist_active_override_if_needed()
        preset = self._preset_mgr.save_preset(name, self._active_cfg)
        self._preset_bar.refresh(select_name=preset.name)
        self._show_status_toast(f"✓ 已保存 AI 水印预设：{preset.name}")

    def _on_config_changed(self) -> None:
        if hasattr(self._global_cfg, "_corrupt_recovery"):
            setattr(self._global_cfg, "_corrupt_recovery", False)
        self._persist_active_override_if_needed()
        self._frame_panel.update_photo_readout(self._current_photo(), self._active_cfg.theme.style)
        if not self._overlay_timer.isActive():
            self._overlay_timer.start()
        self._undo_commit_timer.start()

    def _on_export_config_changed(self) -> None:
        photo = self._current_photo()
        if photo is not None:
            self._export_panel.update_filename_preview(photo)

    def _update_status_for_photo(self, photo: PhotoItem) -> None:
        real_layout = compute_frame_margins(
            photo.width,
            photo.height,
            self._active_cfg.frame,
            theme_style=self._active_cfg.theme.style,
        )
        exif_desc = photo.exif.brand_display or "无品牌EXIF"
        self._status_photo.setText(
            f"{photo.display_name}  |  原图 {photo.width}×{photo.height} ({photo.aspect_label}) "
            f"→ 导出 {real_layout.canvas_w}×{real_layout.canvas_h}  |  ICC: {photo.icc_name}  |  {exif_desc}"
        )

    def _on_zoom_changed(self, zoom: float) -> None:
        self._status_zoom.setText(f"{int(round(zoom * 100))}%")

    def _reset_defaults(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("恢复默认设置")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("确定将画框、水印和导出参数恢复为出厂默认值吗？")
        btn_yes = box.addButton("确定恢复", QMessageBox.ButtonRole.AcceptRole)
        btn_no = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_no)
        box.exec()
        if box.clickedButton() != btn_yes:
            return

        self._global_cfg.reset_defaults()
        self._ensure_default_fonts(self._global_cfg)
        photo = self._current_photo()
        if photo is not None and photo.has_override:
            photo.override_config = None
            self._photo_list.refresh_row(self._current_index)
        self._bind_active_config(self._global_cfg)
        self._sync_scope_ui()
        self._export_panel.sync_from_config(self._global_cfg.export)
        self._preset_bar.refresh(DEFAULT_GALLERY_PRESET_NAME)
        self._refresh_scene_overlay(reset_fit=False)

    def _start_batch_export(self) -> None:
        if not self._photos:
            QMessageBox.information(self, "提示", "请先导入至少一张照片再进行批量导出。")
            return
        selected_photos = [p for p in self._photos if p.export_selected]
        if not selected_photos:
            QMessageBox.information(self, "提示", "当前未勾选任何照片，请先在左侧列表勾选需要导出的照片。")
            return
        self._persist_active_override_if_needed()
        cfg_snapshot = copy.deepcopy(self._global_cfg)
        dlg = BatchExportDialog(selected_photos, cfg_snapshot, self._renderer, parent=self)
        dlg.exec()

        if cfg_snapshot.export.auto_remove_exported:
            done_paths = dlg.succeeded_paths()
            if done_paths:
                rows_to_remove = [i for i, p in enumerate(self._photos) if str(p.path) in done_paths]
                self._remove_rows_by_indices(rows_to_remove)
                self._show_status_toast(f"已自动移除 {len(rows_to_remove)} 张成功导出的照片")

    def _confirm_exit(self) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("确认退出")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("确定要关闭影框印记吗？")
        btn_exit = box.addButton("确定退出", QMessageBox.ButtonRole.AcceptRole)
        btn_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_cancel)
        box.exec()
        return box.clickedButton() == btn_exit

    def closeEvent(self, event) -> None:
        if not self._skip_close_confirm and not self._confirm_exit():
            event.ignore()
            return

        self._closing = True
        if self._ai_dialog is not None:
            self._ai_dialog.close()
        self._overlay_timer.stop()
        self._undo_commit_timer.stop()
        self._switch_timer.stop()
        self._poll_timer.stop()
        self._image_service.shutdown()
        self._photo_list.shutdown()
        if self._persist_settings_on_close and not getattr(self._global_cfg, "_corrupt_recovery", False):
            try:
                saved = copy.deepcopy(self._global_cfg)
                if saved.signature.font_family == self._initial_default_sig_font:
                    saved.signature.font_family = ""
                saved.save()
            except Exception:
                pass
        event.accept()
