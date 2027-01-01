"""Unit & integration tests for AI Watermark Blueprint, multi-turn refinement, live editing, and lossless export."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image, ImageCms
from PySide6.QtWidgets import QApplication

from framecraft.core.ai_client import (
    analyze_reference_image,
    build_full_and_zoom_sheet_data_url,
    build_ruler_zoom_sheet_data_url,
    encode_pil_image_data_url,
    encode_reference_image_data_url,
    extract_json_object,
    is_deepseek_model,
    request_ai_visual_self_refinement,
    request_ai_watermark_iteration,
)
from framecraft.core.blueprint_renderer import resolve_blueprint_text
from framecraft.core.exporter import export_photo
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import compute_frame_margins
from framecraft.core.renderer import PhotoRenderer, inspect_photo_metadata
from framecraft.models.ai_blueprint import (
    apply_ai_response_to_config,
    audit_blueprint_issues,
    sanitize_blueprint,
    sanitize_svg_code,
    snapshot_config_for_ai,
)
from framecraft.models.ai_settings import AiApiConfig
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


def _sample_ai_payload() -> dict:
    return {
        "summary": "已复刻参考图的暖白宽底画廊排版，包含品牌图标、动态相机参数、自动色卡与分割线。",
        "frame": {
            "enabled": True,
            "style": "solid",
            "color": "#F5F2EB",
            "inner_style": "shadow",
            "mode": "custom",
            "top_pct": 6.0,
            "bottom_pct": 18.0,
            "left_pct": 5.5,
            "right_pct": 5.5,
        },
        "blueprint": {
            "name": "徕卡风色卡画廊",
            "border_decoration": "double_line",
            "decoration_color": "#C8BCA8",
            "elements": [
                {
                    "id": "el_logo",
                    "name": "品牌图标",
                    "type": "brand_logo",
                    "region": "frame_bottom",
                    "x_pct": 0.0,
                    "y_pct": 36.0,
                    "size_pct": 2.4,
                    "align": "left",
                    "logo_choice": "auto",
                    "preserve_color": True,
                    "color": "#1A1A1A",
                },
                {
                    "id": "el_model",
                    "name": "相机机型",
                    "type": "text",
                    "region": "frame_bottom",
                    "text": "{{model}}  ·  {{date}}",
                    "x_pct": 0.0,
                    "y_pct": 72.0,
                    "max_w_pct": 48.0,
                    "align": "left",
                    "font_style": "sans",
                    "bold": True,
                    "size_pct": 1.8,
                    "color": "#222222",
                },
                {
                    "id": "el_sep",
                    "name": "底部竖线",
                    "type": "line",
                    "region": "frame_bottom",
                    "x1_pct": 50.0,
                    "y1_pct": 22.0,
                    "x2_pct": 50.0,
                    "y2_pct": 78.0,
                    "color": "#C4B9A5",
                    "width_pct": 0.16,
                },
                {
                    "id": "el_exif",
                    "name": "曝光参数",
                    "type": "text",
                    "region": "frame_bottom",
                    "text": "{{exif}}",
                    "x_pct": 100.0,
                    "y_pct": 34.0,
                    "max_w_pct": 44.0,
                    "align": "right",
                    "font_style": "sans",
                    "size_pct": 1.7,
                    "color": "#4A4844",
                },
                {
                    "id": "el_pal",
                    "name": "自动色卡",
                    "type": "palette",
                    "region": "frame_bottom",
                    "x_pct": 100.0,
                    "y_pct": 72.0,
                    "w_pct": 32.0,
                    "h_pct": 34.0,
                    "align": "right",
                    "count": 5,
                    "show_hex": False,
                    "card_style": False,
                },
            ],
        },
    }


def test_ai_api_config_separate_persistence(tmp_path: Path):
    cfg_path = tmp_path / "ai_config.json"
    c = AiApiConfig(
        provider="openai",
        base_url="https://api.openai.com/v1/",
        api_key="sk-test-secret-12345",
        model="gpt-4o",
    )
    assert c.is_configured() is True
    assert c.normalized_endpoint() == "https://api.openai.com/v1/chat/completions"
    c.save(cfg_path)

    loaded = AiApiConfig.load(cfg_path)
    assert loaded.provider == "openai"
    assert loaded.api_key == "sk-test-secret-12345"
    assert loaded.model == "gpt-4o"


def test_extract_json_object_handles_fences_and_prose():
    raw = '好的，这是我为您复刻的水印方案：\n```json\n{"summary": "完成", "blueprint": {"name": "测试", "elements": []}}\n```\n希望您喜欢！'
    parsed = extract_json_object(raw)
    assert parsed["summary"] == "完成"
    assert parsed["blueprint"]["name"] == "测试"


def test_extract_json_object_repairs_svg_quotes_trailing_commas_and_truncation():
    # Unescaped double quotes + raw newline inside svg_code + trailing comma
    broken_svg = (
        '{"summary": "ok", "blueprint": {"name": "台标", "elements": ['
        '{"id": "g1", "type": "svg", "svg_code": "<svg xmlns="http://www.w3.org/2000/svg"\nviewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="#1B75D0"/></svg>"},'
        ']}}'
    )
    parsed = extract_json_object(broken_svg)
    assert parsed["blueprint"]["name"] == "台标"
    assert "<svg" in parsed["blueprint"]["elements"][0]["svg_code"]

    # Truncated mid-way through element #2 (simulating finish_reason=length)
    truncated = (
        '{"summary": "ok", "frame": {"enabled": false}, "blueprint": {"name": "新闻", "elements": ['
        '{"id": "e1", "type": "rect", "x_pct": 0, "y_pct": 90, "w_pct": 100, "h_pct": 10, "fill": "#0B3A8C"},'
        '{"id": "e2", "type": "text", "text": "未说完就截断了'
    )
    salvaged = extract_json_object(truncated)
    assert salvaged["blueprint"]["name"] == "新闻"
    assert len(salvaged["blueprint"]["elements"]) == 1
    assert salvaged["blueprint"]["elements"][0]["id"] == "e1"


def test_placeholder_resolution_cleans_missing_fields(tmp_path: Path):
    p = tmp_path / "sample.jpg"
    Image.new("RGB", (600, 400), (40, 60, 80)).save(str(p), format="JPEG")
    item = inspect_photo_metadata(p)
    item.exif.model = "Nikon Z 8"
    item.exif.focal_length = "50mm"
    item.exif.aperture = "f/1.4"
    item.exif.shutter = ""
    item.exif.iso = "ISO 100"
    item.exif.date_taken = "2026.12.31"
    cfg = AppConfig()
    cfg.signature.text = "林间晚来榕"

    assert resolve_blueprint_text("{{model}} · {{lens}} · {{date}}", item, cfg) == "Nikon Z 8  ·  2026.12.31"
    assert resolve_blueprint_text("{{exif}} | {{signature}}", item, cfg) == "50mm   f/1.4   ISO 100 | 林间晚来榕"


def test_ai_blueprint_render_lossless_export_and_preset_roundtrip(tmp_path: Path, font_manager: FontManager):
    """AI blueprint renders in preview & full-res export with 0 photo pixels touched and roundtrips in presets.json."""
    h, w = 800, 1200
    rng = np.random.default_rng(99)
    arr = rng.integers(30, 210, size=(h, w, 3), dtype=np.uint8)
    src = tmp_path / "ai_test.png"
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.fromarray(arr, mode="RGB").save(str(src), format="PNG", icc_profile=icc)

    item = inspect_photo_metadata(src)
    item.exif.brand_key = "nikon"
    item.exif.brand_display = "Nikon"
    item.exif.model = "Nikon Z 8"
    item.exif.focal_length = "50mm"
    item.exif.aperture = "f/1.4"
    item.exif.shutter = "1/1000s"
    item.exif.iso = "ISO 100"
    item.exif.date_taken = "2026.12.31"

    cfg = AppConfig()
    bp, summary = apply_ai_response_to_config(_sample_ai_payload(), cfg)
    assert cfg.theme.style == "ai_custom"
    assert len(bp["elements"]) == 5
    assert "复刻" in summary
    cfg.export.output_dir = str(tmp_path / "out_ai")

    renderer = PhotoRenderer(font_manager)
    prev_img, prev_lay = renderer.render_preview(item, cfg, max_edge=900)
    assert prev_img.size == (prev_lay.canvas_w, prev_lay.canvas_h)

    res = export_photo(item, cfg, renderer)
    assert res.ok and res.output is not None and res.output.is_file()
    with Image.open(res.output) as out:
        lay = compute_frame_margins(w, h, cfg.frame, theme_style=cfg.theme.style)
        assert out.size == (lay.canvas_w, lay.canvas_h)
        assert out.info.get("icc_profile") == icc
        # Outer-region AI blueprint must leave original photo pixels 100% bit-for-bit untouched
        inner = np.asarray(out.crop((lay.left, lay.top, lay.left + w, lay.top + h)))
        assert np.array_equal(inner, arr)

    # Save as custom preset and verify zero API-key leakage & exact reload
    pfile = tmp_path / "presets.json"
    pm = PresetManager(path=pfile)
    pm.save_preset("AI 徕卡色卡", cfg)
    raw_txt = pfile.read_text(encoding="utf-8")
    assert "sk-" not in raw_txt
    pm2 = PresetManager(path=pfile)
    reloaded = pm2.get_by_name("AI 徕卡色卡")
    assert reloaded is not None
    cfg2 = AppConfig()
    reloaded.apply_to(cfg2)
    assert cfg2.theme.style == "ai_custom"
    assert cfg2.theme.ai_blueprint["name"] == "徕卡风色卡画廊"
    assert len(cfg2.theme.ai_blueprint["elements"]) == 5


def test_ai_multi_turn_client_and_live_ui_editing(tmp_path: Path, font_manager: FontManager, qapp):
    """Multi-turn AI iteration sends reference image + live manual edits, updates UI inspector, and supports rollback."""
    ref_img = tmp_path / "ref_watermark.png"
    Image.new("RGB", (1600, 1200), (240, 235, 225)).save(str(ref_img), format="PNG")
    data_url = encode_reference_image_data_url(ref_img, max_edge=640)
    assert data_url.startswith("data:image/jpeg;base64,")

    api_cfg = AiApiConfig(base_url="https://example.com/v1", api_key="sk-mock", model="gpt-4o")
    turn1_payload = _sample_ai_payload()
    turn2_payload = _sample_ai_payload()
    turn2_payload["summary"] = "已按要求将文字放大并改为暗调黑底画框。"
    turn2_payload["frame"]["color"] = "#101014"
    turn2_payload["blueprint"]["elements"][1]["size_pct"] = 2.6

    captured_calls: list[list[dict]] = []

    def _fake_post(_api, messages, **_kwargs):
        captured_calls.append(messages)
        idx = len(captured_calls)
        return json.dumps(turn1_payload if idx == 1 else turn2_payload, ensure_ascii=False)

    with patch("framecraft.core.ai_client._post_chat_completion", side_effect=_fake_post):
        out1 = request_ai_watermark_iteration(api_cfg, "复刻这张参考图", reference_image_path=ref_img)
        assert out1["blueprint"]["name"] == "徕卡风色卡画廊"
        # Turn 1 must attach vision image_url
        assert isinstance(captured_calls[0][-1]["content"], list)
        assert any(c.get("type") == "image_url" for c in captured_calls[0][-1]["content"])

        # Apply to MainWindow and verify per-element live UI editing works like native watermarks!
        win = MainWindow(
            font_manager,
            AppConfig(),
            persist_settings=False,
            preset_manager=PresetManager(path=tmp_path / "win_p.json"),
        )
        win._skip_close_confirm = True
        win._on_ai_blueprint_generated(out1)
        assert win._active_cfg.theme.style == "ai_custom"
        assert win._watermark_panel._cb_ai_el.count() == 5

        # User manually edits element #1 ("相机机型") in the UI slider/textbox between AI turns
        win._watermark_panel._cb_ai_el.setCurrentIndex(1)
        win._watermark_panel._ed_ai_el_text.setText("{{model}}  |  CUSTOM")
        win._watermark_panel._sl_ai_el_size.set_value(2.4, emit_signal=True)
        assert win._active_cfg.theme.ai_blueprint["elements"][1]["text"] == "{{model}}  |  CUSTOM"
        assert abs(win._active_cfg.theme.ai_blueprint["elements"][1]["size_pct"] - 2.4) < 1e-6

        # Turn 2 passes live snapshot containing user's manual edit to AI
        snap = snapshot_config_for_ai(win._active_cfg)
        assert snap["blueprint"]["elements"][1]["text"] == "{{model}}  |  CUSTOM"
        out2 = request_ai_watermark_iteration(
            api_cfg,
            "改成暗调黑底，字号再放大",
            history=[{"role": "user", "content": "复刻"}, {"role": "assistant", "content": out1["summary"]}],
            current_state=snap,
        )
        assert "CUSTOM" in captured_calls[1][-1]["content"]
        win._on_ai_blueprint_generated(out2)
        assert win._active_cfg.frame.color == "#101014"

        win.close()
        qapp.processEvents()


def test_ai_gradient_svg_shadow_and_visual_self_refinement(tmp_path: Path, font_manager: FontManager, qapp):
    """Gradient fading bars, inline SVG icons, text shadow/pill/edge clamping, and 2-pass visual critique work end-to-end."""
    src = tmp_path / "scene.jpg"
    Image.new("RGB", (1200, 800), (42, 68, 96)).save(str(src), format="JPEG")
    item = inspect_photo_metadata(src)

    broadcast_payload = {
        "summary": "测试画内渐变通栏 + 矢量地球仪 SVG + 阴影/胶囊文字。",
        "frame": {"enabled": False, "style": "solid", "color": "#FFFFFF", "inner_style": "none", "mode": "custom", "top_pct": 0.0, "bottom_pct": 0.0, "left_pct": 0.0, "right_pct": 0.0},
        "blueprint": {
            "name": "新闻联播测试",
            "elements": [
                {
                    "id": "fade_bar",
                    "name": "渐隐蓝条",
                    "type": "rect",
                    "region": "photo",
                    "x_pct": 14.0,
                    "y_pct": 88.0,
                    "w_pct": 40.0,
                    "h_pct": 3.0,
                    "fill": "#123F86",
                    "fill_end": "#0A2858",
                    "fill_alpha": 0.96,
                    "fill_end_alpha": 0.0,
                    "gradient_dir": "horizontal",
                },
                {
                    "id": "globe_svg",
                    "name": "地球仪矢量标",
                    "type": "svg",
                    "region": "photo",
                    "x_pct": 2.0,
                    "y_pct": 90.0,
                    "w_pct": 10.0,
                    "h_pct": 5.0,
                    "keep_aspect": True,
                    "svg_code": "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><circle cx='50' cy='50' r='40' fill='#1B75D0'/></svg>",
                },
                {
                    "id": "bottom_text",
                    "name": "底部边缘防裁切测试",
                    "type": "text",
                    "region": "photo",
                    "text": "2026.12.31",
                    "x_pct": 7.0,
                    "y_pct": 99.6,
                    "max_w_pct": 14.0,
                    "align": "center",
                    "font_style": "sans",
                    "bold": True,
                    "shadow": True,
                    "bg_color": "#C8161D",
                    "bg_radius_pct": 18.0,
                    "size_pct": 2.0,
                    "color": "#FFFFFF",
                },
            ],
        },
    }

    cfg = AppConfig()
    bp, _ = apply_ai_response_to_config(broadcast_payload, cfg)
    assert cfg.frame.enabled is False
    assert bp["elements"][0]["fill_end"] == "#0A2858"
    assert abs(bp["elements"][0]["fill_end_alpha"] - 0.0) < 1e-6
    assert bp["elements"][1]["type"] == "svg"
    assert "<svg" in bp["elements"][1]["svg_code"]
    assert bp["elements"][2]["shadow"] is True
    assert bp["elements"][2]["bg_color"] == "#C8161D"

    renderer = PhotoRenderer(font_manager)
    rendered, lay = renderer.render_preview(item, cfg, max_edge=960)
    assert rendered.size == (lay.canvas_w, lay.canvas_h)
    # In-photo overlay must actually draw visible pixels on the lower third
    arr = np.asarray(rendered)
    assert arr[-20:, :, :].std() > 5.0

    # Pass-2 closed-loop visual self-refinement sends BOTH reference & rendered preview images
    preview_data_url = encode_pil_image_data_url(rendered, max_edge=640)
    api_cfg = AiApiConfig(base_url="https://api.deepseek.com", api_key="sk-mock", model="deepseek-flash")
    seen_msgs: list[list[dict]] = []

    def _fake_post(_api, messages, **_kwargs):
        seen_msgs.append(messages)
        return json.dumps(broadcast_payload, ensure_ascii=False)

    with patch("framecraft.core.ai_client._post_chat_completion", side_effect=_fake_post):
        refined = request_ai_visual_self_refinement(
            api_cfg,
            src,
            preview_data_url,
            snapshot_config_for_ai(cfg),
            original_instruction="精准复刻",
        )
        assert refined["blueprint"]["name"] == "新闻联播测试"
        content = seen_msgs[0][-1]["content"]
        assert isinstance(content, list)
        img_blocks = [b for b in content if b.get("type") == "image_url"]
        assert len(img_blocks) == 2

    # UI live inspector handles svg proportional scaling and text shadow toggle cleanly
    win = MainWindow(
        font_manager,
        AppConfig(),
        persist_settings=False,
        preset_manager=PresetManager(path=tmp_path / "win_p2.json"),
    )
    win._skip_close_confirm = True
    win._on_ai_blueprint_generated(broadcast_payload)
    assert win._watermark_panel._cb_ai_el.count() == 3

    # Select SVG element (index 1) and resize width from 10% -> 15% (height should scale 5% -> 7.5%)
    win._watermark_panel._cb_ai_el.setCurrentIndex(1)
    win._watermark_panel._sl_ai_el_size.set_value(15.0, emit_signal=True)
    svg_el = win._active_cfg.theme.ai_blueprint["elements"][1]
    assert abs(svg_el["w_pct"] - 15.0) < 1e-6
    assert abs(svg_el["h_pct"] - 7.5) < 1e-6

    # Select text element (index 2) and toggle shadow off
    win._watermark_panel._cb_ai_el.setCurrentIndex(2)
    assert win._watermark_panel._chk_ai_el_shadow.isChecked() is True
    win._watermark_panel._chk_ai_el_shadow.setChecked(False)
    assert win._active_cfg.theme.ai_blueprint["elements"][2]["shadow"] is False

    win.close()
    qapp.processEvents()


def test_deepseek_specialized_visual_pipeline_auditor_and_repair(tmp_path: Path, font_manager: FontManager):
    """Verify DeepSeek visual pre-analyzer, ruler sheets, layout auditor, 3-stop gradient, SVG & repair retry."""
    # 1. Model detection
    ds_cfg = AiApiConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="sk-ds", model="deepseek-flash")
    oa_cfg = AiApiConfig(provider="openai", base_url="https://api.openai.com/v1", api_key="sk-oa", model="gpt-4o")
    assert is_deepseek_model(ds_cfg) is True
    assert is_deepseek_model(oa_cfg) is False

    # 2. Outer frame vs photo-overlay local visual pre-analysis
    framed_p = tmp_path / "framed_ref.png"
    framed = np.full((600, 900, 3), (244, 242, 237), dtype=np.uint8)
    rng = np.random.default_rng(7)
    framed[40:490, 50:850] = rng.integers(10, 220, size=(450, 800, 3), dtype=np.uint8)
    Image.fromarray(framed, mode="RGB").save(str(framed_p), format="PNG")
    f_info = analyze_reference_image(framed_p)
    assert f_info["has_outer_frame"] is True
    assert f_info["borders_pct"]["bottom"] >= 14.0
    assert f_info["frame_hex"].startswith("#F")

    overlay_p = tmp_path / "overlay_ref.png"
    ov = rng.integers(40, 200, size=(900, 600, 3), dtype=np.uint8)
    ov[820:900, :120] = (196, 24, 32)   # vivid red time badge
    ov[820:900, 120:] = (10, 34, 89)    # deep broadcast blue bar
    Image.fromarray(ov, mode="RGB").save(str(overlay_p), format="PNG")
    ov_info = analyze_reference_image(overlay_p)
    assert ov_info["has_outer_frame"] is False
    assert ov_info["focus_zone"] == "bottom"
    assert len(ov_info["zone_palette"]) >= 2

    # 3. Magnified ruler sheets encode cleanly
    zoom_url = build_ruler_zoom_sheet_data_url(overlay_p, focus_y_range=ov_info["focus_y_range"])
    full_zoom_url = build_full_and_zoom_sheet_data_url(overlay_p, focus_y_range=ov_info["focus_y_range"], label="REF")
    assert zoom_url.startswith("data:image/jpeg;base64,")
    assert full_zoom_url.startswith("data:image/jpeg;base64,")

    # 4. DeepSeek Pass-1 attaches 2 images (original + ruler zoom), extra DeepSeek guidance, and error-aware retry
    calls: list[tuple[list[dict], dict]] = []
    valid_reply = json.dumps(
        {
            "analysis": {"layout_type": "photo_overlay", "palette_hex": ["#0A2259", "#C41820"]},
            "summary": "DeepSeek 精准复刻广播通栏",
            "frame": {"enabled": False},
            "blueprint": {
                "name": "广播新闻通栏",
                "elements": [
                    {
                        "id": "bar",
                        "name": "金属渐变主条",
                        "type": "rect",
                        "region": "photo",
                        "x_pct": 14.0,
                        "y_pct": 90.0,
                        "w_pct": 86.0,
                        "h_pct": 6.0,
                        "fill": "#FFFFFF",
                        "fill_mid": "#E2E8F0",
                        "fill_end": "#94A3B8",
                        "shadow": True,
                    },
                    {
                        "id": "badge_svg",
                        "name": "含&字符矢量标",
                        "type": "svg",
                        "region": "photo",
                        "x_pct": 1.0,
                        "y_pct": 90.0,
                        "w_pct": 12.0,
                        "h_pct": 6.0,
                        "shadow": True,
                        "svg_code": "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><title>A & B</title><circle cx='50' cy='50' r='40' fill='#1B75D0'/></svg>",
                    },
                ],
            },
        },
        ensure_ascii=False,
    )

    def _fake_post(_api, messages, **kwargs):
        calls.append((messages, kwargs))
        if len(calls) == 1:
            return '{"summary": "broken", "blueprint": {"name": "x", "elements": ['  # malformed JSON -> trigger repair
        return valid_reply

    with patch("framecraft.core.ai_client._post_chat_completion", side_effect=_fake_post):
        out = request_ai_watermark_iteration(
            ds_cfg,
            "",
            reference_image_path=overlay_p,
            current_state={"target_canvas": {"width": 1500, "height": 1000, "aspect_label": "3:2", "orientation": "landscape"}},
        )
        assert len(calls) == 2
        # Pass-1 system prompt includes DeepSeek-specialized directives & attaches 2 images (ref + ruler zoom)
        sys_msg = calls[0][0][0]["content"]
        assert "DeepSeek" in sys_msg
        assert calls[0][1]["temperature"] == pytest.approx(0.15)
        user_blocks = calls[0][0][-1]["content"]
        assert isinstance(user_blocks, list)
        assert len([b for b in user_blocks if b.get("type") == "image_url"]) == 2
        # Error-aware repair retry drops temperature to 0.05 and reports parse error
        assert calls[1][1]["temperature"] == pytest.approx(0.05)
        assert "上一轮回复未能解析" in calls[1][0][-1]["content"]
        assert out["blueprint"]["elements"][0]["fill_mid"] == "#E2E8F0"
        assert out["blueprint"]["elements"][0]["shadow"] is True
        # Bare '&' inside SVG survived XML sanitization!
        assert "<circle" in out["blueprint"]["elements"][1]["svg_code"]

    # 5. Deterministic layout auditor catches low contrast & overlapping texts + zero-height region guard
    bad_bp = {
        "name": "缺陷测试",
        "elements": [
            {"id": "r1", "name": "深蓝条", "type": "rect", "region": "photo", "x_pct": 0, "y_pct": 90, "w_pct": 100, "h_pct": 8, "fill": "#0A2259"},
            {"id": "t1", "name": "暗字标题", "type": "text", "region": "photo", "text": "看不清", "x_pct": 50, "y_pct": 94, "size_pct": 3.0, "color": "#111A30"},
            {"id": "t2", "name": "重叠副标", "type": "text", "region": "photo", "text": "撞在一起", "x_pct": 50, "y_pct": 94.5, "size_pct": 2.5, "color": "#FFFFFF"},
        ],
    }
    issues = audit_blueprint_issues(bad_bp, {"enabled": False})
    assert any("对比度过低" in s for s in issues)
    assert any("重叠" in s for s in issues)

    # Stranded frame_bottom element gets deterministically remapped to photo when frame.enabled=False
    cfg_guard = AppConfig()
    apply_ai_response_to_config(
        {
            "frame": {"enabled": False},
            "blueprint": {
                "name": "区域兜底",
                "elements": [{"id": "t", "type": "text", "region": "frame_bottom", "text": "HI", "x_pct": 50, "y_pct": 50}],
            },
        },
        cfg_guard,
    )
    assert cfg_guard.theme.ai_blueprint["elements"][0]["region"] == "photo"
    assert cfg_guard.theme.ai_blueprint["elements"][0]["y_pct"] >= 86.0

    # Render 3-stop gradient + shadowed SVG end-to-end
    cfg_render = AppConfig()
    apply_ai_response_to_config(json.loads(valid_reply), cfg_render)
    photo = inspect_photo_metadata(overlay_p)
    rendered, _ = PhotoRenderer(font_manager).render_preview(photo, cfg_render, max_edge=640)
    assert rendered.width > 0 and rendered.height > 0
    assert sanitize_svg_code("<svg viewBox='0 0 10 10'><title>X & Y</title><rect width='10' height='10'/></svg>") != ""

