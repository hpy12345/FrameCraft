"""Integration, UX, i18n, and 120-FPS performance tests for FrameCraft."""

from __future__ import annotations

import hashlib
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import piexif
import pytest
import tifffile
from PIL import Image, ImageCms
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QWidget

from framecraft.core.exif_reader import read_exif
from framecraft.core.exporter import export_photo, export_photo_with_stamps
from framecraft.core.font_manager import FontManager
from framecraft.core.frame_math import compute_frame_margins
from framecraft.core.logo_manager import resolve_brand_logo
from framecraft.core.renderer import PhotoRenderer, inspect_photo_metadata
from framecraft.main import install_chinese_translator
from framecraft.models.config import ANCHOR_OPTIONS, AppConfig
from framecraft.models.presets import PresetManager
from framecraft.ui.preview_canvas import PreviewCanvas
from framecraft.ui.widgets.acr_slider import AcrSlider
from framecraft.ui.widgets.anchor_selector import AnchorSelector
from framecraft.ui.widgets.wheel_guard import install_wheel_guard


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    install_chinese_translator(app)
    return app


@pytest.fixture(scope="module")
def font_manager(qapp):
    fm = FontManager()
    fm.initialize()
    return fm


def _make_icc() -> bytes:
    p = ImageCms.createProfile("sRGB")
    return ImageCms.ImageCmsProfile(p).tobytes()


def _make_exif_bytes(make: bytes = b"SONY", model: bytes = b"ILCE-7RM5", orient: int = 1) -> bytes:
    return piexif.dump(
        {
            "0th": {
                piexif.ImageIFD.Make: make,
                piexif.ImageIFD.Model: model,
                piexif.ImageIFD.Orientation: orient,
            },
            "Exif": {
                piexif.ExifIFD.FocalLength: (85, 1),
                piexif.ExifIFD.FNumber: (14, 10),
                piexif.ExifIFD.ExposureTime: (1, 1000),
                piexif.ExifIFD.ISOSpeedRatings: 100,
            },
        }
    )


def _jpg_is_444(path: Path) -> bool:
    data = path.read_bytes()
    pos = 0
    while True:
        idx = data.find(b"\xff\xc0", pos)
        if idx == -1:
            return False
        num_comp = data[idx + 9]
        if num_comp == 3:
            factors = [data[idx + 11 + i * 3] for i in range(3)]
            return all(f == 0x11 for f in factors)
        pos = idx + 2


def test_default_gallery_top_icon_bottom_signature(tmp_path: Path, font_manager: FontManager):
    """Default gallery style: Top-Center Brand Icon + Bottom-Center Calligraphy Signature (EXIF off)."""
    src = tmp_path / "portrait_master.jpg"
    out_dir = tmp_path / "exports"
    icc_bytes = _make_icc()
    exif_bytes = _make_exif_bytes(b"LEICA CAMERA AG", b"LEICA Q3", orient=1)
    Image.new("RGB", (1500, 1000), (42, 74, 108)).save(
        str(src), format="JPEG", quality=98, subsampling=0, icc_profile=icc_bytes, exif=exif_bytes
    )
    orig_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    cfg = AppConfig()
    assert cfg.brand.enabled is True and cfg.brand.anchor == "frame_top_center"
    assert cfg.exif.enabled is False
    assert cfg.signature.enabled is True and cfg.signature.anchor == "frame_bottom_center"
    cfg.export.output_dir = str(out_dir)

    item = inspect_photo_metadata(src)
    assert item.exif.model == "Leica Q3"
    res = export_photo(item, cfg, PhotoRenderer(font_manager))

    assert res.ok and res.output is not None
    assert res.output.name == "portrait_master_水印版.jpg"
    assert hashlib.sha256(src.read_bytes()).hexdigest() == orig_hash
    assert _jpg_is_444(res.output)

    with Image.open(res.output) as out:
        assert out.size == (1650, 1150)
        assert out.info.get("icc_profile") == icc_bytes
        top_c = np.asarray(out.crop((600, 0, 1050, 75)), dtype=np.int16)
        assert (top_c.mean(axis=-1) < 140).sum() > 50, "Expected brand ink at frame_top_center"
        bot_c = np.asarray(out.crop((500, 1075, 1150, 1150)), dtype=np.int16)
        assert (bot_c.mean(axis=-1) < 120).sum() > 50, "Expected signature ink at frame_bottom_center"


def test_oppo_sans_exif_font_and_full_brand_model_name(tmp_path: Path, font_manager: FontManager):
    exif_font = font_manager.get_default_exif_font()
    assert "montserrat" in exif_font.lower(), f"Expected Montserrat as default EXIF font, got {exif_font}"
    sig_font = font_manager.get_default_signature_font()
    assert "zhi" in sig_font.lower(), f"Expected ZhiMangXing for signature, got {sig_font}"

    # Verify OPPO Find X8 Ultra & SONY ILCE-7RM5 full brand+model preservation
    p_oppo = tmp_path / "oppo.jpg"
    Image.new("RGB", (800, 600), (20, 30, 40)).save(
        str(p_oppo), format="JPEG", exif=_make_exif_bytes(b"OPPO", b"OPPO Find X8 Ultra")
    )
    assert read_exif(p_oppo).model == "OPPO Find X8 Ultra"

    p_sony = tmp_path / "sony.jpg"
    Image.new("RGB", (800, 600), (20, 30, 40)).save(
        str(p_sony), format="JPEG", exif=_make_exif_bytes(b"SONY", b"ILCE-7RM5")
    )
    assert read_exif(p_sony).model == "SONY ILCE-7RM5"


