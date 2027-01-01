"""Export settings panel (ACR quality input) and deadlock-immune stdlib-thread batch export dialog."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from framecraft.core.exporter import (
    ExportResult,
    export_photo_with_stamps,
    resolve_output_extension,
)
from framecraft.core.frame_math import compute_frame_margins
from framecraft.core.renderer import PhotoRenderer
from framecraft.models.config import AppConfig, ExportConfig, resolve_photo_config
from framecraft.models.photo_item import PhotoItem
from framecraft.ui.widgets.acr_slider import AcrSlider


def _open_folder(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class ExportPanel(QWidget):
    config_changed = Signal()

    def __init__(self, cfg: ExportConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._current_photo: PhotoItem | None = None
        self._syncing = False

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(6, 4, 6, 8)

        form = QFormLayout()
        form.setSpacing(10)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(5)
        self._ed_dir = QLineEdit()
        self._ed_dir.setPlaceholderText("默认：原图目录/输出_水印版")
        self._ed_dir.setMinimumWidth(90)
        self._ed_dir.textChanged.connect(self._on_changed)
        btn_browse = QPushButton("选择")
        btn_browse.setObjectName("compactButton")
        btn_browse.clicked.connect(self._browse_dir)
        btn_open = QPushButton("打开")
        btn_open.setObjectName("compactButton")
        btn_open.setToolTip("在资源管理器中打开导出目录")
        btn_open.clicked.connect(self._open_dir)
        dir_row.addWidget(self._ed_dir, 1)
        dir_row.addWidget(btn_browse)
        dir_row.addWidget(btn_open)
        form.addRow("导出目录", dir_row)

        self._cb_format = QComboBox()
        self._cb_format.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._cb_format.setMinimumContentsLength(12)
        self._cb_format.addItem("保持原格式", "original")
        self._cb_format.addItem("JPG", "jpg")
        self._cb_format.addItem("PNG 无损", "png")
        self._cb_format.addItem("TIFF 无损", "tiff")
        self._cb_format.currentIndexChanged.connect(self._on_changed)
        form.addRow("输出格式", self._cb_format)

        self._lbl_quality = QLabel("JPG 质量")
        self._sl_quality = AcrSlider(70.0, 100.0, 100.0, decimals=0, step=1.0, suffix="")
        self._sl_quality.value_changed.connect(self._on_changed)
        form.addRow(self._lbl_quality, self._sl_quality)

        root.addLayout(form)

        self._chk_sub0 = QCheckBox("JPG 关闭色度抽样 (4:4:4)")
        self._chk_sub0.setToolTip("启用 4:4:4 全色彩采样 (subsampling=0)，文字与签名边缘更锐利。")
        self._chk_icc = QCheckBox("保留原图 ICC 色彩配置")
        self._chk_icc.setToolTip("完整写回源图 sRGB / Display P3 / Adobe RGB 等色彩配置文件。")
        self._chk_exif = QCheckBox("保留原图 EXIF 信息")
        self._chk_exif.setToolTip("保留拍摄元数据，并自动修正旋转标记 Orientation=1。")
        self._chk_overwrite = QCheckBox("同名导出文件直接覆盖")
        self._chk_overwrite.setToolTip("仅针对重复导出的 _水印版 文件；程序永不修改原始照片。")
        self._chk_auto_remove = QCheckBox("导出成功后自动从列表移除")
        self._chk_auto_remove.setToolTip("批量导出完成后，自动将已成功导出的照片从左侧列表中移除。")
        for chk in (self._chk_sub0, self._chk_icc, self._chk_exif, self._chk_overwrite, self._chk_auto_remove):
            chk.toggled.connect(self._on_changed)
            root.addWidget(chk)

        self._name_preview = QLabel("命名：{原文件名}_水印版.{原扩展名}")
        self._name_preview.setObjectName("infoPill")
        self._name_preview.setWordWrap(True)
        root.addWidget(self._name_preview)

        self.sync_from_config(cfg)

    def _update_format_visibility(self) -> None:
        show_jpg = self._cfg.format_mode in ("original", "jpg")
        self._lbl_quality.setVisible(show_jpg)
        self._sl_quality.setVisible(show_jpg)
        self._chk_sub0.setVisible(show_jpg)

    def sync_from_config(self, cfg: ExportConfig) -> None:
        self._cfg = cfg
        self._syncing = True
        self._ed_dir.setText(cfg.output_dir)
        idx = self._cb_format.findData(cfg.format_mode)
        self._cb_format.setCurrentIndex(max(0, idx))
        self._sl_quality.set_value(float(cfg.jpg_quality))
        self._chk_sub0.setChecked(cfg.jpg_subsampling_zero)
        self._chk_icc.setChecked(cfg.preserve_icc)
        self._chk_exif.setChecked(cfg.preserve_exif)
        self._chk_overwrite.setChecked(cfg.overwrite_existing)
        self._chk_auto_remove.setChecked(cfg.auto_remove_exported)
        self._syncing = False
        self._update_format_visibility()
        self.update_filename_preview(self._current_photo)

    def update_filename_preview(self, photo: PhotoItem | None) -> None:
        self._current_photo = photo
        if photo is None:
            self._name_preview.setText("命名：{原文件名}_水印版.{原扩展名}")
            return
        ext = resolve_output_extension(photo.path, self._cfg)
        self._name_preview.setText(f"示例：{photo.path.stem}_水印版{ext}")

    def _on_changed(self, *_args) -> None:
        if self._syncing:
            return
        self._cfg.output_dir = self._ed_dir.text().strip()
        self._cfg.format_mode = self._cb_format.currentData()
        self._cfg.jpg_quality = int(round(self._sl_quality.value()))
        self._cfg.jpg_subsampling_zero = self._chk_sub0.isChecked()
        self._cfg.preserve_icc = self._chk_icc.isChecked()
        self._cfg.preserve_exif = self._chk_exif.isChecked()
        self._cfg.overwrite_existing = self._chk_overwrite.isChecked()
        self._cfg.auto_remove_exported = self._chk_auto_remove.isChecked()
        self._update_format_visibility()
        self.update_filename_preview(self._current_photo)
        self.config_changed.emit()

    def _browse_dir(self) -> None:
        start = self._cfg.output_dir or (str(self._current_photo.path.parent) if self._current_photo else "")
        chosen = QFileDialog.getExistingDirectory(self, "选择导出目录", start)
        if chosen:
            self._ed_dir.setText(chosen)

    def _open_dir(self) -> None:
        target = self._cfg.output_dir.strip()
        if not target and self._current_photo is not None:
            target = str(self._current_photo.path.parent / "输出_水印版")
        if target:
            p = Path(target)
            p.mkdir(parents=True, exist_ok=True)
            _open_folder(p)


class BatchExportDialog(QDialog):
    """Uses stdlib ThreadPoolExecutor + SimpleQueue + main-thread QTimer (0 cross-thread Qt signals = 0 GIL deadlocks)."""

    def __init__(
        self,
        photos: list[PhotoItem],
        config: AppConfig,
        renderer: PhotoRenderer,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("批量高画质导出")
        self.setMinimumSize(490, 320)
        self._photos = list(photos)
        self._photo_by_path: dict[str, PhotoItem] = {str(p.path): p for p in self._photos}
        self._config = config
        self._renderer = renderer
        self._results: list[ExportResult] = []
        self._succeeded_by_src: dict[str, ExportResult] = {}
        self._failed_photos: list[PhotoItem] = []
        self._last_output_dir: Path | None = None
        self._next_idx = 0
        self._cancelled = False
        self._in_flight = False
        self._reserved_output_paths: set[str] = set()

        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fc-export")
        self._done_queue: queue.SimpleQueue[ExportResult] = queue.SimpleQueue()

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.setContentsMargins(16, 16, 16, 16)

        self._status = QLabel(f"准备导出 {len(photos)} 张照片...")
        self._status.setStyleSheet("font-weight:600; color:#E2C088;")
        lay.addWidget(self._status)

        self._bar = QProgressBar()
        self._bar.setRange(0, max(1, len(photos)))
        self._bar.setValue(0)
        lay.addWidget(self._bar)

        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setStyleSheet(
            "background-color:#121216; border:1px solid #2F2F38; border-radius:6px; font-size:11px; color:#C8C8D0;"
        )
        lay.addWidget(self._log, 1)

        btns = QHBoxLayout()
        self._btn_retry = QPushButton("重试失败项")
        self._btn_retry.setVisible(False)
        self._btn_retry.clicked.connect(self._retry_failed)
        btns.addWidget(self._btn_retry)
        btns.addStretch(1)
        self._btn_open = QPushButton("打开导出目录")
        self._btn_open.setEnabled(False)
        self._btn_open.clicked.connect(self._open_output)
        self._btn_close = QPushButton("取消")
        self._btn_close.clicked.connect(self._on_cancel_or_close)
        btns.addWidget(self._btn_open)
        btns.addWidget(self._btn_close)
        lay.addLayout(btns)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(25)
        self._poll_timer.timeout.connect(self._poll_results)
        self._poll_timer.start()

        QTimer.singleShot(0, self._dispatch_next)

    def _dispatch_next(self) -> None:
        if self._cancelled or self._next_idx >= len(self._photos):
            self._finish()
            return

        photo = self._photos[self._next_idx]
        total = len(self._photos)
        tag = " [独立参数]" if photo.has_override else ""
        self._status.setText(f"正在导出 ({self._next_idx + 1}/{total})：{photo.display_name}{tag}")

        eff_cfg = resolve_photo_config(photo, self._config)
        try:
            layout = compute_frame_margins(
                photo.width, photo.height, eff_cfg.frame, theme_style=eff_cfg.theme.style
            )
            stamps = self._renderer.render_watermark_stamps(photo, layout, eff_cfg)
        except Exception as exc:
            self._handle_result(ExportResult(source=photo.path, output=None, ok=False, message=str(exc)))
            return

        self._in_flight = True
        q = self._done_queue

        reserved = self._reserved_output_paths

        def _job() -> None:
            res = export_photo_with_stamps(photo, eff_cfg, layout, stamps, reserved_paths=reserved)
            q.put(res)

        self._executor.submit(_job)

    def _poll_results(self) -> None:
        try:
            res = self._done_queue.get_nowait()
        except queue.Empty:
            return
        self._handle_result(res)

    def _record_result(self, res: ExportResult) -> None:
        self._results.append(res)
        src_key = str(res.source)
        if res.ok and res.output:
            self._succeeded_by_src[src_key] = res
            self._failed_photos = [p for p in self._failed_photos if str(p.path) != src_key]
            self._last_output_dir = res.output.parent
            extra = f" — {res.message}" if res.message and res.message != "导出成功" else ""
            self._log.append(f"✓ {res.source.name} → {res.output.name} ({res.canvas_w}×{res.canvas_h}){extra}")
        else:
            photo_obj = self._photo_by_path.get(src_key)
            if photo_obj is not None and all(str(p.path) != src_key for p in self._failed_photos):
                self._failed_photos.append(photo_obj)
            self._log.append(f"✗ {res.source.name}：{res.message}")

    def _drain_done_queue(self) -> None:
        while True:
            try:
                res = self._done_queue.get_nowait()
            except queue.Empty:
                break
            self._in_flight = False
            self._record_result(res)

    def _handle_result(self, res: ExportResult) -> None:
        self._in_flight = False
        self._record_result(res)
        self._next_idx += 1
        self._bar.setValue(self._next_idx)
        QTimer.singleShot(0, self._dispatch_next)

    def _finish(self) -> None:
        self._poll_timer.stop()
        self._executor.shutdown(wait=False)
        ok_count = len(self._succeeded_by_src)
        fail_count = len(self._failed_photos)
        prefix = "已取消" if self._cancelled else "导出完成"
        self._status.setText(f"{prefix}：成功 {ok_count} 张，失败 {fail_count} 张")
        self._btn_open.setEnabled(self._last_output_dir is not None)
        self._btn_retry.setVisible(fail_count > 0)
        self._btn_retry.setText(f"重试失败项 ({fail_count})")
        self._btn_retry.setEnabled(fail_count > 0)
        self._btn_close.setText("完成")
        self._btn_close.setEnabled(True)
        self._btn_close.setObjectName("primaryButton")
        self._btn_close.style().unpolish(self._btn_close)
        self._btn_close.style().polish(self._btn_close)

    def _retry_failed(self) -> None:
        if not self._failed_photos or self._in_flight:
            return
        retry_list = list(self._failed_photos)
        self._failed_photos.clear()
        self._photos = retry_list
        self._next_idx = 0
        self._cancelled = False
        self._bar.setRange(0, max(1, len(retry_list)))
        self._bar.setValue(0)
        self._btn_retry.setVisible(False)
        self._btn_close.setText("取消")
        self._btn_close.setObjectName("")
        self._btn_close.style().unpolish(self._btn_close)
        self._btn_close.style().polish(self._btn_close)
        self._log.append(f"─── 开始重试 {len(retry_list)} 张失败照片 ───")
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fc-export-retry")
        self._poll_timer.start()
        QTimer.singleShot(0, self._dispatch_next)

    def succeeded_paths(self) -> set[str]:
        return set(self._succeeded_by_src.keys())

    def _open_output(self) -> None:
        if self._last_output_dir and self._last_output_dir.exists():
            _open_folder(self._last_output_dir)

    def _on_cancel_or_close(self) -> None:
        self._cancelled = True
        self._poll_timer.stop()
        if self._in_flight:
            self._status.setText("正在等待当前照片写入完成...")
            self._btn_close.setEnabled(False)
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._drain_done_queue()
        else:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._drain_done_queue()
        self.accept()

    def closeEvent(self, event) -> None:
        self._cancelled = True
        self._poll_timer.stop()
        self._executor.shutdown(wait=self._in_flight, cancel_futures=True)
        super().closeEvent(event)
