"""AI Watermark Studio (modeless multi-turn dialog) and AI API settings dialog."""

from __future__ import annotations

import copy
import html
import queue
import threading
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from framecraft.core.ai_client import (
    is_deepseek_model,
    request_ai_visual_self_refinement,
    request_ai_watermark_iteration,
    test_ai_connection,
)
from framecraft.models.ai_settings import AI_PROVIDER_PRESETS, AiApiConfig

_REF_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

_QUICK_REFINEMENTS: list[str] = [
    "字号放大一点",
    "底部留白再宽一点",
    "改成暗调黑底画框",
    "背景改为毛玻璃模糊",
    "加上我的个人签名",
    "加上照片自动色卡",
]


class AiApiSettingsDialog(QDialog):
    """Configure OpenAI-compatible Vision AI API endpoint, key, and model with async connectivity test."""

    def __init__(self, api_cfg: AiApiConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("AI 接口设置（支持 OpenAI 兼容视觉模型）")
        self.setMinimumWidth(520)
        self._cfg = copy.deepcopy(api_cfg)
        self._syncing = False
        self._test_queue: queue.SimpleQueue[tuple[bool, str]] = queue.SimpleQueue()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        intro = QLabel(
            "接入任意支持图像视觉理解（Vision）的 OpenAI 兼容接口即可上传参考图复刻水印。\n"
            "API Key 在 Windows 上经系统 DPAPI 加密保存于本机配置（macOS 仅当前用户可读存于 Application Support），绝不写入样式预设。"
        )
        intro.setObjectName("infoPill")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(10)

        self._cb_provider = QComboBox()
        for label, key, _url, _model, _hint in AI_PROVIDER_PRESETS:
            self._cb_provider.addItem(label, key)
        self._cb_provider.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("服务商预设", self._cb_provider)

        self._ed_url = QLineEdit()
        self._ed_url.setPlaceholderText("例如 https://api.openai.com/v1")
        form.addRow("Base URL", self._ed_url)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self._ed_key = QLineEdit()
        self._ed_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._ed_key.setPlaceholderText("sk-...")
        self._btn_toggle_key = QPushButton("显示")
        self._btn_toggle_key.setObjectName("compactButton")
        self._btn_toggle_key.setCheckable(True)
        self._btn_toggle_key.toggled.connect(self._on_toggle_key)
        key_row.addWidget(self._ed_key, 1)
        key_row.addWidget(self._btn_toggle_key)
        form.addRow("API Key", key_row)

        self._ed_model = QLineEdit()
        self._ed_model.setPlaceholderText("例如 gpt-4o / gemini-2.5-flash / qwen2.5-vl-72b-instruct")
        form.addRow("视觉模型", self._ed_model)

        self._lbl_hint = QLabel("")
        self._lbl_hint.setObjectName("mutedLabel")
        self._lbl_hint.setWordWrap(True)
        form.addRow("", self._lbl_hint)

        lay.addLayout(form)

        self._lbl_test = QLabel("")
        self._lbl_test.setWordWrap(True)
        lay.addWidget(self._lbl_test)

        btns = QHBoxLayout()
        self._btn_test = QPushButton("测试连接")
        self._btn_test.clicked.connect(self._run_test)
        btns.addWidget(self._btn_test)
        btns.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("保存配置")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self._on_save)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        lay.addLayout(btns)

        self._poll = QTimer(self)
        self._poll.setInterval(40)
        self._poll.timeout.connect(self._poll_test_result)

        self._sync_ui()

    def _sync_ui(self) -> None:
        self._syncing = True
        idx = self._cb_provider.findData(self._cfg.provider)
        self._cb_provider.setCurrentIndex(max(0, idx))
        self._ed_url.setText(self._cfg.base_url)
        self._ed_key.setText(self._cfg.api_key)
        self._ed_model.setText(self._cfg.model)
        self._update_hint(self._cfg.provider)
        self._syncing = False

    def _update_hint(self, provider_key: str) -> None:
        for _lbl, key, _url, _model, hint in AI_PROVIDER_PRESETS:
            if key == provider_key:
                self._lbl_hint.setText(hint)
                return
        self._lbl_hint.setText("")

    def _on_provider_changed(self) -> None:
        if self._syncing:
            return
        key = self._cb_provider.currentData() or "custom"
        for _lbl, pkey, url, model, hint in AI_PROVIDER_PRESETS:
            if pkey == key:
                self._lbl_hint.setText(hint)
                if pkey != "custom":
                    self._ed_url.setText(url)
                    self._ed_model.setText(model)
                break

    def _on_toggle_key(self, checked: bool) -> None:
        self._ed_key.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
        self._btn_toggle_key.setText("隐藏" if checked else "显示")

    def _collect_cfg(self) -> AiApiConfig:
        return AiApiConfig(
            provider=self._cb_provider.currentData() or "custom",
            base_url=self._ed_url.text().strip(),
            api_key=self._ed_key.text().strip(),
            model=self._ed_model.text().strip(),
            timeout_sec=self._cfg.timeout_sec,
        )

    def _run_test(self) -> None:
        cfg = self._collect_cfg()
        if not cfg.is_configured():
            self._lbl_test.setStyleSheet("color:#E29A6B;")
            self._lbl_test.setText("请先填全 Base URL、API Key 和视觉模型名称。")
            return
        self._btn_test.setEnabled(False)
        self._btn_test.setText("测试中...")
        self._lbl_test.setStyleSheet("color:#9A9AA6;")
        self._lbl_test.setText("正在向 AI 接口发起连通性测试...")
        self._poll.start()

        q = self._test_queue

        def _worker() -> None:
            try:
                reply = test_ai_connection(cfg)
                q.put((True, f"✓ 连接成功！模型响应：{reply[:60]}"))
            except Exception as exc:
                q.put((False, f"✗ 连接失败：{exc}"))

        threading.Thread(target=_worker, name="fc-ai-test", daemon=True).start()

    def _poll_test_result(self) -> None:
        try:
            ok, msg = self._test_queue.get_nowait()
        except queue.Empty:
            return
        self._poll.stop()
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")
        self._lbl_test.setStyleSheet("color:#86C28E;" if ok else "color:#E07A7A;")
        self._lbl_test.setText(msg)

    def _on_save(self) -> None:
        self._cfg = self._collect_cfg()
        self._cfg.save()
        self.accept()

    def result_config(self) -> AiApiConfig:
        return self._cfg


