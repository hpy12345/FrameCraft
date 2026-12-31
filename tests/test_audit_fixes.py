"""Regression tests verifying all P1/P2/P3 audit fixes."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image
from PySide6.QtWidgets import QApplication

from framecraft.core.blueprint_renderer import resolve_blueprint_text
from framecraft.core.canvas_elements import apply_canvas_delta_to_config
from framecraft.core.exporter import compute_output_path, export_photo
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import compute_frame_margins
from framecraft.core.image_service import PRIO_PREFETCH, PRIO_THUMB, collect_image_files
from framecraft.core.renderer import PhotoRenderer, inspect_photo_metadata
from framecraft.models.ai_blueprint import sanitize_blueprint, sanitize_svg_code
from framecraft.models.ai_settings import AiApiConfig
from framecraft.models.config import AppConfig, ExportConfig
from framecraft.models.presets import PresetManager


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(scope="module")
def font_manager(qapp):
    fm = FontManager()
    fm.initialize()
    return fm


def test_theme_offset_isolated_across_theme_switches(tmp_path: Path, font_manager: FontManager):
    img = tmp_path / "p.jpg"
    Image.new("RGB", (1200, 800), (40, 60, 80)).save(str(img), format="JPEG")
    photo = inspect_photo_metadata(img)
    renderer = PhotoRenderer(font_manager)
    pm = PresetManager(path=tmp_path / "presets.json")

    cfg = AppConfig()
    pm.get_by_name("国家地理 · 经典黄框").apply_to(cfg)
    lay_ng = compute_frame_margins(1200, 800, cfg.frame, theme_style=cfg.theme.style)
    ng_meta = next(e for e in renderer.compute_interactive_elements(photo, lay_ng, cfg) if e.element_id.endswith(":meta"))
    apply_canvas_delta_to_config(cfg, lay_ng, ng_meta, 80.0, -12.0)
    assert "natgeo:meta" in cfg.theme.item_offsets

    # Switching to Pantone (which also has a "meta" slot!) must NOT inherit natgeo's drag offset
    cfg.theme.style = "pantone"
    lay_pan = compute_frame_margins(1200, 800, cfg.frame, theme_style="pantone")
    pan_els_with_ng_off = renderer.compute_interactive_elements(photo, lay_pan, cfg)
    cfg_clean = AppConfig()
    cfg_clean.theme.style = "pantone"
    pan_els_clean = renderer.compute_interactive_elements(photo, lay_pan, cfg_clean)
    pan_meta = next(e for e in pan_els_with_ng_off if e.element_id.endswith(":meta"))
    pan_meta_clean = next(e for e in pan_els_clean if e.element_id.endswith(":meta"))
    assert abs(pan_meta.rect.left() - pan_meta_clean.rect.left()) < 1e-6


def test_16bit_tiff_export_preserves_exif_and_dpi_and_png_notes_downgrade(tmp_path: Path, font_manager: FontManager):
    src = tmp_path / "photo16.tif"
    arr16 = np.full((300, 400, 3), 32000, dtype=np.uint16)
    tifffile.imwrite(
        str(src),
        arr16,
        photometric="rgb",
        resolution=(300.0, 300.0),
        resolutionunit=2,
        extratags=[
            (271, "s", 6, "NIKON", True),
            (272, "s", 10, "NIKON Z 8", True),
            (306, "s", 20, "2026:12:31 12:00:00", True),
        ],
    )
    photo = inspect_photo_metadata(src)
    assert photo.bit_depth == 16
    renderer = PhotoRenderer(font_manager)

    # 1. 16-bit TIFF export must preserve Make, Model, DateTime & DPI
    cfg = AppConfig()
    cfg.export.output_dir = str(tmp_path / "out_tif")
    cfg.export.format_mode = "original"
    cfg.export.preserve_exif = True
    res = export_photo(photo, cfg, renderer)
    assert res.ok and res.output is not None
    with tifffile.TiffFile(res.output) as out_tif:
        page = out_tif.pages[0]
        assert page.dtype == np.uint16
        assert page.tags[271].value == "NIKON"
        assert page.tags[272].value == "NIKON Z 8"
        assert page.tags[306].value == "2026:12:31 12:00:00"
        assert page.tags[282].value[0] / page.tags[282].value[1] == pytest.approx(300.0, rel=1e-3)

    # 2. 16-bit source exported to PNG must explicitly note 8-bit conversion
    cfg_png = AppConfig()
    cfg_png.export.output_dir = str(tmp_path / "out_png")
    cfg_png.export.format_mode = "png"
    res_png = export_photo(photo, cfg_png, renderer)
    assert res_png.ok and "8-bit" in res_png.message


def test_collect_image_files_excludes_custom_output_dir_and_exported_suffix(tmp_path: Path):
    src_dir = tmp_path / "album"
    custom_out = src_dir / "my_custom_exports"
    src_dir.mkdir()
    custom_out.mkdir()
    raw_photo = src_dir / "DSC_0001.jpg"
    re_exported = src_dir / "DSC_0001_水印版.jpg"
    in_custom_out = custom_out / "DSC_0002.jpg"
    for p in (raw_photo, re_exported, in_custom_out):
        Image.new("RGB", (32, 32), (10, 20, 30)).save(str(p), format="JPEG")

    found = collect_image_files([src_dir], exclude_dirs=[custom_out])
    assert found == [raw_photo]
    # Priority sanity: prefetch must outrank background list thumbnails
    assert PRIO_PREFETCH < PRIO_THUMB


def test_batch_export_same_stem_collision_does_not_overwrite(tmp_path: Path):
    dir_a = tmp_path / "day1"
    dir_b = tmp_path / "day2"
    out_dir = tmp_path / "shared_out"
    dir_a.mkdir()
    dir_b.mkdir()
    p_a = dir_a / "IMG_0001.jpg"
    p_b = dir_b / "IMG_0001.jpg"
    Image.new("RGB", (16, 16), (1, 2, 3)).save(str(p_a), format="JPEG")
    Image.new("RGB", (16, 16), (4, 5, 6)).save(str(p_b), format="JPEG")

    exp_cfg = ExportConfig(output_dir=str(out_dir), overwrite_existing=True)
    reserved: set[str] = set()
    out_a = compute_output_path(p_a, exp_cfg, reserved_paths=reserved)
    out_b = compute_output_path(p_b, exp_cfg, reserved_paths=reserved)
    assert out_a != out_b
    assert out_a.parent == out_dir and out_b.parent == out_dir


def test_settings_corruption_preserves_corrupt_bak_and_recovers_from_bak(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    c1 = AppConfig()
    c1.signature.text = "保存的健康配置"
    c1.save(cfg_path)
    c1.signature.text = "第二次保存触发bak"
    c1.save(cfg_path)
    assert cfg_path.with_suffix(".json.bak").is_file()

    # Corrupt active settings.json
    cfg_path.write_text("{broken json!!!", encoding="utf-8")
    recovered = AppConfig.load(cfg_path)
    assert cfg_path.with_suffix(".json.corrupt.bak").is_file()
    assert recovered.signature.text == "保存的健康配置"
    assert getattr(recovered, "_load_warning", "")

    # Corrupted field types should coerce safely without crashing
    bad_types = {"frame": {"custom_top": "not_a_number", "enabled": True}}
    safe_cfg = AppConfig.from_dict(bad_types)
    assert isinstance(safe_cfg.frame.custom_top, float)


def test_ai_key_dpapi_protection_and_svg_whitelist_and_missing_date(tmp_path: Path):
    # 1. API key must not be stored in plaintext on Windows (DPAPI encrypted)
    ai_path = tmp_path / "ai_config.json"
    c = AiApiConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="sk-secret-value-999", model="deepseek-flash")
    c.save(ai_path)
    raw = ai_path.read_text(encoding="utf-8")
    if sys.platform == "win32":
        assert "sk-secret-value-999" not in raw
        assert "dpapi:" in raw
    reloaded = AiApiConfig.load(ai_path)
    assert reloaded.api_key == "sk-secret-value-999"

    # 2. SVG whitelist strips scripts, event handlers, image/foreignObject & external URLs while keeping valid gradients
    hostile_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" onload="alert(1)">'
        '<defs><linearGradient id="g1"><stop offset="0%" stop-color="#112233"/></linearGradient></defs>'
        '<script>evil()</script>'
        '<image href="https://evil.example/track.png" width="50" height="50"/>'
        '<foreignObject><div>x</div></foreignObject>'
        '<circle cx="50" cy="50" r="40" fill="url(#g1)" onclick="hack()"/>'
        '<rect x="0" y="0" width="10" height="10" fill="url(https://evil.example/x.svg#a)"/>'
        '</svg>'
    )
    cleaned = sanitize_svg_code(hostile_svg)
    assert "<script" not in cleaned.lower()
    assert "onload" not in cleaned.lower()
    assert "onclick" not in cleaned.lower()
    assert "<image" not in cleaned.lower()
    assert "foreignobject" not in cleaned.lower()
    assert "evil.example" not in cleaned.lower()
    assert "url(#g1)" in cleaned
    assert "<circle" in cleaned

    # 3. Missing EXIF date must NOT fabricate today's system date
    img = tmp_path / "no_exif.jpg"
    Image.new("RGB", (40, 40), (10, 10, 10)).save(str(img), format="JPEG")
    item = inspect_photo_metadata(img)
    assert resolve_blueprint_text("{{date}}", item, AppConfig()) == ""
    assert resolve_blueprint_text("TITLE · {{date}}", item, AppConfig()) == "TITLE"

    # 4. Duplicate AI element IDs are deduplicated into unique stable IDs
    bp = sanitize_blueprint({
        "name": "ID去重",
        "elements": [
            {"id": "dup", "type": "text", "text": "A"},
            {"id": "dup", "type": "text", "text": "B"},
        ],
    })
    assert bp["elements"][0]["id"] != bp["elements"][1]["id"]