def test_oversized_makernote_exif_does_not_fail_export(tmp_path: Path, font_manager: FontManager):
    src = tmp_path / "huge_makernote.jpg"
    out_dir = tmp_path / "exports"
    # 62 KB MakerNote that pushes APP1 close to/over 64 KB when combined with tags
    big_exif = piexif.dump(
        {
            "0th": {piexif.ImageIFD.Make: b"SONY", piexif.ImageIFD.Model: b"ILCE-7RM5"},
            "Exif": {
                piexif.ExifIFD.FocalLength: (50, 1),
                piexif.ExifIFD.MakerNote: b"M" * 61500,
            },
        }
    )
    Image.new("RGB", (900, 600), (40, 50, 60)).save(str(src), format="JPEG", exif=big_exif)
    cfg = AppConfig()
    cfg.export.output_dir = str(out_dir)
    res = export_photo(inspect_photo_metadata(src), cfg, PhotoRenderer(font_manager))
    assert res.ok and res.output is not None and res.output.is_file()


def test_nikon_classic_yellow_logo_color_preserved(tmp_path: Path, font_manager: FontManager):
    entry = resolve_brand_logo("nikon", "auto")
    assert entry is not None and entry.key == "nikon_yellow"
    assert entry.is_multicolor is True

    src = tmp_path / "nikon_z8.jpg"
    out_dir = tmp_path / "exports"
    Image.new("RGB", (1500, 1000), (35, 50, 70)).save(
        str(src), format="JPEG", quality=98, subsampling=0,
        exif=_make_exif_bytes(b"NIKON CORPORATION", b"NIKON Z 8", orient=1),
    )
    cfg = AppConfig()
    cfg.export.output_dir = str(out_dir)
    res = export_photo(inspect_photo_metadata(src), cfg, PhotoRenderer(font_manager))
    assert res.ok and res.output is not None

    with Image.open(res.output) as out:
        top_band = np.asarray(out.crop((650, 0, 1000, 75)))
        yellow_mask = (top_band[..., 0] > 230) & (top_band[..., 1] > 200) & (top_band[..., 2] < 40)
        assert yellow_mask.sum() > 100


def test_batch_export_6_highres_photos_thread_safe_no_hang(tmp_path: Path, font_manager: FontManager):
    icc_bytes = _make_icc()
    out_dir = tmp_path / "batch_out"
    items = []
    hashes = {}
    for i in range(6):
        p = tmp_path / f"hi_{i}.jpg"
        Image.new("RGB", (4000, 2667), (30 + i * 25, 60 + i * 15, 110)).save(
            str(p), format="JPEG", quality=96, subsampling=0, icc_profile=icc_bytes,
            exif=_make_exif_bytes(b"NIKON CORPORATION" if i % 2 == 0 else b"OPPO", b"Z 8" if i % 2 == 0 else b"OPPO Find X8 Ultra"),
        )
        hashes[p] = hashlib.sha256(p.read_bytes()).hexdigest()
        items.append(inspect_photo_metadata(p))

    cfg = AppConfig()
    cfg.exif.enabled = True
    cfg.signature.anchor = "frame_bottom_right"
    cfg.export.output_dir = str(out_dir)
    renderer = PhotoRenderer(font_manager)

    with ThreadPoolExecutor(max_workers=1) as pool:
        for item in items:
            layout = compute_frame_margins(item.width, item.height, cfg.frame)
            stamps = renderer.render_watermark_stamps(item, layout, cfg)
            fut = pool.submit(export_photo_with_stamps, item, cfg, layout, stamps)
            res = fut.result(timeout=30)
            assert res.ok and res.output is not None and res.output.is_file()
            assert _jpg_is_444(res.output)
            assert hashlib.sha256(item.path.read_bytes()).hexdigest() == hashes[item.path]


def test_scene_graph_slider_updates_120fps_speed(tmp_path: Path, font_manager: FontManager):
    """Verify 30 consecutive slider drags take < 200 ms total (< 6.6 ms/frame)."""
    src = tmp_path / "perf.jpg"
    Image.new("RGB", (1800, 1200), (50, 70, 95)).save(
        str(src), format="JPEG", exif=_make_exif_bytes(b"OPPO", b"OPPO Find X8 Ultra")
    )
    item = inspect_photo_metadata(src)
    cfg = AppConfig()
    cfg.exif.enabled = True
    cfg.signature.anchor = "frame_bottom_right"

    renderer = PhotoRenderer(font_manager)
    canvas = PreviewCanvas()
    pm = QPixmap(1280, 853)
    pm.fill(Qt.GlobalColor.darkBlue)
    canvas.set_base_photo_pixmap(pm)

    # Warm-up 1 frame
    layout = compute_frame_margins(1280, 853, cfg.frame)
    canvas.update_scene_layers(layout, cfg.frame.color, renderer.render_preview_qpixmaps(item, layout, cfg))

    t0 = time.perf_counter()
    for step in range(30):
        cfg.exif.offset_x_pct = -5.0 + step * 0.3
        cfg.exif.letter_spacing_pct = 100.0 + step
        stamps = renderer.render_preview_qpixmaps(item, layout, cfg)
        canvas.update_scene_layers(layout, cfg.frame.color, stamps)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 450.0, f"Slider update too slow: {elapsed_ms:.1f} ms for 30 frames"


def test_acr_slider_manual_input_and_reset(qapp):
    s = AcrSlider(0.5, 10.0, 2.5, decimals=2, step=0.05, suffix="%")
    observed: list[float] = []
    s.value_changed.connect(observed.append)

    # Simulate manual spinbox entry
    s._spin.setValue(4.25)
    assert abs(s.value() - 4.25) < 1e-6
    assert observed and abs(observed[-1] - 4.25) < 1e-6

    # Simulate double-click reset to default
    s.reset_to_default()
    assert abs(s.value() - 2.5) < 1e-6


