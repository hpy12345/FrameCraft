"""Tests for v4.1 features: Global Ctrl+Z/Ctrl+Shift+Z Undo/Redo, Auto-Color Schemes, Preset JSON Share, Export Retry."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from framecraft.core.color_mgmt import _contrast_ratio, generate_photo_color_schemes, parse_hex_color
from framecraft.core.exporter import ExportResult
from framecraft.core.font_manager import FontManager
from framecraft.core.renderer import PhotoRenderer, inspect_photo_metadata
from framecraft.models.ai_blueprint import apply_ai_response_to_config
from framecraft.models.config import AppConfig
from framecraft.models.presets import PresetManager
from framecraft.ui.main_window import MainWindow
from framecraft.ui.panels.export_panel import BatchExportDialog


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(scope="module")
def font_manager(qapp):
    fm = FontManager()
    fm.initialize()
    return fm


def test_auto_color_schemes_high_contrast_and_cycling(tmp_path: Path, font_manager: FontManager, qapp):
    # Create a rich alpine-blue + warm-ochre photo
    img = Image.new("RGB", (240, 160), (26, 98, 152))
    for y in range(90, 160):
        for x in range(240):
            img.putpixel((x, y), (168, 118, 68))
    p = tmp_path / "alpine.jpg"
    img.save(str(p), format="JPEG")

    schemes = generate_photo_color_schemes(p)
    assert len(schemes) == 3
    for s in schemes:
        bg = parse_hex_color(s["frame_color"])
        fg = parse_hex_color(s["text_color"])
        assert _contrast_ratio(bg, fg) >= 5.0, f"Low contrast in {s}"

    # Verify MainWindow cycling + Ctrl+Z undo restores original frame color
    photo = inspect_photo_metadata(p)
    win = MainWindow(
        font_manager,
        AppConfig(),
        persist_settings=False,
        preset_manager=PresetManager(path=tmp_path / "p_auto.json"),
    )
    win._skip_close_confirm = True
    win._photos = [photo]
    win._current_index = 0
    win._pixmap_cache[str(p)] = QPixmap(str(p))
    win._canvas.set_base_photo_pixmap(win._pixmap_cache[str(p)])
    orig_color = win._active_cfg.frame.color

    win._apply_auto_color_scheme()
    c1 = win._active_cfg.frame.color
    assert c1 == schemes[0]["frame_color"]
    win._apply_auto_color_scheme()
    c2 = win._active_cfg.frame.color
    assert c2 == schemes[1]["frame_color"]
    assert c2 != c1

    # Undo steps back from scheme 2 -> scheme 1 -> original, then redo back to scheme 1!
    assert win.undo_visual_change() is True
    assert win._active_cfg.frame.color == c1
    assert win.undo_visual_change() is True
    assert win._active_cfg.frame.color == orig_color
    assert win.redo_visual_change() is True
    assert win._active_cfg.frame.color == c1

    win.close()
    qapp.processEvents()


def test_single_preset_json_export_import_sanitizes_svg_and_deduplicates(tmp_path: Path):
    pm = PresetManager(path=tmp_path / "presets.json")
    cfg = AppConfig()
    apply_ai_response_to_config(
        {
            "frame": {"enabled": False, "mode": "custom", "top_pct": 0.0, "bottom_pct": 0.0, "left_pct": 0.0, "right_pct": 0.0},
            "blueprint": {
                "name": "新闻联播分享款",
                "elements": [
                    {"id": "t1", "type": "text", "region": "photo", "text": "山河锦绣", "x_pct": 20.0, "y_pct": 92.0},
                ],
            },
        },
        cfg,
    )
    pm.save_preset("新闻联播分享款", cfg)

    shared_file = tmp_path / "shared_cctv.json"
    pm.export_single_preset("新闻联播分享款", shared_file)
    txt = shared_file.read_text(encoding="utf-8")
    assert '"format": "framecraft-preset"' in txt
    assert "api_key" not in txt

    # Inject a hostile SVG into the shared JSON before importing to verify sanitizer runs on import
    data = json.loads(txt)
    data["preset"]["theme"]["ai_blueprint"]["elements"].append(
        {
            "id": "bad_svg",
            "type": "svg",
            "region": "photo",
            "svg_code": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><script>bad()</script><circle cx="5" cy="5" r="4" fill="#fff"/></svg>',
        }
    )
    shared_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    # Importing into the same PresetManager must deduplicate name and strip <script>
    imported = pm.import_single_preset(shared_file)
    assert imported.name == "新闻联播分享款 (导入)"
    els = imported.theme["ai_blueprint"]["elements"]
    svg_el = next(e for e in els if e["type"] == "svg")
    assert "<script" not in svg_el["svg_code"].lower()
    assert "<circle" in svg_el["svg_code"].lower()


def test_batch_export_dialog_tracks_failed_for_retry_and_drains_on_cancel(tmp_path: Path, font_manager: FontManager, qapp):
    p_ok = tmp_path / "ok.jpg"
    p_bad = tmp_path / "bad.jpg"
    Image.new("RGB", (60, 40), (30, 50, 70)).save(str(p_ok), format="JPEG")
    Image.new("RGB", (60, 40), (70, 50, 30)).save(str(p_bad), format="JPEG")
    item_ok = inspect_photo_metadata(p_ok)
    item_bad = inspect_photo_metadata(p_bad)

    cfg = AppConfig()
    cfg.export.output_dir = str(tmp_path / "out_retry")
    dlg = BatchExportDialog([item_ok, item_bad], cfg, PhotoRenderer(font_manager))
    dlg._poll_timer.stop()
    dlg._executor.shutdown(wait=False)

    # Simulate 1 succeeded + 1 failed
    dlg._record_result(ExportResult(source=p_ok, output=tmp_path / "out_retry" / "ok_水印版.jpg", ok=True, canvas_w=80, canvas_h=60))
    dlg._record_result(ExportResult(source=p_bad, output=None, ok=False, message="磁盘忙"))
    dlg._finish()

    assert str(p_ok) in dlg.succeeded_paths()
    assert str(p_bad) not in dlg.succeeded_paths()
    assert len(dlg._failed_photos) == 1
    assert not dlg._btn_retry.isHidden()
    assert "1" in dlg._btn_retry.text()

    # Simulate an in-flight succeeded item sitting in _done_queue when cancel is pressed
    dlg._done_queue.put(ExportResult(source=p_bad, output=tmp_path / "out_retry" / "bad_水印版.jpg", ok=True, canvas_w=80, canvas_h=60))
    dlg._drain_done_queue()
    assert str(p_bad) in dlg.succeeded_paths()
    assert len(dlg._failed_photos) == 0

    dlg.close()
    qapp.processEvents()


def test_streamlined_ui_format_visibility_and_theme_close(tmp_path: Path, qapp, font_manager: FontManager):
    from framecraft.ui.main_window import MainWindow

    img_path = tmp_path / "ui_check.jpg"
    Image.new("RGB", (600, 400), (30, 80, 120)).save(str(img_path), format="JPEG")

    cfg = AppConfig()
    pm = PresetManager(path=tmp_path / "presets.json")
    win = MainWindow(font_manager, cfg, persist_settings=False, preset_manager=pm)
    win._skip_close_confirm = True

    try:
        # 1. ExportPanel hides JPG-only options when PNG/TIFF is chosen
        idx_png = win._export_panel._cb_format.findData("png")
        win._export_panel._cb_format.setCurrentIndex(idx_png)
        assert win._export_panel._sl_quality.isHidden()
        assert win._export_panel._chk_sub0.isHidden()
        idx_jpg = win._export_panel._cb_format.findData("jpg")
        win._export_panel._cb_format.setCurrentIndex(idx_jpg)
        assert not win._export_panel._sl_quality.isHidden()
        assert not win._export_panel._chk_sub0.isHidden()

        # 2. Applying a theme preset and clicking disable returns cleanly to style == "none"
        natgeo = pm.get_by_name("国家地理 · 经典黄框")
        assert natgeo is not None
        win._apply_preset(natgeo)
        assert win._active_cfg.theme.style == "natgeo"
        assert win._btn_undo.isEnabled()

        win._watermark_panel._on_disable_theme()
        assert win._active_cfg.theme.style == "none"
        assert not win._watermark_panel._theme_empty_box.isHidden()
    finally:
        win.close()
        qapp.processEvents()