class _RefImageDropZone(QFrame):
    """Drag-and-drop or click-to-upload reference watermark image card."""

    image_selected = Signal(object)  # Path | None

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._path: Path | None = None
        self.setStyleSheet(
            "QFrame#refDropZone { background-color:#191920; border:1px dashed #3A3A48; border-radius:9px; }"
            "QFrame#refDropZone:hover { border-color:#D4A359; }"
            "QLabel { border:none; background:transparent; }"
        )
        self.setObjectName("refDropZone")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(10)

        self._thumb = QLabel("参考图")
        self._thumb.setFixedSize(76, 56)
        self._thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._thumb.setStyleSheet(
            "background-color:#22222B; border:1px solid #30303C; border-radius:6px; color:#7E7E8C; font-size:11px;"
        )
        lay.addWidget(self._thumb)

        info_col = QVBoxLayout()
        info_col.setSpacing(3)
        self._title = QLabel("拖入或上传一张好看的水印参考图（可选）")
        self._title.setStyleSheet("color:#E2E2EA; font-weight:600; font-size:12px;")
        self._sub = QLabel("支持 JPG / PNG / WebP；也可不传图，直接输入文字让 AI 创意设计")
        self._sub.setObjectName("mutedLabel")
        self._sub.setWordWrap(True)
        info_col.addWidget(self._title)
        info_col.addWidget(self._sub)
        lay.addLayout(info_col, 1)

        btn_col = QVBoxLayout()
        btn_col.setSpacing(4)
        self._btn_pick = QPushButton("上传参考图")
        self._btn_pick.setObjectName("compactButton")
        self._btn_pick.clicked.connect(self._pick_file)
        self._btn_clear = QPushButton("清除")
        self._btn_clear.setObjectName("subtleButton")
        self._btn_clear.setVisible(False)
        self._btn_clear.clicked.connect(self.clear_image)
        btn_col.addWidget(self._btn_pick)
        btn_col.addWidget(self._btn_clear)
        lay.addLayout(btn_col)

    def current_path(self) -> Path | None:
        return self._path

    def set_image(self, path: Path | None) -> None:
        if path is None or not path.is_file():
            self.clear_image()
            return
        pm = QPixmap(str(path))
        if pm.isNull():
            return
        self._path = path
        scaled = pm.scaled(72, 52, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._thumb.setPixmap(scaled)
        self._title.setText(f"已加载参考图：{path.name}")
        self._sub.setText("点击下方「✨ 生成 / 迭代」即可复刻同款，随后可多轮文字微调")
        self._btn_pick.setText("更换图片")
        self._btn_clear.setVisible(True)
        self.image_selected.emit(path)

    def clear_image(self) -> None:
        self._path = None
        self._thumb.setPixmap(QPixmap())
        self._thumb.setText("参考图")
        self._title.setText("拖入或上传一张好看的水印参考图（可选）")
        self._sub.setText("支持 JPG / PNG / WebP；也可不传图，直接输入文字让 AI 创意设计")
        self._btn_pick.setText("上传参考图")
        self._btn_clear.setVisible(False)
        self.image_selected.emit(None)

    def _pick_file(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "选择参考水印图片",
            "",
            "图片文件 (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)",
        )
        if path_str:
            self.set_image(Path(path_str))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.is_file() and p.suffix.lower() in _REF_IMAGE_EXTS:
                        self.set_image(p)
                        event.acceptProposedAction()
                        return
        super().dropEvent(event)


class AiWatermarkDialog(QDialog):
    """Modeless multi-turn AI Watermark Studio that streams live blueprint updates to MainWindow."""

    blueprint_generated = Signal(dict)        # Emits validated AI payload
    rollback_requested = Signal(dict)         # Emits previous visual config snapshot
    save_preset_requested = Signal(str)       # Emits suggested preset name

    def __init__(
        self,
        snapshot_provider: Callable[[], dict[str, Any]],
        visual_backup_provider: Callable[[], dict[str, Any]],
        preview_data_url_provider: Callable[[], str | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("✨ AI 复刻与多轮迭代水印工作台")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Tool)
        self.resize(560, 680)
        self.setMinimumSize(460, 540)

        self._snapshot_provider = snapshot_provider
        self._visual_backup_provider = visual_backup_provider
        self._preview_data_url_provider = preview_data_url_provider
        self._api_cfg = AiApiConfig.load()
        self._history: list[dict[str, str]] = []
        self._chat_html_blocks: list[str] = []
        self._undo_stack: list[dict[str, Any]] = []
        self._busy = False
        self._last_bp_name = "AI 创意水印"
        self._ref_sent_once = False
        self._result_queue: queue.SimpleQueue[tuple[str, bool, Any, dict[str, Any]]] = queue.SimpleQueue()

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 14)
        root.setSpacing(10)

        # Top API status bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self._lbl_api_status = QLabel()
        self._btn_api_cfg = QPushButton("⚙ API 设置")
        self._btn_api_cfg.setObjectName("compactButton")
        self._btn_api_cfg.clicked.connect(self._open_api_settings)
        top_bar.addWidget(self._lbl_api_status, 1)
        top_bar.addWidget(self._btn_api_cfg)
        root.addLayout(top_bar)

        # Reference image drop zone
        self._ref_zone = _RefImageDropZone()
        self._ref_zone.image_selected.connect(self._on_ref_image_changed)
        root.addWidget(self._ref_zone)

        # Closed-loop visual self-refinement & privacy control bar
        refine_row = QHBoxLayout()
        refine_row.setSpacing(8)
        self._chk_auto_refine = QCheckBox("🔍 自动视觉对比精修（推荐）")
        self._chk_auto_refine.setChecked(True)
        self._chk_auto_refine.setToolTip(
            "初稿渲染后，自动将【参考图 + 水印渲染图】发给 AI 进行第 2 轮查漏补缺精修，大幅提升复杂水印还原度。"
        )
        self._btn_manual_refine = QPushButton("对照参考图再精修")
        self._btn_manual_refine.setObjectName("compactButton")
        self._btn_manual_refine.setEnabled(False)
        self._btn_manual_refine.setToolTip("立即把参考图与当前渲染效果图对比发给 AI，继续逼近原图细节")
        self._btn_manual_refine.clicked.connect(self._trigger_manual_visual_refine)
        refine_row.addWidget(self._chk_auto_refine, 1)
        refine_row.addWidget(self._btn_manual_refine)
        root.addLayout(refine_row)

        self._chk_send_user_photo = QCheckBox("精修附带当前照片底图（不勾选仅用占位图）")
        self._chk_send_user_photo.setToolTip(
            "默认关闭以保护原图隐私：视觉精修时仅将水印渲染在灰色中性底图上发给 AI 对比；勾选后才会附带当前照片缩略底图。"
        )
        self._chk_send_user_photo.setChecked(bool(self._api_cfg.allow_photo_preview_upload))
        self._chk_send_user_photo.setStyleSheet("color:#9A9AA8; font-size:11px;")
        self._chk_send_user_photo.toggled.connect(self._on_photo_privacy_toggled)
        root.addWidget(self._chk_send_user_photo)

        # Multi-turn conversation log
        self._chat_view = QTextBrowser()
        self._chat_view.setOpenExternalLinks(False)
        self._chat_view.setStyleSheet(
            "QTextBrowser { background-color:#121217; border:1px solid #2A2A34; border-radius:9px; padding:10px; }"
        )
        root.addWidget(self._chat_view, 1)

        # Quick refinement chips
        chips_lay = QHBoxLayout()
        chips_lay.setSpacing(5)
        for text in _QUICK_REFINEMENTS[:3]:
            btn = QPushButton(text)
            btn.setObjectName("compactButton")
            btn.clicked.connect(lambda _c=False, t=text: self._use_quick_prompt(t))
            chips_lay.addWidget(btn, 1)
        root.addLayout(chips_lay)

        chips_lay2 = QHBoxLayout()
        chips_lay2.setSpacing(5)
        for text in _QUICK_REFINEMENTS[3:]:
            btn = QPushButton(text)
            btn.setObjectName("compactButton")
            btn.clicked.connect(lambda _c=False, t=text: self._use_quick_prompt(t))
            chips_lay2.addWidget(btn, 1)
        root.addLayout(chips_lay2)

        # Prompt input + Send button
        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self._input = QPlainTextEdit()
        self._input.setPlaceholderText(
            "输入复刻或微调需求（例如：复刻这张参考图的水印，把名字换成我的签名，底部留白再宽一点）… Ctrl+Enter 发送"
        )
        self._input.setFixedHeight(68)
        self._input.setStyleSheet(
            "QPlainTextEdit { background-color:#14141A; border:1px solid #323240; border-radius:7px; padding:6px 8px; }"
            "QPlainTextEdit:focus { border-color:#D4A359; }"
        )
        self._input.installEventFilter(self)

        self._btn_send = QPushButton("✨ 生成 / 迭代")
        self._btn_send.setObjectName("primaryButton")
        self._btn_send.setFixedHeight(68)
        self._btn_send.setMinimumWidth(112)
        self._btn_send.clicked.connect(self._send_turn)
        input_row.addWidget(self._input, 1)
        input_row.addWidget(self._btn_send)
        root.addLayout(input_row)

        # Footer action bar
        footer = QHBoxLayout()
        footer.setSpacing(6)
        self._btn_undo = QPushButton("↩ 撤回上一轮")
        self._btn_undo.setObjectName("subtleButton")
        self._btn_undo.setEnabled(False)
        self._btn_undo.clicked.connect(self._on_undo)

        self._btn_reset_chat = QPushButton("新对话")
        self._btn_reset_chat.setObjectName("subtleButton")
        self._btn_reset_chat.clicked.connect(self._reset_conversation)

        self._btn_save_preset = QPushButton("💾 保存为样式预设")
        self._btn_save_preset.setEnabled(False)
        self._btn_save_preset.clicked.connect(self._on_save_preset)

        btn_close = QPushButton("收起")
        btn_close.setObjectName("subtleButton")
        btn_close.clicked.connect(self.hide)

        footer.addWidget(self._btn_undo)
        footer.addWidget(self._btn_reset_chat)
        footer.addStretch(1)
        footer.addWidget(self._btn_save_preset)
        footer.addWidget(btn_close)
        root.addLayout(footer)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(40)
        self._poll_timer.timeout.connect(self._poll_worker)

        self._refresh_api_status()
        self._append_welcome()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._input and event.type() == QEvent.Type.KeyPress:
            ke: QKeyEvent = event  # type: ignore[assignment]
            if ke.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
                ke.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self._send_turn()
                return True
        return super().eventFilter(watched, event)

    def _refresh_api_status(self) -> None:
        if self._api_cfg.is_configured():
            tag = " · 已开启 DeepSeek 视觉标尺增强" if is_deepseek_model(self._api_cfg) else ""
            self._lbl_api_status.setText(f"● 已接入 AI：{self._api_cfg.model}{tag}")
            self._lbl_api_status.setStyleSheet("color:#86C28E; font-weight:600; font-size:11px;")
        else:
            self._lbl_api_status.setText("○ 尚未配置 AI API，请先点击右侧「⚙ API 设置」填入 Key")
            self._lbl_api_status.setStyleSheet("color:#E2B36B; font-size:11px;")

    def _append_welcome(self) -> None:
        self._chat_html_blocks = [
            "<div style='color:#9A9AA8; font-size:11px; line-height:1.6;'>"
            "<b style='color:#E5C48D;'>欢迎使用 AI 复刻水印工作台</b><br>"
            "1. 上传任意好看的水印/画框参考图（或直接输入文字描述），点击「✨ 生成 / 迭代」。<br>"
            "2. 生成的结果会<b>实时渲染到主画布</b>，并自动转化为参数化图层——既可继续对话微调，也可直接在画布中点击拖拽对齐或在右侧面板精调文案、字号与颜色。<br>"
            "3. 满意后点击「💾 保存为样式预设」，即可随时批量套用到所有照片。"
            "</div>"
        ]
        self._render_chat()

    def _append_bubble(self, role: str, text: str) -> None:
        safe = html.escape(text).replace("\n", "<br>")
        if role == "user":
            block = (
                "<div style='margin-top:8px; padding:7px 10px; background-color:#26221B; "
                "border-left:3px solid #D4A359; border-radius:6px; color:#F2E8D5; font-size:12px;'>"
                f"<b style='color:#E3B874;'>你：</b>{safe}</div>"
            )
        elif role == "assistant":
            block = (
                "<div style='margin-top:8px; padding:7px 10px; background-color:#1B1D26; "
                "border-left:3px solid #6BA6D6; border-radius:6px; color:#E4E8F0; font-size:12px;'>"
                f"<b style='color:#8EC4F0;'>AI 设计师：</b>{safe}</div>"
            )
        else:
            block = (
                "<div style='margin-top:8px; padding:6px 10px; background-color:#261A1A; "
                "border-left:3px solid #D96B6B; border-radius:6px; color:#F2B8B8; font-size:11px;'>"
                f"{safe}</div>"
            )
        self._chat_html_blocks.append(block)
        self._render_chat()

    def _render_chat(self) -> None:
        self._chat_view.setHtml("".join(self._chat_html_blocks))
        sb = self._chat_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_ref_image_changed(self, path: Path | None) -> None:
        self._ref_sent_once = False
        self._btn_manual_refine.setEnabled(False)

    def _on_photo_privacy_toggled(self, checked: bool) -> None:
        self._api_cfg.allow_photo_preview_upload = bool(checked)
        try:
            if self._api_cfg.is_configured():
                self._api_cfg.save()
        except OSError:
            pass

    def _safe_preview_data_url(self) -> str | None:
        if self._preview_data_url_provider is None:
            return None
        use_placeholder = not self._chk_send_user_photo.isChecked()
        try:
            return self._preview_data_url_provider(use_placeholder)  # type: ignore[call-arg]
        except TypeError:
            try:
                return self._preview_data_url_provider()
            except Exception:
                return None
        except Exception:
            return None

    def _open_api_settings(self) -> None:
        dlg = AiApiSettingsDialog(self._api_cfg, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._api_cfg = dlg.result_config()
            self._refresh_api_status()

    def _use_quick_prompt(self, text: str) -> None:
        cur = self._input.toPlainText().strip()
        self._input.setPlainText(f"{cur}，{text}" if cur else text)
        self._input.setFocus()

    def _set_busy(self, busy: bool, label: str = "生成中...") -> None:
        self._busy = busy
        self._btn_send.setEnabled(not busy)
        self._btn_send.setText(label if busy else "✨ 生成 / 迭代")
        self._input.setReadOnly(busy)
        self._btn_api_cfg.setEnabled(not busy)
        self._chk_auto_refine.setEnabled(not busy)
        can_manual_refine = (
            not busy
            and self._ref_zone.current_path() is not None
            and self._ref_sent_once
            and self._preview_data_url_provider is not None
        )
        self._btn_manual_refine.setEnabled(can_manual_refine)

    def _trigger_manual_visual_refine(self) -> None:
        if self._busy:
            return
        ref_path = self._ref_zone.current_path()
        if ref_path is None or not ref_path.is_file():
            return
        if not self._api_cfg.is_configured():
            self._open_api_settings()
            if not self._api_cfg.is_configured():
                return
        preview_url = self._safe_preview_data_url()
        if not preview_url:
            QMessageBox.information(self, "提示", "当前无法获取画布预览图，请先生成初稿后再试。")
            return

        extra_note = self._input.toPlainText().strip()
        self._input.clear()
        user_text = f"对照参考图再精修：{extra_note}" if extra_note else "对照参考图再精修当前画布效果"
        self._append_bubble("user", user_text)
        self._set_busy(True, "视觉精修中...")

        backup_visual = self._visual_backup_provider()
        draft_snapshot = self._snapshot_provider()
        api_copy = copy.deepcopy(self._api_cfg)
        meta: dict[str, Any] = {
            "backup_visual": backup_visual,
            "user_text": user_text,
            "instruction": extra_note or "对照参考图逐项修复细节差异",
            "ref_path": ref_path,
            "manual_refine": True,
        }
        self._poll_timer.start()
        q = self._result_queue

        def _worker() -> None:
            try:
                refined = request_ai_visual_self_refinement(
                    api_copy,
                    ref_path,
                    preview_url,
                    draft_snapshot,
                    original_instruction=meta["instruction"],
                )
                q.put(("pass2", True, refined, meta))
            except Exception as exc:
                q.put(("pass2", False, str(exc), meta))

        threading.Thread(target=_worker, name="fc-ai-refine", daemon=True).start()

    def _send_turn(self) -> None:
        if self._busy:
            return
        if not self._api_cfg.is_configured():
            self._open_api_settings()
            if not self._api_cfg.is_configured():
                return

        instruction = self._input.toPlainText().strip()
        ref_path = self._ref_zone.current_path()
        if not instruction and ref_path is None:
            QMessageBox.information(self, "提示", "请先上传参考水印图片，或输入您想制作/微调的水印描述。")
            return

        is_initial_ref = ref_path is not None and not self._ref_sent_once
        # Always attach reference image when loaded; on follow-ups also attach the live canvas render
        # so DeepSeek can see [Reference, Current Canvas] side-by-side!
        attach_ref = ref_path if (ref_path is not None and ref_path.is_file()) else None
        live_snapshot = self._snapshot_provider()
        cur_preview_url: str | None = None
        if not is_initial_ref and (attach_ref is not None or live_snapshot.get("blueprint")):
            cur_preview_url = self._safe_preview_data_url()

        display_user = instruction or "请精准复刻这张参考图的水印与画框风格。"
        if is_initial_ref and attach_ref is not None:
            display_user = f"[参考图: {attach_ref.name}] {display_user}"

        self._append_bubble("user", display_user)
        self._input.clear()
        self._set_busy(True, "复刻分析中..." if is_initial_ref else "迭代生成中...")

        backup_visual = self._visual_backup_provider()
        history_copy = list(self._history)
        api_copy = copy.deepcopy(self._api_cfg)
        meta: dict[str, Any] = {
            "backup_visual": backup_visual,
            "user_text": display_user,
            "instruction": instruction,
            "ref_path": attach_ref,
            "is_initial_ref": is_initial_ref,
        }

        self._poll_timer.start()
        q = self._result_queue

        def _worker() -> None:
            try:
                payload = request_ai_watermark_iteration(
                    api_copy,
                    instruction,
                    reference_image_path=attach_ref,
                    current_preview_data_url=cur_preview_url,
                    history=history_copy,
                    current_state=live_snapshot,
                )
                q.put(("pass1", True, payload, meta))
            except Exception as exc:
                q.put(("pass1", False, str(exc), meta))

        threading.Thread(target=_worker, name="fc-ai-studio", daemon=True).start()

    def _poll_worker(self) -> None:
        try:
            stage, ok, data, meta = self._result_queue.get_nowait()
        except queue.Empty:
            return

        if stage == "pass1":
            if not ok:
                self._poll_timer.stop()
                self._set_busy(False)
                self._append_bubble("error", f"生成失败：{data}")
                return

            payload: dict[str, Any] = data
            backup_visual = meta.get("backup_visual")
            if backup_visual is not None:
                self._undo_stack.append(backup_visual)
                self._btn_undo.setEnabled(True)

            ref_path: Path | None = meta.get("ref_path")
            if ref_path is not None:
                self._ref_sent_once = True

            bp = payload.get("blueprint", {})
            self._last_bp_name = str(bp.get("name") or "AI 创意水印")
            summary = str(payload.get("summary") or bp.get("summary") or "已更新画框与水印蓝图。")
            el_count = len(bp.get("elements", []))
            self._btn_save_preset.setEnabled(True)
            # Apply Pass-1 draft live on the main canvas immediately
            self.blueprint_generated.emit(payload)

            # Automatic Pass-2 closed-loop visual self-refinement on initial reference-image replication
            if (
                meta.get("is_initial_ref")
                and self._chk_auto_refine.isChecked()
                and ref_path is not None
                and ref_path.is_file()
                and self._preview_data_url_provider is not None
            ):
                rendered_url = self._safe_preview_data_url()
                if rendered_url:
                    # Push Pass-1 draft onto undo stack so "撤回上一轮" steps back to Pass-1 draft first!
                    self._undo_stack.append(self._visual_backup_provider())
                    self._btn_undo.setEnabled(True)
                    mode_note = "（使用占位底图，未上传您的原图）" if not self._chk_send_user_photo.isChecked() else ""
                    self._append_bubble(
                        "assistant",
                        f"初稿「{self._last_bp_name}」（{el_count} 个元素）已渲染到画布。\n"
                        f"🔍 正在自动将【参考图 + 水印渲染图】发给 AI 进行第 2 轮视觉对比精修{mode_note}...",
                    )
                    self._set_busy(True, "视觉精修中...")
                    draft_snapshot = self._snapshot_provider()
                    api_copy = copy.deepcopy(self._api_cfg)
                    pass2_meta = dict(meta)
                    pass2_meta["pass1_summary"] = summary
                    pass2_meta["manual_refine"] = False
                    q = self._result_queue

                    def _refine_worker() -> None:
                        try:
                            refined = request_ai_visual_self_refinement(
                                api_copy,
                                ref_path,
                                rendered_url,
                                draft_snapshot,
                                original_instruction=str(meta.get("instruction") or ""),
                            )
                            q.put(("pass2", True, refined, pass2_meta))
                        except Exception as exc:
                            q.put(("pass2", False, str(exc), pass2_meta))

                    threading.Thread(target=_refine_worker, name="fc-ai-refine", daemon=True).start()
                    return

            self._poll_timer.stop()
            self._set_busy(False)
            self._history.append({"role": "user", "content": str(meta.get("user_text") or "")})
            self._history.append({"role": "assistant", "content": summary})
            self._append_bubble(
                "assistant",
                f"已应用「{self._last_bp_name}」（共 {el_count} 个可调元素）\n{summary}\n"
                "提示：可继续发消息微调，或直接在画布中点击拖拽元素、在右侧面板精调细节。",
            )
            return

        # Pass 2 (auto or manual visual self-refinement)
        self._poll_timer.stop()
        if not ok:
            self._set_busy(False)
            if meta.get("manual_refine"):
                self._append_bubble("error", f"视觉精修失败：{data}")
            else:
                p1_sum = str(meta.get("pass1_summary") or "已应用第 1 轮初稿。")
                self._history.append({"role": "user", "content": str(meta.get("user_text") or "")})
                self._history.append({"role": "assistant", "content": p1_sum})
                self._append_bubble(
                    "assistant",
                    f"第 1 轮初稿已保留（第 2 轮自动精修跳过：{data}）。\n"
                    "您可直接点击「对照参考图再精修」或发消息继续微调。",
                )
            return

        refined_payload: dict[str, Any] = data
        if meta.get("manual_refine") and meta.get("backup_visual") is not None:
            self._undo_stack.append(meta["backup_visual"])
            self._btn_undo.setEnabled(True)

        bp2 = refined_payload.get("blueprint", {})
        self._last_bp_name = str(bp2.get("name") or self._last_bp_name)
        summary2 = str(refined_payload.get("summary") or bp2.get("summary") or "已完成视觉对比精修。")
        el_count2 = len(bp2.get("elements", []))
        self._history.append({"role": "user", "content": str(meta.get("user_text") or "")})
        self._history.append({"role": "assistant", "content": summary2})
        self._btn_save_preset.setEnabled(True)
        self._set_busy(False)
        self._append_bubble(
            "assistant",
            f"✓ 已完成视觉对比精修：「{self._last_bp_name}」（共 {el_count2} 个可调元素）\n{summary2}\n"
            "提示：可继续发消息微调，或直接在画布中点击拖拽元素、在右侧面板精调细节。",
        )
        self.blueprint_generated.emit(refined_payload)

    def _on_undo(self) -> None:
        if not self._undo_stack or self._busy:
            return
        prev = self._undo_stack.pop()
        self._btn_undo.setEnabled(bool(self._undo_stack))
        self.rollback_requested.emit(prev)
        self._append_bubble("assistant", "已撤回至上一轮水印状态。")

    def _reset_conversation(self) -> None:
        if self._busy:
            return
        self._history.clear()
        self._ref_sent_once = False
        self._append_welcome()

    def _on_save_preset(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            "保存 AI 水印为样式预设",
            "请输入预设名称（保存后随时可一键套用与批量导出）：",
            text=self._last_bp_name,
        )
        if ok and name.strip():
            self.save_preset_requested.emit(name.strip())
            self._append_bubble("assistant", f"✓ 已保存为样式预设「{name.strip()}」。")
