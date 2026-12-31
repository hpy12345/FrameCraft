"""Tests for direct canvas selection, free dragging, smart magnetic alignment guides, and contextual inspector."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QRectF
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from framecraft.core.canvas_elements import (
    CanvasElement,
    align_selected_elements,
    apply_canvas_delta_to_config,
    compute_smart_snap,
)
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import FrameLayout, compute_frame_margins
from framecraft.core.renderer import PhotoRenderer, inspect_photo_metadata
from framecraft.models.ai_blueprint import apply_ai_response_to_config
from framecraft.models.config import AppConfig
from framecraft.models.presets import PresetManager
from framecraft.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(scope="module")
def font_manager(qapp):
    fm = FontManager()
    fm.initialize()
    return fm


def test_smart_snap_aligns_peer_components_and_canvas_center():
    layout = FrameLayout(50, 50, 50, 100, 1000, 800, "3:2", 5.0, 5.0)
    region = QRectF(50, 650, 900, 100)
    el_a = CanvasElement("ai:0", "主标题", "text", QRectF(200, 680, 120, 30), "frame_bottom", region)
    el_b = CanvasElement("ai:1", "副标题", "text", QRectF(450, 690, 100, 30), "frame_bottom", region)

    # Drag el_a vertically by +8px -> center Y is 695+8=703, within 8px of el_b center Y (705) -> snaps to +10px!
    sdx, sdy, guides = compute_smart_snap({"ai:0"}, 0.0, 8.0, [el_a, el_b], layout, threshold_px=8.0)
    assert abs(sdy - 10.0) < 1e-6
    assert any(g.orientation == "horizontal" and g.kind == "peer" and g.peer_id == "ai:1" for g in guides)

    # Drag el_a horizontally near canvas center (500): el_a center is 260, raw_dx=236 -> 496 (within 8px of 500) -> snaps to 240!
    sdx2, sdy2, guides2 = compute_smart_snap({"ai:0"}, 236.0, 0.0, [el_a, el_b], layout, threshold_px=8.0)
    assert abs(sdx2 - 240.0) < 1e-6
    assert any(g.orientation == "vertical" and g.kind == "canvas" for g in guides2)

    # Alt bypass disables snapping completely
    sdx3, sdy3, guides3 = compute_smart_snap({"ai:0"}, 236.0, 8.0, [el_a, el_b], layout, threshold_px=8.0, enable_snap=False)
    assert abs(sdx3 - 236.0) < 1e-6 and abs(sdy3 - 8.0) < 1e-6 and guides3 == []


def test_direct_drag_and_multi_select_alignment_for_native_and_ai(tmp_path: Path, font_manager: FontManager, qapp):
    img_path = tmp_path / "photo.jpg"
    Image.new("RGB", (1200, 800), (45, 70, 95)).save(str(img_path), format="JPEG")
    photo = inspect_photo_metadata(img_path)
    photo.exif.brand_key = "nikon"
    photo.exif.brand_display = "Nikon"
    photo.exif.model = "Nikon Z 8"

    cfg = AppConfig()
    cfg.brand.enabled = True
    cfg.signature.enabled = True
    cfg.signature.text = "晚来榕"

    renderer = PhotoRenderer(font_manager)
    layout = compute_frame_margins(1200, 800, cfg.frame, theme_style=cfg.theme.style)
    els = renderer.compute_interactive_elements(photo, layout, cfg)
    ids = {e.element_id for e in els}
    assert "native:brand" in ids
    assert "native:signature" in ids

    # Drag native signature freely across canvas
    sig_el = next(e for e in els if e.element_id == "native:signature")
    ok = apply_canvas_delta_to_config(cfg, layout, sig_el, 120.0, -40.0)
    assert ok is True
    assert abs(cfg.signature.offset_x_pct - (120.0 / layout.canvas_w) * 100.0) < 1e-4

    # Switch to AI blueprint with 2 text elements, verify canvas selection switches inspector & multi-align works
    ai_payload = {
        "summary": "测试双文字对齐",
        "frame": {"enabled": False, "mode": "custom", "top_pct": 0.0, "bottom_pct": 0.0, "left_pct": 0.0, "right_pct": 0.0},
        "blueprint": {
            "name": "对齐测试",
            "elements": [
                {"id": "t1", "name": "主标题", "type": "text", "region": "photo", "text": "山海纪行", "x_pct": 20.0, "y_pct": 85.0, "align": "left", "size_pct": 3.0, "color": "#FFFFFF"},
                {"id": "t2", "name": "副标题", "type": "text", "region": "photo", "text": "2026.12.31", "x_pct": 55.0, "y_pct": 92.0, "align": "left", "size_pct": 2.0, "color": "#CCCCCC"},
            ],
        },
    }
    win = MainWindow(
        font_manager,
        cfg,
        persist_settings=False,
        preset_manager=PresetManager(path=tmp_path / "p_canvas.json"),
    )
    win._skip_close_confirm = True
    win._photos = [photo]
    win._current_index = 0
    win._pixmap_cache[str(photo.path)] = QPixmap(str(photo.path))
    win._canvas.set_base_photo_pixmap(win._pixmap_cache[str(photo.path)])
    win._on_ai_blueprint_generated(ai_payload)

    ai_els = win._canvas.interactive_elements()
    ai_ids = [e.element_id for e in ai_els if e.element_id.startswith("ai:")]
    assert len(ai_ids) == 2

    # Selecting ai:t2 on canvas immediately switches contextual inspector to index 1 and shows context bar
    win._canvas.set_selected_ids([ai_ids[1]], emit_signal=True)
    assert win._inspector_tabs.currentIndex() == 1
    assert win._watermark_panel._cb_ai_el.currentIndex() == 1
    assert not win._watermark_panel._ctx_card.isHidden()

    # Multi-selecting [ai:t1, ai:t2] and clicking "v_center" aligns their vertical centers together!
    win._canvas.set_selected_ids([ai_ids[0], ai_ids[1]], emit_signal=True)
    assert win._watermark_panel._active_page == 4  # multi-selection page
    win._on_align_requested("v_center")
    after_els = {e.element_id: e for e in win._canvas.interactive_elements()}
    assert abs(after_els[ai_ids[0]].rect.center().y() - after_els[ai_ids[1]].rect.center().y()) < 3.0

    win.close()
    qapp.processEvents()


def test_all_13_builtin_theme_presets_are_interactive_draggable_and_alignable(tmp_path: Path, font_manager: FontManager, qapp):
    """Every single one of the 13 built-in theme presets exposes clickable/draggable canvas components."""
    img_path = tmp_path / "theme_canvas.jpg"
    Image.new("RGB", (1200, 800), (50, 75, 100)).save(str(img_path), format="JPEG")
    photo = inspect_photo_metadata(img_path)
    photo.exif.brand_key = "nikon"
    photo.exif.brand_display = "Nikon"
    photo.exif.model = "Nikon Z 8"
    photo.exif.focal_length = "50mm"
    photo.exif.aperture = "f/2.8"
    photo.exif.shutter = "1/500s"
    photo.exif.iso = "ISO 100"
    photo.exif.date_taken = "2026.12.31"

    pm = PresetManager(path=tmp_path / "p_13themes.json")
    renderer = PhotoRenderer(font_manager)

    builtin_theme_names = [
        "国家地理 · 经典黄框",
        "胶片底片 · 35mm齿孔",
        "电影宽幕 · 双语字幕",
        "美术馆签 · 藏品装裱",
        "复古机背 · 发光日期",
        "取景暗框 · 光学标尺",
        "潘通色卡 · 自动配色",
        "中式卷轴 · 宣纸朱印",
        "音乐唱片 · 播放卡片",
        "复古邮票 · 锯齿邮戳",
        "旅行票根 · 登机卡片",
        "复古报纸 · 头版画报",
        "时尚杂志 · 封面画报",
    ]
    for name in builtin_theme_names:
        preset = pm.get_by_name(name)
        assert preset is not None, f"Missing preset {name}"
        cfg = AppConfig()
        preset.apply_to(cfg)
        layout = compute_frame_margins(1200, 800, cfg.frame, theme_style=cfg.theme.style)
        els = renderer.compute_interactive_elements(photo, layout, cfg)
        assert len(els) >= 1, f"Preset {name} returned 0 interactive elements"

        first = els[0]
        old_cx = first.rect.center().x()
        moved = apply_canvas_delta_to_config(cfg, layout, first, 40.0, -10.0)
        assert moved is True
        els_after = renderer.compute_interactive_elements(photo, layout, cfg)
        first_after = next(e for e in els_after if e.element_id == first.element_id)
        assert abs((first_after.rect.center().x() - old_cx) - 40.0) < 1.0

        # Ensure rendering with non-zero item_offsets succeeds cleanly
        stamps = renderer.render_preview_qpixmaps(photo, layout, cfg)
        assert len(stamps) >= 1

        # Reset position clears offset back to origin
        reset_ok = align_selected_elements("reset_pos", [first.element_id], els_after, cfg, layout)
        assert reset_ok is True
        els_reset = renderer.compute_interactive_elements(photo, layout, cfg)
        first_reset = next(e for e in els_reset if e.element_id == first.element_id)
        assert abs(first_reset.rect.center().x() - old_cx) < 1.0
