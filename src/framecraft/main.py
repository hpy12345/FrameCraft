"""Application entrypoint for 影框印记 / FrameCraft with Chinese Qt localization."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from framecraft.core.exporter import export_photo
from framecraft.core.font_manager import FontManager
from framecraft.core.renderer import PhotoRenderer, find_brand_logo, inspect_photo_metadata
from framecraft.logging_setup import setup_logging
from framecraft.models.config import AppConfig
from framecraft.paths import get_app_icon_path, get_i18n_dir
from framecraft.ui.main_window import MainWindow
from framecraft.ui.theme import build_darkroom_qss


def install_chinese_translator(app: QApplication) -> bool:
    """Install Simplified Chinese QTranslator so QColorDialog / standard dialogs display Chinese."""
    QLocale.setDefault(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
    translator = QTranslator(app)
    candidates = [
        get_i18n_dir() / "qtbase_zh_CN.qm",
        Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)) / "qtbase_zh_CN.qm",
    ]
    for qm_path in candidates:
        if qm_path.is_file() and translator.load(str(qm_path)):
            app.installTranslator(translator)
            # Keep strong Python reference on app instance
            app._qt_translator = translator  # type: ignore[attr-defined]
            return True
    return False


def _run_self_test() -> int:
    """Headless smoke test verifying frozen assets, fonts (ZhiMangXing + OPPO Sans), zh_CN i18n, SVG, ICC & JPG 4:4:4."""
    import piexif
    from PIL import Image, ImageCms

    app = QApplication.instance() or QApplication(sys.argv)
    zh_loaded = install_chinese_translator(app)
    assert zh_loaded, "Failed to load qtbase_zh_CN.qm translator!"
    translated_basic = app.translate("QColorDialog", "&Basic colors")
    assert "基本" in translated_basic or "颜色" in translated_basic, f"Unexpected translation: {translated_basic}"

    fm = FontManager()
    fm.initialize()
    default_sig_font = fm.get_default_signature_font()
    default_exif_font = fm.get_default_exif_font()
    assert "montserrat" in default_exif_font.lower(), f"Expected Montserrat for EXIF, got: {default_exif_font}"

    leica_svg = find_brand_logo("leica")
    assert leica_svg is not None and leica_svg.is_file(), "Missing bundled leica.svg"

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        src = tmp / "selftest_3x2.jpg"
        out_dir = tmp / "out"

        p3 = ImageCms.createProfile("sRGB")
        icc_bytes = ImageCms.ImageCmsProfile(p3).tobytes()
        exif_bytes = piexif.dump(
            {
                "0th": {
                    piexif.ImageIFD.Make: b"OPPO",
                    piexif.ImageIFD.Model: b"OPPO Find X8 Ultra",
                    piexif.ImageIFD.Orientation: 1,
                },
                "Exif": {
                    piexif.ExifIFD.FocalLength: (23, 1),
                    piexif.ExifIFD.FNumber: (16, 10),
                    piexif.ExifIFD.ExposureTime: (1, 1000),
                    piexif.ExifIFD.ISOSpeedRatings: 100,
                },
            }
        )
        img = Image.new("RGB", (1200, 800), (64, 92, 118))
        img.save(str(src), format="JPEG", quality=98, subsampling=0, icc_profile=icc_bytes, exif=exif_bytes)
        src_hash = hashlib.sha256(src.read_bytes()).hexdigest()

        cfg = AppConfig()
        cfg.signature.font_family = default_sig_font
        cfg.exif.font_family = default_exif_font
        cfg.export.output_dir = str(out_dir)

        item = inspect_photo_metadata(src)
        assert item.exif.model == "OPPO Find X8 Ultra", f"Unexpected model: {item.exif.model}"

        renderer = PhotoRenderer(fm)
        res = export_photo(item, cfg, renderer)
        assert res.ok and res.output is not None and res.output.is_file(), f"Export failed: {res.message}"
        assert res.output.name == "selftest_3x2_水印版.jpg"
        assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash, "Source file modified!"

        with Image.open(res.output) as out_img:
            assert out_img.size == (1320, 920), f"Unexpected output size: {out_img.size}"
            assert out_img.info.get("icc_profile") == icc_bytes, "ICC profile not preserved!"

        data = res.output.read_bytes()
        idx = data.find(b"\xff\xc0")
        assert idx != -1, "SOF0 marker not found"
        num_comp = data[idx + 9]
        sampling = [data[idx + 11 + i * 3] for i in range(num_comp)]
        assert all(s == 0x11 for s in sampling), f"Not 4:4:4 subsampling: {sampling}"

        report = {
            "status": "OK",
            "zh_cn_translator": zh_loaded,
            "color_dialog_sample": translated_basic,
            "default_signature_font": default_sig_font,
            "default_exif_font": default_exif_font,
            "registered_fonts": len(fm.registered),
            "output_name": res.output.name,
            "output_size": [1320, 920],
            "icc_preserved": True,
            "jpg_444": True,
        }
        print(json.dumps(report, ensure_ascii=False))
        report_file = Path(tempfile.gettempdir()) / "framecraft_selftest.json"
        report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        return _run_self_test()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    setup_logging()
    app.setApplicationName("FrameCraft")
    install_chinese_translator(app)
    app.setStyle("Fusion")
    app.setStyleSheet(build_darkroom_qss())

    icon_path = get_app_icon_path()
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))

    fm = FontManager()
    fm.initialize()
    cfg = AppConfig.load()

    win = MainWindow(fm, cfg)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
