"""Unit tests for EXIF parsing, brand normalization, and missing-EXIF resilience."""

from pathlib import Path

import piexif
from PIL import Image

from framecraft.core.exif_reader import (
    format_aperture,
    format_exif_text,
    format_focal_length,
    format_iso,
    format_shutter,
    normalize_brand,
    read_exif,
)
from framecraft.models.config import ExifWatermarkConfig
from framecraft.models.photo_item import ExifInfo


def test_brand_normalization():
    assert normalize_brand("NIKON CORPORATION") == ("nikon", "Nikon")
    assert normalize_brand("Canon") == ("canon", "Canon")
    assert normalize_brand("SONY") == ("sony", "SONY")
    assert normalize_brand("FUJIFILM") == ("fujifilm", "FUJIFILM")
    assert normalize_brand("LEICA CAMERA AG") == ("leica", "Leica")
    assert normalize_brand("Hasselblad") == ("hasselblad", "Hasselblad")
    assert normalize_brand("RICOH IMAGING COMPANY, LTD.") == ("ricoh", "RICOH")
    assert normalize_brand("OM Digital Solutions") == ("om_system", "OM SYSTEM")
    assert normalize_brand("OLYMPUS CORPORATION") == ("olympus", "OLYMPUS")
    assert normalize_brand("Panasonic") == ("lumix", "LUMIX")
    assert normalize_brand("Apple") == ("apple", "Apple")
    assert normalize_brand("OPPO") == ("oppo", "OPPO")
    assert normalize_brand("vivo") == ("vivo", "vivo")
    assert normalize_brand("") == ("", "")


def test_value_formatters():
    assert format_focal_length((50, 1)) == "50mm"
    assert format_focal_length((245, 10)) == "24.5mm"
    assert format_aperture((18, 10)) == "f/1.8"
    assert format_aperture((40, 10)) == "f/4"
    assert format_shutter((1, 1000)) == "1/1000s"
    assert format_shutter((1, 2)) == "1/2s"
    assert format_shutter((1, 3)) == "1/3s"
    assert format_shutter((1, 4)) == "1/4s"
    assert format_shutter((8, 10)) == "0.8s"
    assert format_shutter((6, 10)) == "0.6s"
    assert format_shutter((4, 10)) == "0.4s"
    assert format_shutter((3, 10)) == "0.3s"
    assert format_shutter((2, 1)) == "2s"
    assert format_shutter((15, 10)) == "1.5s"
    assert format_shutter((15, 1)) == "15s"
    assert format_iso(100) == "ISO 100"
    assert format_iso("[400]") == "ISO 400"
    assert format_focal_length((10, 0)) == ""  # zero denominator tolerance


def test_read_exif_with_metadata(tmp_path: Path):
    p = tmp_path / "nikon.jpg"
    exif_bytes = piexif.dump(
        {
            "0th": {
                piexif.ImageIFD.Make: b"NIKON CORPORATION",
                piexif.ImageIFD.Model: b"NIKON Z 8",
                piexif.ImageIFD.Orientation: 6,
            },
            "Exif": {
                piexif.ExifIFD.LensModel: b"NIKKOR Z 50mm f/1.2 S",
                piexif.ExifIFD.FocalLength: (50, 1),
                piexif.ExifIFD.FNumber: (12, 10),
                piexif.ExifIFD.ExposureTime: (1, 2000),
                piexif.ExifIFD.ISOSpeedRatings: 64,
                piexif.ExifIFD.DateTimeOriginal: b"2026:12:26 10:15:30",
            },
        }
    )
    Image.new("RGB", (600, 400), (10, 20, 30)).save(str(p), format="JPEG", exif=exif_bytes)
    info = read_exif(p)
    assert info.has_exif is True
    assert info.brand_key == "nikon"
    assert info.brand_display == "Nikon"
    assert info.model == "Nikon Z 8"
    assert info.lens == "NIKKOR Z 50mm f/1.2 S"
    assert info.focal_length == "50mm"
    assert info.aperture == "f/1.2"
    assert info.shutter == "1/2000s"
    assert info.iso == "ISO 64"
    assert info.date_taken == "2026.12.26"
    assert info.orientation == 6


def test_missing_exif_tolerance(tmp_path: Path):
    p = tmp_path / "empty.jpg"
    Image.new("RGB", (400, 300), (100, 120, 140)).save(str(p), format="JPEG")
    info = read_exif(p)
    assert info.has_exif is False
    assert info.brand_key == ""
    assert info.model == ""

    cfg = ExifWatermarkConfig(separator="  ·  ", manual_fallback_text="")
    assert format_exif_text(info, cfg) == ""
    assert format_exif_text(info, cfg, manual_override="Manual 35mm f/2") == "Manual 35mm f/2"
    cfg.manual_fallback_text = "胶片扫描"
    assert format_exif_text(info, cfg) == "胶片扫描"


def test_partial_exif_no_dangling_separators():
    info = ExifInfo(focal_length="35mm", iso="ISO 800", has_exif=True)
    cfg = ExifWatermarkConfig(separator="  ·  ", show_model=True, show_aperture=True, show_shutter=True)
    text = format_exif_text(info, cfg)
    assert text == "35mm  ·  ISO 800"
    assert not text.startswith(" ") and not text.endswith(" ")