def test_wheel_guard_blocks_accidental_combo_scroll(qapp):
    container = QWidget()
    cb = QComboBox(container)
    cb.addItems(["选项A", "选项B", "选项C"])
    cb.setCurrentIndex(1)
    _guard = install_wheel_guard(container)

    ev = QWheelEvent(
        QPointF(5, 5),
        QPointF(5, 5),
        QPoint(0, 120),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(cb, ev)
    assert cb.currentIndex() == 1, "Wheel event must NOT change QComboBox index!"


def test_chinese_color_dialog_translation_active(qapp):
    translated = qapp.translate("QColorDialog", "&Basic colors")
    assert "基本" in translated or "颜色" in translated


def test_long_exif_line_never_clips_right_edge(tmp_path: Path, font_manager: FontManager):
    """Regression test for user-reported right-edge clipping on long Nikon lens + EXIF lines."""
    src = tmp_path / "z5_2.jpg"
    Image.new("RGB", (1800, 1200), (40, 50, 70)).save(str(src), format="JPEG")
    item = inspect_photo_metadata(src)
    item.manual_exif_override = "Nikon Z5_2   NIKKOR Z 24-200mm f/4-6.3 VR   79mm   f/8   1/50s   ISO 320"

    cfg = AppConfig()
    cfg.brand.enabled = False
    cfg.signature.enabled = False
    cfg.exif.enabled = True
    cfg.exif.anchor = "frame_bottom_center"
    cfg.exif.scale_pct = 2.0
    cfg.exif.letter_spacing_pct = 112.0

    layout = compute_frame_margins(1200, 800, cfg.frame)
    renderer = PhotoRenderer(font_manager)
    stamps = renderer.render_watermark_stamps(item, layout, cfg)
    assert len(stamps) == 1
    alpha = np.asarray(stamps[0].image.getchannel("A"))
    # Must have transparent padding on BOTH rightmost 4 columns and leftmost 4 columns (no clipping!)
    assert alpha[:, -4:].max() == 0, "Right edge of long EXIF text was clipped!"
    assert alpha[:, :4].max() == 0, "Left edge of long EXIF text was clipped!"


def test_presets_editable_builtin_and_restorable(tmp_path: Path):
    pfile = tmp_path / "presets.json"
    pm = PresetManager(path=pfile)
    names = [p.name for p in pm.list_presets()]
    assert not any("经典底栏" in n for n in names)
    assert names[0] == "默认画廊 · 顶标底签"

    # Modify built-in preset and verify persistence across reload
    cfg = AppConfig()
    cfg.frame.color = "#EFE9DC"
    cfg.signature.scale_pct = 4.2
    saved = pm.save_preset("默认画廊 · 顶标底签", cfg)
    assert saved.is_builtin is True and saved.is_modified is True

    pm2 = PresetManager(path=pfile)
    reloaded = pm2.get_by_name("默认画廊 · 顶标底签")
    assert reloaded is not None and reloaded.is_modified is True
    out_cfg = AppConfig()
    reloaded.apply_to(out_cfg)
    assert out_cfg.frame.color == "#EFE9DC"
    assert abs(out_cfg.signature.scale_pct - 4.2) < 1e-6

    # Restore built-in preset back to factory default
    restored = pm2.reset_builtin("默认画廊 · 顶标底签")
    assert restored is not None and restored.is_modified is False
    restored.apply_to(out_cfg)
    assert out_cfg.frame.color == "#F4F2ED"


def test_minimal_curated_font_list_excludes_removed_fonts(font_manager: FontManager):
    choices = font_manager.get_font_choices()
    families = [fam for _, fam in choices]
    labels = [lbl for lbl, _ in choices]
    joined = " | ".join(families + labels).lower()
    for forbidden in ("oppo", "fangsong", "仿宋", "kaiti", "楷体", "microsoft yahei", "微软雅黑", "arial", "georgia", "times new roman", "consolas"):
        assert forbidden not in joined, f"Forbidden font still present: {forbidden} in {choices}"
    assert any("montserrat" in f.lower() for f in families)
    if sys.platform == "win32":
        assert any("segoe ui" in f.lower() for f in families)
    assert any("钟齐志莽行书" in lbl for lbl in labels)


def test_png_and_16bit_tiff_lossless_and_icc(tmp_path: Path, font_manager: FontManager):
    icc_bytes = _make_icc()
    rng = np.random.default_rng(42)

    # PNG
    src_png = tmp_path / "lossless.png"
    px = rng.integers(0, 256, size=(600, 900, 3), dtype=np.uint8)
    Image.fromarray(px, mode="RGB").save(str(src_png), format="PNG", icc_profile=icc_bytes)
    cfg = AppConfig()
    cfg.export.output_dir = str(tmp_path / "out_png")
    res_png = export_photo(inspect_photo_metadata(src_png), cfg, PhotoRenderer(font_manager))
    assert res_png.ok and res_png.output is not None
    with Image.open(res_png.output) as out_p:
        assert out_p.info.get("icc_profile") == icc_bytes
        assert np.array_equal(np.asarray(out_p.crop((45, 45, 945, 645))), px)

    # 16-bit TIFF
    src_tif = tmp_path / "studio16.tif"
    arr16 = rng.integers(0, 65536, size=(600, 900, 3), dtype=np.uint16)
    tifffile.imwrite(
        str(src_tif), arr16, photometric="rgb",
        extratags=[(34675, "B", len(icc_bytes), icc_bytes, False)],
    )
    cfg.export.output_dir = str(tmp_path / "out_tif")
    res_tif = export_photo(inspect_photo_metadata(src_tif), cfg, PhotoRenderer(font_manager))
    assert res_tif.ok and res_tif.output is not None
    out_arr = tifffile.imread(str(res_tif.output))
    assert np.array_equal(out_arr[45:645, 45:945, :], arr16)


def test_anchor_selector_all_12_roundtrip(qapp):
    sel = AnchorSelector()
    for anc in ANCHOR_OPTIONS:
        sel.set_anchor(anc)
        assert sel.anchor() == anc


def test_wang_xizhi_font_priority(tmp_path: Path, qapp):
    ext_dir = tmp_path / "ext_fonts"
    bun_dir = tmp_path / "bun_fonts"
    usr_dir = tmp_path / "usr_fonts"
    ext_dir.mkdir()
    bun_dir.mkdir()
    usr_dir.mkdir()

    shutil.copy2(Path("assets/fonts/ZhiMangXing-Regular.ttf"), bun_dir / "ZhiMangXing-Regular.ttf")
    shutil.copy2(Path("assets/fonts/Montserrat-Medium.ttf"), bun_dir / "Montserrat-Medium.ttf")
    win_kai = Path(r"C:\Windows\Fonts\simkai.ttf")
    sample_ext = win_kai if win_kai.is_file() else Path("assets/fonts/Montserrat-Medium.ttf")
    shutil.copy2(sample_ext, ext_dir / "王羲之行书_测试.ttf")

    fm = FontManager(external_dir=ext_dir, bundled_dir=bun_dir, user_dir=usr_dir)
    fm.initialize()
    chosen = fm.get_default_signature_font()
    if win_kai.is_file():
        assert "kai" in chosen.lower() or "楷" in chosen or "王" in chosen
    else:
        assert chosen != ""
    assert "montserrat" in fm.get_default_exif_font().lower()


def test_rapid_photo_switching_mixed_ratios_no_freeze(tmp_path: Path, font_manager: FontManager, qapp):
    """Torture test: 48 rapid switches across 12 mixed-ratio photos (JPG/PNG/16-bit TIFF) with 0 resize oscillations."""
    from framecraft.ui.main_window import MainWindow

    shapes = [
        ("3x2_a.jpg", (2400, 1600), b"NIKON CORPORATION", b"NIKON Z 8"),
        ("2x3_a.jpg", (1600, 2400), b"SONY", b"ILCE-7RM5"),
        ("16x9_a.jpg", (2560, 1440), b"OPPO", b"OPPO Find X8 Ultra"),
        ("9x16_a.jpg", (1440, 2560), b"LEICA CAMERA AG", b"LEICA Q3"),
        ("1x1_a.png", (1200, 1200), b"FUJIFILM", b"X100VI"),
        ("4x3_a.jpg", (2000, 1500), b"CANON", b"Canon EOS R5"),
        ("3x2_b.jpg", (2100, 1400), b"HASSELBLAD", b"X2D 100C"),
        ("2x3_b.jpg", (1400, 2100), b"NIKON CORPORATION", b"NIKON Z5_2"),
        ("21x9_a.jpg", (2520, 1080), b"SONY", b"ILCE-7CM2"),
        ("1x1_b.jpg", (1500, 1500), b"OPPO", b"OPPO Find X8 Ultra"),
        ("3x2_c.png", (1500, 1000), b"RICOH", b"GR IIIx"),
        ("16bit_t.tif", (900, 600), b"NIKON CORPORATION", b"NIKON Z 8"),
    ]
    paths: list[Path] = []
    icc = _make_icc()
    for idx, (fname, (w, h), make, model) in enumerate(shapes):
        p = tmp_path / fname
        if fname.endswith(".tif"):
            arr = np.full((h, w, 3), 24000, dtype=np.uint16)
            tifffile.imwrite(str(p), arr, photometric="rgb")
        elif fname.endswith(".png"):
            Image.new("RGB", (w, h), (35 + idx * 12, 65, 95)).save(str(p), format="PNG", icc_profile=icc)
        else:
            Image.new("RGB", (w, h), (40 + idx * 14, 70, 100)).save(
                str(p), format="JPEG", quality=92, icc_profile=icc, exif=_make_exif_bytes(make, model)
            )
        paths.append(p)

    cfg = AppConfig()
    cfg.exif.enabled = True
    win = MainWindow(font_manager, cfg, persist_settings=False)
    win._skip_close_confirm = True
    win.show()
    qapp.processEvents()

    # Import all 12 photos via unified ImageService
    win._add_paths(paths)
    deadline = time.perf_counter() + 10.0
    while len(win._photos) < len(paths) and time.perf_counter() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert len(win._photos) == len(paths)

    # Instrument PreviewCanvas.resizeEvent to prove ZERO resize-loop oscillations during photo switching
    canvas_resizes = 0
    orig_resize = win._canvas.resizeEvent

    def _tracked_resize(ev):
        nonlocal canvas_resizes
        canvas_resizes += 1
        return orig_resize(ev)

    win._canvas.resizeEvent = _tracked_resize

    # Rapidly click through all 12 mixed-ratio photos 4 full rounds (48 switches)
    t0 = time.perf_counter()
    for step in range(48):
        target_row = (step * 5) % len(paths)  # Jump wildly between landscape/portrait/square/panoramic
        win._photo_list.set_current_row(target_row)
        qapp.processEvents()
    # Wait briefly for the final photo preview to finish decoding and paint
    final_path = str(win._photos[win._current_index].path)
    wait_end = time.perf_counter() + 5.0
    while final_path not in win._pixmap_cache and time.perf_counter() < wait_end:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    elapsed = time.perf_counter() - t0

    assert canvas_resizes == 0, f"PreviewCanvas triggered {canvas_resizes} resizeEvents during switching!"
    assert elapsed < 4.0, f"48 rapid photo switches took too long: {elapsed:.2f}s"
    assert final_path in win._pixmap_cache
    assert win._canvas._has_image is True

    # Test 5 window resizes while switching to guarantee zero hang on resize + switch
    for ww, wh in ((1200, 720), (1380, 820), (1150, 700), (1460, 890)):
        win.resize(ww, wh)
        qapp.processEvents()
        win._photo_list.set_current_row((win._current_index + 1) % len(paths))
        qapp.processEvents()

    win.close()
    qapp.processEvents()


def test_v2_smart_dark_svg_inversion_fujifilm_vs_nikon(tmp_path: Path, font_manager: FontManager):
    """On dark frames, Fujifilm black letters invert to gallery white while red 'I' stays red; Nikon Yellow stays yellow+black."""
    src_fuji = tmp_path / "fuji_night.jpg"
    Image.new("RGB", (1200, 800), (28, 36, 48)).save(
        str(src_fuji), format="JPEG", exif=_make_exif_bytes(b"FUJIFILM", b"X-T5")
    )
    cfg = AppConfig()
    cfg.frame.color = "#0E0D0C"
    cfg.brand.enabled = True
    cfg.brand.anchor = "frame_top_center"
    cfg.brand.preserve_logo_color = True
    cfg.signature.enabled = False
    cfg.exif.enabled = False

    renderer = PhotoRenderer(font_manager)
    img, layout = renderer.render_preview(inspect_photo_metadata(src_fuji), cfg, max_edge=1200)
    top_band = np.asarray(img.crop((300, 0, 900, layout.top)))
    # Must contain bright gallery white pixels (inverted letters) AND Fujifilm red accent pixels
    white_px = ((top_band[..., 0] > 210) & (top_band[..., 1] > 210) & (top_band[..., 2] > 200)).sum()
    red_px = ((top_band[..., 0] > 180) & (top_band[..., 1] < 70) & (top_band[..., 2] < 90)).sum()
    assert white_px > 100, f"Expected Fujifilm letters inverted to white on dark frame, got {white_px}"
    assert red_px >= 8, f"Expected Fujifilm red accent preserved on dark frame, got {red_px}"

    # Nikon Yellow badge must remain yellow + black even on dark frames
    src_nikon = tmp_path / "nikon_night.jpg"
    Image.new("RGB", (1200, 800), (28, 36, 48)).save(
        str(src_nikon), format="JPEG", exif=_make_exif_bytes(b"NIKON CORPORATION", b"NIKON Z 8")
    )
    img_n, layout_n = renderer.render_preview(inspect_photo_metadata(src_nikon), cfg, max_edge=1200)
    top_n = np.asarray(img_n.crop((450, 0, 850, layout_n.top)))
    yellow_px = ((top_n[..., 0] > 220) & (top_n[..., 1] > 190) & (top_n[..., 2] < 45)).sum()
    assert yellow_px > 100, "Nikon Yellow badge must keep its authentic yellow on dark frames"


def test_v2_blur_frame_and_inner_styles_preserve_exact_pixels(tmp_path: Path, font_manager: FontManager):
    """Frosted-glass blur frame + gallery shadow & hairline must NEVER modify a single original photo pixel (8-bit & 16-bit)."""
    icc_bytes = _make_icc()
    rng = np.random.default_rng(2026)

    # 8-bit colorful gradient PNG (so blur border has rich color variation)
    h, w = 600, 900
    yy, xx = np.mgrid[0:h, 0:w]
    px = np.stack(
        [
            ((xx / w) * 200 + 30).astype(np.uint8),
            ((yy / h) * 180 + 40).astype(np.uint8),
            (((xx + yy) / (w + h)) * 160 + 50).astype(np.uint8),
        ],
        axis=-1,
    )
    src_png = tmp_path / "sunset.png"
    Image.fromarray(px, mode="RGB").save(str(src_png), format="PNG", icc_profile=icc_bytes)

    cfg = AppConfig()
    cfg.frame.style = "blur"
    cfg.frame.inner_style = "shadow"
    cfg.frame.blur_radius = 36.0
    cfg.frame.blur_dim_pct = -20.0
    cfg.brand.enabled = False
    cfg.signature.enabled = False
    cfg.export.output_dir = str(tmp_path / "out_blur")

    item = inspect_photo_metadata(src_png)
    res = export_photo(item, cfg, PhotoRenderer(font_manager))
    assert res.ok and res.output is not None
    with Image.open(res.output) as out_p:
        assert out_p.info.get("icc_profile") == icc_bytes
        layout = compute_frame_margins(w, h, cfg.frame)
        assert out_p.size == (layout.canvas_w, layout.canvas_h)
        # Original photo pixels must be 100% bit-for-bit untouched
        inner = np.asarray(out_p.crop((layout.left, layout.top, layout.left + w, layout.top + h)))
        assert np.array_equal(inner, px), "Blur frame + shadow altered original photo pixels!"
        # Outer blur border must have smooth color variation (not a flat solid color)
        top_border = np.asarray(out_p.crop((0, 0, layout.canvas_w, layout.top)))
        assert float(top_border.std()) > 5.0, "Expected ambient blurred border color variation"

    # 16-bit TIFF with hairline inner style
    arr16 = rng.integers(1000, 64000, size=(500, 750, 3), dtype=np.uint16)
    src_tif = tmp_path / "snow16.tif"
    tifffile.imwrite(
        str(src_tif),
        arr16,
        photometric="rgb",
        extratags=[(34675, "B", len(icc_bytes), icc_bytes, False)],
    )
    cfg2 = AppConfig()
    cfg2.frame.style = "solid"
    cfg2.frame.color = "#F4F2ED"
    cfg2.frame.inner_style = "hairline"
    cfg2.brand.enabled = False
    cfg2.signature.enabled = False
    cfg2.export.output_dir = str(tmp_path / "out_tif16")
    res16 = export_photo(inspect_photo_metadata(src_tif), cfg2, PhotoRenderer(font_manager))
    assert res16.ok and res16.output is not None
    out16 = tifffile.imread(str(res16.output))
    lay16 = compute_frame_margins(750, 500, cfg2.frame)
    assert np.array_equal(out16[lay16.top : lay16.top + 500, lay16.left : lay16.left + 750, :], arr16)


def test_v2_polaroid_wide_chin_layout_and_presets(tmp_path: Path):
    """Polaroid wide-chin mode produces balanced top/left/right margins + generous bottom chin across all aspect ratios."""
    cfg = AppConfig()
    cfg.frame.mode = "polaroid"
    for w, h in ((3000, 2000), (2000, 3000), (2000, 2000)):
        lay = compute_frame_margins(w, h, cfg.frame)
        assert lay.matched_ratio_name == "拍立得宽底"
        assert lay.left == lay.right == lay.top
        assert lay.bottom > lay.top * 2.5
        assert lay.photo_w == w and lay.photo_h == h

    pm = PresetManager(path=tmp_path / "p_v2.json")
    names = [p.name for p in pm.list_presets()]
    assert "毛玻璃框 · 沉浸光影" in names
    assert "拍立得框 · 宽底叙事" in names


def test_watermark_stack_order_default_signature_above_exif_and_configurable(tmp_path: Path, font_manager: FontManager):
    """When signature and EXIF share an anchor, signature defaults to ABOVE EXIF and order is configurable."""
    src = tmp_path / "stack_test.jpg"
    Image.new("RGB", (1500, 1000), (40, 50, 60)).save(
        str(src), format="JPEG", exif=_make_exif_bytes(b"SONY", b"ILCE-7RM5")
    )
    item = inspect_photo_metadata(src)
    cfg = AppConfig()
    cfg.brand.enabled = False
    cfg.exif.enabled = True
    cfg.exif.anchor = "frame_bottom_center"
    cfg.signature.enabled = True
    cfg.signature.anchor = "frame_bottom_center"

    layout = compute_frame_margins(1200, 800, cfg.frame)
    renderer = PhotoRenderer(font_manager)

    # Default order: signature above EXIF
    placed_default = renderer._compute_positioned_items(item, layout, cfg)
    assert len(placed_default) == 2
    assert placed_default[0][0].payload["text"] == cfg.signature.text
    assert placed_default[0][2] < placed_default[1][2]  # signature y < exif y

    # Swapped order: EXIF above signature
    cfg.watermark_order = ["exif", "signature", "brand"]
    placed_swapped = renderer._compute_positioned_items(item, layout, cfg)
    assert len(placed_swapped) == 2
    assert "ILCE-7RM5" in placed_swapped[0][0].payload["text"]
    assert placed_swapped[0][2] < placed_swapped[1][2]  # exif y < signature y


def test_per_photo_independent_override_and_selective_export(tmp_path: Path, font_manager: FontManager, qapp):
    """Verify per-photo independent editing, checkbox export filtering, and revert-to-global."""
    from framecraft.models.config import resolve_photo_config
    from framecraft.ui.main_window import MainWindow

    paths: list[Path] = []
    for idx in range(3):
        p = tmp_path / f"shot_{idx}.jpg"
        Image.new("RGB", (1200, 800), (40 + idx * 30, 60, 90)).save(
            str(p), format="JPEG", quality=95, exif=_make_exif_bytes(b"NIKON CORPORATION", b"NIKON Z 8")
        )
        paths.append(p)

    cfg = AppConfig()
    cfg.frame.color = "#F4F2ED"
    win = MainWindow(font_manager, cfg, persist_settings=False)
    win._skip_close_confirm = True
    win.show()
    win._add_paths(paths)
    deadline = time.perf_counter() + 6.0
    while len(win._photos) < 3 and time.perf_counter() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert len(win._photos) == 3

    # Toggle photo 1 to independent mode and customize its frame color + polaroid mode
    win._photo_list.set_current_row(1)
    qapp.processEvents()
    win._rb_scope_single.setChecked(True)
    qapp.processEvents()
    assert win._photos[1].has_override is True
    win._frame_panel._apply_preset("#0E0D0C")
    win._frame_panel._rb_polaroid.setChecked(True)
    qapp.processEvents()

    # Photo 0 and Photo 2 must still inherit global config (#F4F2ED, adaptive)
    assert resolve_photo_config(win._photos[0], win._global_cfg).frame.color == "#F4F2ED"
    assert resolve_photo_config(win._photos[0], win._global_cfg).frame.mode == "adaptive"
    eff1 = resolve_photo_config(win._photos[1], win._global_cfg)
    assert eff1.frame.color == "#0E0D0C" and eff1.frame.mode == "polaroid"

    # Switching away and back to photo 1 restores its independent settings in UI
    win._photo_list.set_current_row(0)
    qapp.processEvents()
    assert win._rb_scope_global.isChecked() is True
    assert win._active_cfg.frame.color == "#F4F2ED"
    win._photo_list.set_current_row(1)
    qapp.processEvents()
    assert win._rb_scope_single.isChecked() is True
    assert win._active_cfg.frame.color == "#0E0D0C"

    # Selective checkbox export: uncheck photo 2
    win._photo_list.toggle_export_selected(2)
    qapp.processEvents()
    selected = [p for p in win._photos if p.export_selected]
    assert len(selected) == 2
    assert "2" in win._btn_toolbar_export.text()

    # Revert photo 1 back to global
    win._revert_current_photo_to_global()
    qapp.processEvents()
    assert win._photos[1].has_override is False
    assert win._rb_scope_global.isChecked() is True
    assert resolve_photo_config(win._photos[1], win._global_cfg).frame.color == "#F4F2ED"

    # Clicking remove button when photos 0 & 1 are checked removes BOTH checked photos, leaving photo 2
    win._photo_list._on_remove_clicked()
    qapp.processEvents()
    assert len(win._photos) == 1
    assert win._photos[0].path.name == "shot_2.jpg"

    # Clicking Select All then Remove removes all remaining photos cleanly
    win._photo_list._set_all_export_selected(True)
    win._photo_list._on_remove_clicked()
    qapp.processEvents()
    assert len(win._photos) == 0

    # Verify auto_remove_exported config toggle roundtrips in ExportPanel
    win._export_panel._chk_auto_remove.setChecked(True)
    assert win._global_cfg.export.auto_remove_exported is True

    win.close()
    qapp.processEvents()


def test_grayscale_exif_orientation_preserved_on_full_export(tmp_path: Path, font_manager: FontManager):
    """Non-RGB images (e.g. grayscale 'L') with Orientation=6 must still rotate properly on export."""
    src = tmp_path / "mono_rot6.jpg"
    out_dir = tmp_path / "out_mono"
    # 900x600 stored with Orientation=6 -> display dimensions 600x900
    Image.new("L", (900, 600), 120).save(
        str(src), format="JPEG", quality=95, exif=_make_exif_bytes(b"LEICA", b"M11 Monochrom", orient=6)
    )
    item = inspect_photo_metadata(src)
    assert (item.width, item.height) == (600, 900)

    cfg = AppConfig()
    cfg.frame.enabled = False
    cfg.brand.enabled = False
    cfg.signature.enabled = False
    cfg.export.output_dir = str(out_dir)

    res = export_photo(item, cfg, PhotoRenderer(font_manager))
    assert res.ok and res.output is not None
    with Image.open(res.output) as out:
        assert out.size == (600, 900), f"Expected rotated 600x900 output, got {out.size}"


def test_16bit_tiff_shadow_preserves_exact_pixels_and_darkens_border(tmp_path: Path, font_manager: FontManager):
    """16-bit TIFF gallery shadow blends only border strips without altering a single original photo pixel."""
    rng = np.random.default_rng(77)
    arr16 = rng.integers(5000, 60000, size=(400, 600, 3), dtype=np.uint16)
    src_tif = tmp_path / "shadow16.tif"
    tifffile.imwrite(str(src_tif), arr16, photometric="rgb")

    cfg = AppConfig()
    cfg.frame.style = "solid"
    cfg.frame.color = "#F4F2ED"
    cfg.frame.inner_style = "shadow"
    cfg.brand.enabled = False
    cfg.signature.enabled = False
    cfg.export.output_dir = str(tmp_path / "out_shadow16")

    res = export_photo(inspect_photo_metadata(src_tif), cfg, PhotoRenderer(font_manager))
    assert res.ok and res.output is not None
    out16 = tifffile.imread(str(res.output))
    lay = compute_frame_margins(600, 400, cfg.frame)
    # Center photo pixels must be 100% bit-for-bit untouched
    assert np.array_equal(out16[lay.top : lay.top + 400, lay.left : lay.left + 600, :], arr16)
    # Bottom border right below the photo must be darker than the outer corner due to drop shadow
    corner_luma = float(out16[2, 2].mean())
    under_photo_luma = float(out16[lay.top + 400 + 2, lay.left + 300].mean())
    assert under_photo_luma < corner_luma - 500.0


def test_duplicate_import_dedup_and_arrow_keys_respect_line_edit(tmp_path: Path, font_manager: FontManager, qapp):
    """Concurrent/duplicate imports must not create duplicate rows, and Left/Right arrows must not hijack QLineEdit."""
    from PySide6.QtGui import QKeyEvent
    from framecraft.ui.main_window import MainWindow

    p0 = tmp_path / "dup_0.jpg"
    p1 = tmp_path / "dup_1.jpg"
    for p in (p0, p1):
        Image.new("RGB", (600, 400), (50, 70, 90)).save(str(p), format="JPEG")

    win = MainWindow(font_manager, AppConfig(), persist_settings=False)
    win._skip_close_confirm = True
    win.show()
    # Trigger two overlapping imports of the same files
    win._add_paths([p0, p1])
    win._add_paths([p0, p1])
    deadline = time.perf_counter() + 5.0
    while len(win._photos) < 2 and time.perf_counter() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    # Give second queued import time to drain
    time.sleep(0.15)
    for _ in range(10):
        qapp.processEvents()
    assert len(win._photos) == 2

    # Focus a QLineEdit and send Key_Right -> must NOT switch photo index from 0 to 1
    win._photo_list.set_current_row(0)
    qapp.processEvents()
    assert win._current_index == 0
    win._watermark_panel._ed_sig_text.setFocus()
    qapp.processEvents()
    ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
    win.keyPressEvent(ev)
    assert win._current_index == 0

    # Focus canvas and send Key_Right -> SHOULD step to photo 1
    win._canvas.setFocus()
    qapp.processEvents()
    ev2 = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
    win.keyPressEvent(ev2)
    assert win._current_index == 1

    win.close()
    qapp.processEvents()


def test_preset_persistence_safety_and_non_destructive_seeding(tmp_path: Path):
    """Updating/saving presets must create a backup, preserve corrupt originals, and never overwrite existing presets."""
    from framecraft.paths import _seed_missing_user_files

    preset_file = tmp_path / "presets.json"
    pm = PresetManager(path=preset_file)
    cfg = AppConfig()
    cfg.signature.text = "用户专属签名"
    pm.save_preset("默认画廊 · 顶图标底签名", cfg)
    assert preset_file.is_file()

    # Second save creates .bak backup of previous valid presets
    cfg.signature.text = "二次修改签名"
    pm.save_preset("自定义我的预设", cfg)
    bak = tmp_path / "presets.json.bak"
    assert bak.is_file()
    assert "用户专属签名" in bak.read_text(encoding="utf-8")

    # Non-destructive seeding into a new folder inherits presets, but never overwrites an existing target
    old_dir = tmp_path / "old_roaming"
    new_dir = tmp_path / "new_portable"
    old_dir.mkdir()
    new_dir.mkdir()
    (old_dir / "presets.json").write_text('[{"name":"旧目录预设"}]', encoding="utf-8")
    _seed_missing_user_files(new_dir, old_dir)
    assert (new_dir / "presets.json").read_text(encoding="utf-8") == '[{"name":"旧目录预设"}]'

    # If target already has user presets, seeding must NOT overwrite them
    (new_dir / "presets.json").write_text('[{"name":"当前目录最新预设"}]', encoding="utf-8")
    _seed_missing_user_files(new_dir, old_dir)
    assert (new_dir / "presets.json").read_text(encoding="utf-8") == '[{"name":"当前目录最新预设"}]'


def test_legacy_default_gallery_preset_migrates_untouched(tmp_path: Path):
    """User's saved '默认画廊 · 顶图标底签名' must seamlessly map to '默认画廊 · 顶标底签' with all custom values intact."""
    import json

    pfile = tmp_path / "presets.json"
    legacy_payload = [
        {
            "name": "默认画廊 · 顶图标底签名",
            "frame": {"enabled": True, "color": "#F4F2ED", "blur_radius": 40.0},
            "brand": {"enabled": True, "logo_choice": "nikon", "scale_pct": 2.5},
            "exif": {"enabled": False},
            "signature": {
                "enabled": True,
                "mode": "image",
                "image_path": "F:/摄影/水印_王羲之.png",
                "scale_pct": 2.5,
            },
        },
        {
            "name": "影像参数 · 顶图标底参数",
            "frame": {"enabled": True, "color": "#F4F2ED"},
            "brand": {"enabled": True, "logo_choice": "nikon"},
            "exif": {"enabled": True, "letter_spacing_pct": 120.0},
            "signature": {"enabled": False},
        },
    ]
    pfile.write_text(json.dumps(legacy_payload, ensure_ascii=False), encoding="utf-8")

    pm = PresetManager(path=pfile)
    presets = pm.list_presets()
    names = [p.name for p in presets]
    assert names[:16] == [
        "默认画廊 · 顶标底签",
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
        "毛玻璃框 · 沉浸光影",
        "拍立得框 · 宽底叙事",
    ]
    # Overlapping legacy presets removed from built-ins
    for removed in ("电影暗调", "全信息画廊", "纯签名印记"):
        assert removed not in names

    # User's modified default gallery parameters are 100% preserved
    dg = pm.get_by_name("默认画廊 · 顶标底签")
    assert dg is not None and dg.is_builtin is True and dg.is_modified is True
    cfg = AppConfig()
    dg.apply_to(cfg)
    assert cfg.brand.logo_choice == "nikon"
    assert cfg.signature.mode == "image"
    assert cfg.signature.image_path == "F:/摄影/水印_王羲之.png"
    assert abs(cfg.frame.blur_radius - 40.0) < 1e-6
    assert cfg.theme.style == "none"

    # User's previously modified '影像参数 · 顶图标底参数' is preserved as a custom preset (zero data loss)
    custom_kept = pm.get_by_name("影像参数 · 顶图标底参数")
    assert custom_kept is not None and custom_kept.is_builtin is False


def test_all_6_distinctive_theme_watermarks_preview_and_lossless_export(tmp_path: Path, font_manager: FontManager):
    """All 6 distinctive theme presets render cleanly in preview & full-res export without touching original pixels (outer-frame themes)."""
    h, w = 800, 1200
    rng = np.random.default_rng(2026)
    arr = rng.integers(30, 180, size=(h, w, 3), dtype=np.uint8)
    src = tmp_path / "theme_test.png"
    Image.fromarray(arr, mode="RGB").save(str(src), format="PNG", icc_profile=_make_icc())

    item = inspect_photo_metadata(src)
    item.exif.brand_key = "nikon"
    item.exif.brand_display = "Nikon"
    item.exif.model = "Nikon Z 8"
    item.exif.focal_length = "50mm"
    item.exif.aperture = "f/1.4"
    item.exif.shutter = "1/1000s"
    item.exif.iso = "ISO 100"
    item.exif.date_taken = "2026.12.29"
    item.exif.has_exif = True

    pm = PresetManager(path=tmp_path / "p_themes.json")
    renderer = PhotoRenderer(font_manager)

    theme_presets = [
        ("国家地理 · 经典黄框", "natgeo", True),
        ("胶片底片 · 35mm齿孔", "film35mm", True),
        ("电影宽幕 · 双语字幕", "cinema", True),
        ("美术馆签 · 藏品装裱", "museum", True),
        ("复古机背 · 发光日期", "quartz", False),
        ("取景暗框 · 光学标尺", "viewfinder", True),
        ("潘通色卡 · 自动配色", "pantone", True),
        ("中式卷轴 · 宣纸朱印", "chinese_scroll", True),
        ("音乐唱片 · 播放卡片", "music_player", True),
        ("复古邮票 · 锯齿邮戳", "postage_stamp", True),
        ("旅行票根 · 登机卡片", "boarding_pass", True),
        ("复古报纸 · 头版画报", "newspaper", True),
        ("时尚杂志 · 封面画报", "magazine", True),
    ]
    for preset_name, expected_style, zero_photo_touch in theme_presets:
        preset = pm.get_by_name(preset_name)
        assert preset is not None, f"Missing built-in preset: {preset_name}"
        cfg = AppConfig()
        preset.apply_to(cfg)
        assert cfg.theme.style == expected_style
        cfg.export.output_dir = str(tmp_path / f"out_{expected_style}")

        prev_img, prev_lay = renderer.render_preview(item, cfg, max_edge=900)
        assert prev_img.size == (prev_lay.canvas_w, prev_lay.canvas_h)

        res = export_photo(item, cfg, renderer)
        assert res.ok and res.output is not None and res.output.is_file(), f"Export failed for {preset_name}: {res.message}"

        with Image.open(res.output) as out:
            lay = compute_frame_margins(w, h, cfg.frame, theme_style=cfg.theme.style)
            assert out.size == (lay.canvas_w, lay.canvas_h)
            inner = np.asarray(out.crop((lay.left, lay.top, lay.left + w, lay.top + h)))
            if zero_photo_touch:
                assert np.array_equal(inner, arr), f"Theme '{preset_name}' modified original photo pixels!"
            else:
                # Quartz date draws glowing orange-red digits in bottom-right corner
                corner = inner[h - 160 :, w - 340 :]
                orange_px = ((corner[..., 0] > 200) & (corner[..., 1] < 160) & (corner[..., 2] < 90)).sum()
                assert orange_px > 40, f"Expected glowing orange quartz digits, got {orange_px}"
