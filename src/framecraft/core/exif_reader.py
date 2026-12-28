"""Fast single-pass EXIF extraction, full Brand+Model naming, and oversized-APP1 safe export."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import exifread
from PIL import ExifTags, Image

from framecraft.models.config import ExifWatermarkConfig
from framecraft.models.photo_item import ExifInfo

# Ordered rules: (match substrings in lowercase Make, brand_key, display_name)
_BRAND_RULES: list[tuple[tuple[str, ...], str, str]] = [
    (("hasselblad",), "hasselblad", "Hasselblad"),
    (("leica",), "leica", "Leica"),
    (("om digital", "om system"), "om_system", "OM SYSTEM"),
    (("olympus",), "olympus", "OLYMPUS"),
    (("fujifilm", "fuji photo"), "fujifilm", "FUJIFILM"),
    (("canon",), "canon", "Canon"),
    (("nikon",), "nikon", "Nikon"),
    (("sony",), "sony", "SONY"),
    (("ricoh",), "ricoh", "RICOH"),
    (("pentax", "asahi"), "pentax", "PENTAX"),
    (("panasonic", "lumix"), "lumix", "LUMIX"),
    (("sigma",), "sigma", "SIGMA"),
    (("apple",), "apple", "Apple"),
    (("dji",), "dji", "DJI"),
    (("oppo",), "oppo", "OPPO"),
    (("oneplus",), "oneplus", "OnePlus"),
    (("vivo",), "vivo", "vivo"),
    (("xiaomi", "redmi"), "xiaomi", "Xiaomi"),
    (("huawei", "honor"), "huawei", "HUAWEI"),
]


def normalize_brand(make: str, model: str = "") -> tuple[str, str]:
    """Normalize camera Make (or Model fallback) into (brand_key, brand_display)."""
    combined = (make or "").strip()
    low = combined.lower()
    for needles, key, display in _BRAND_RULES:
        if any(n in low for n in needles):
            return key, display

    model_low = (model or "").lower()
    for needles, key, display in _BRAND_RULES:
        if any(n in model_low for n in needles):
            return key, display

    if combined:
        clean_key = re.sub(r"[^a-z0-9]+", "_", low).strip("_")
        return clean_key, combined
    return "", ""


def _clean_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        try:
            text = val.decode("utf-8", errors="ignore")
        except Exception:
            text = ""
    else:
        text = str(val)
    return text.replace("\x00", "").strip()


def _format_full_model_name(raw_model: str, brand_display: str) -> str:
    """Format complete Brand + Model display string (e.g. 'OPPO Find X8 Ultra', 'Nikon Z 8', 'SONY ILCE-7RM5')."""
    m = _clean_text(raw_model)
    if not m:
        return ""

    # Strip verbose corporate legal prefixes
    for corp in (
        "NIKON CORPORATION ",
        "OM Digital Solutions ",
        "OLYMPUS CORPORATION ",
        "RICOH IMAGING COMPANY, LTD. ",
        "LEICA CAMERA AG ",
        "FUJI PHOTO FILM CO., LTD. ",
    ):
        if m.lower().startswith(corp.lower()):
            m = m[len(corp) :].strip()

    if not brand_display:
        return m

    # If model already starts with brand name (any casing), normalize prefix to brand_display
    pattern = re.compile(rf"^{re.escape(brand_display)}(?:[\s\-_]+|$)", re.IGNORECASE)
    if pattern.match(m):
        rest = pattern.sub("", m).strip()
        return f"{brand_display} {rest}".strip() if rest else brand_display

    # Handle Panasonic / Lumix special case (avoid "LUMIX DMC-GX85" doubling if "Panasonic" was stripped)
    if brand_display.upper() == "LUMIX" and m.lower().startswith("panasonic "):
        m = m[len("panasonic ") :].strip()
        if m.lower().startswith("lumix"):
            rest = m[len("lumix") :].strip(" -_")
            return f"LUMIX {rest}".strip()

    return f"{brand_display} {m}".strip()


def _ratio_to_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if hasattr(val, "num") and hasattr(val, "den"):
        try:
            den = float(val.den)
            return None if den == 0 else float(val.num) / den
        except Exception:
            return None
    if hasattr(val, "numerator") and hasattr(val, "denominator"):
        try:
            den = float(val.denominator)
            return None if den == 0 else float(val.numerator) / den
        except Exception:
            return None
    if isinstance(val, tuple) and len(val) == 2:
        try:
            den = float(val[1])
            return None if den == 0 else float(val[0]) / den
        except Exception:
            return None
    s = str(val).strip()
    if "/" in s:
        parts = s.split("/", 1)
        try:
            den = float(parts[1])
            return None if den == 0 else float(parts[0]) / den
        except Exception:
            return None
    try:
        return float(s)
    except Exception:
        return None


def _fmt_number(num: float, max_decimals: int = 1) -> str:
    if abs(num - round(num)) < 1e-3:
        return str(int(round(num)))
    return f"{num:.{max_decimals}f}".rstrip("0").rstrip(".")


def format_focal_length(raw: Any) -> str:
    val = _ratio_to_float(raw)
    if val is None or val <= 0:
        return ""
    return f"{_fmt_number(val, 1)}mm"


def format_aperture(raw: Any) -> str:
    val = _ratio_to_float(raw)
    if val is None or val <= 0:
        return ""
    return f"f/{_fmt_number(val, 1)}"


def format_shutter(raw: Any) -> str:
    val = _ratio_to_float(raw)
    if val is None or val <= 0:
        return ""
    if val < 1.0:
        inv = 1.0 / val
        denom = round(inv)
        # Use fractional shutter (1/Xs) for fast exposures (<= 0.25s) or clean reciprocals >= 2 (e.g. 1/2s, 1/3s)
        if denom >= 2 and (val <= 0.25 or abs(inv - denom) / inv < 0.02):
            return f"1/{denom}s"
        return f"{_fmt_number(val, 1)}s"
    if val >= 10.0:
        return f"{_fmt_number(val, 0)}s"
    return f"{_fmt_number(val, 1)}s"


def format_iso(raw: Any) -> str:
    if raw is None:
        return ""
    s = _clean_text(raw).strip("[]() ")
    if not s:
        return ""
    match = re.search(r"\d+", s)
    if not match:
        return ""
    return f"ISO {int(match.group(0))}"


def format_date_taken(raw: Any) -> str:
    s = _clean_text(raw)
    if not s:
        return ""
    m = re.match(r"(\d{4})[:\-/](\d{2})[:\-/](\d{2})", s)
    if m:
        return f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
    return s


def _parse_orientation(raw: Any) -> int:
    if raw is None:
        return 1
    if isinstance(raw, int):
        return raw if 1 <= raw <= 8 else 1
    s = _clean_text(raw)
    m = re.search(r"[1-8]", s)
    if m:
        return int(m.group(0))
    low = s.lower()
    if "rotated 90 cw" in low:
        return 6
    if "rotated 90 ccw" in low:
        return 8
    if "rotated 180" in low:
        return 3
    return 1


def _first_val(tag_val: Any) -> Any:
    if tag_val is None:
        return None
    if hasattr(tag_val, "values"):
        vals = tag_val.values
        if isinstance(vals, (list, tuple)):
            return vals[0] if vals else None
        return vals
    return tag_val


def extract_exif_from_pil(img: Image.Image) -> dict[str, Any]:
    """Fast C-backed Pillow header EXIF extraction (< 1 ms, no pixel decode)."""
    data: dict[str, Any] = {}
    try:
        exif = img.getexif()
        if not exif:
            return data
        tag_map = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
        try:
            exif_ifd = exif.get_ifd(0x8769)
            for k, v in exif_ifd.items():
                tag_map[ExifTags.TAGS.get(k, k)] = v
        except Exception:
            pass
        data["make"] = _clean_text(tag_map.get("Make"))
        data["model"] = _clean_text(tag_map.get("Model"))
        data["lens"] = _clean_text(tag_map.get("LensModel"))
        data["focal"] = tag_map.get("FocalLength") or tag_map.get("FocalLengthIn35mmFilm")
        data["aperture"] = tag_map.get("FNumber")
        data["shutter"] = tag_map.get("ExposureTime")
        data["iso"] = tag_map.get("ISOSpeedRatings") or tag_map.get("PhotographicSensitivity")
        data["date"] = _clean_text(tag_map.get("DateTimeOriginal") or tag_map.get("DateTime"))
        data["orientation"] = _parse_orientation(tag_map.get("Orientation"))
    except Exception:
        pass
    return data


def _read_via_exifread_fast(path: Path) -> dict[str, Any]:
    """Bounded exifread fallback used ONLY when Pillow getexif() found nothing."""
    data: dict[str, Any] = {}
    try:
        if path.stat().st_size > 80 * 1024 * 1024:
            return data
        with path.open("rb") as f:
            tags = exifread.process_file(f, details=False)
        if not tags:
            return data
        data["make"] = _clean_text(tags.get("Image Make"))
        data["model"] = _clean_text(tags.get("Image Model"))
        data["lens"] = _clean_text(tags.get("EXIF LensModel"))
        data["focal"] = _first_val(tags.get("EXIF FocalLength") or tags.get("EXIF FocalLengthIn35mmFilm"))
        data["aperture"] = _first_val(tags.get("EXIF FNumber"))
        data["shutter"] = _first_val(tags.get("EXIF ExposureTime"))
        data["iso"] = _first_val(
            tags.get("EXIF ISOSpeedRatings") or tags.get("EXIF PhotographicSensitivity")
        )
        data["date"] = _clean_text(
            tags.get("EXIF DateTimeOriginal") or tags.get("Image DateTime")
        )
        data["orientation"] = _parse_orientation(_first_val(tags.get("Image Orientation")))
    except Exception:
        pass
    return data


def build_exif_info_from_raw(raw: dict[str, Any]) -> ExifInfo:
    make = _clean_text(raw.get("make"))
    raw_model = _clean_text(raw.get("model"))
    brand_key, brand_display = normalize_brand(make, raw_model)
    model = _format_full_model_name(raw_model, brand_display)
    lens = _clean_text(raw.get("lens"))
    focal_length = format_focal_length(raw.get("focal"))
    aperture = format_aperture(raw.get("aperture"))
    shutter = format_shutter(raw.get("shutter"))
    iso = format_iso(raw.get("iso"))
    date_taken = format_date_taken(raw.get("date"))
    orientation = _parse_orientation(raw.get("orientation"))

    has_exif = any([make, model, lens, focal_length, aperture, shutter, iso])
    return ExifInfo(
        make=make,
        brand_key=brand_key,
        brand_display=brand_display,
        model=model,
        lens=lens,
        focal_length=focal_length,
        aperture=aperture,
        shutter=shutter,
        iso=iso,
        date_taken=date_taken,
        orientation=orientation,
        has_exif=has_exif,
    )


def read_exif(path: Path) -> ExifInfo:
    """Fast EXIF reader: C-backed Pillow header read first, exifread fallback only if empty."""
    raw: dict[str, Any] = {}
    try:
        with Image.open(path) as img:
            raw = extract_exif_from_pil(img)
    except Exception:
        pass

    has_core = any(raw.get(k) not in (None, "", []) for k in ("make", "model", "focal", "aperture", "shutter", "iso"))
    if not has_core:
        fb = _read_via_exifread_fast(path)
        for k, v in fb.items():
            if raw.get(k) in (None, "", []):
                raw[k] = v

    return build_exif_info_from_raw(raw)


def format_exif_text(
    exif: ExifInfo,
    cfg: ExifWatermarkConfig,
    manual_override: str = "",
) -> str:
    """Build formatted EXIF line according to enabled fields without dangling separators."""
    override = (manual_override or "").strip()
    if override:
        return override

    parts: list[str] = []
    if cfg.show_model and exif.model:
        parts.append(exif.model)
    if cfg.show_lens and exif.lens:
        parts.append(exif.lens)
    if cfg.show_focal and exif.focal_length:
        parts.append(exif.focal_length)
    if cfg.show_aperture and exif.aperture:
        parts.append(exif.aperture)
    if cfg.show_shutter and exif.shutter:
        parts.append(exif.shutter)
    if cfg.show_iso and exif.iso:
        parts.append(exif.iso)
    if cfg.show_date and exif.date_taken:
        parts.append(exif.date_taken)

    if not parts:
        return (cfg.manual_fallback_text or "").strip()
    sep = cfg.separator if cfg.separator else "   "
    return sep.join(parts)


def prepare_exif_bytes_for_export(
    src_path: Path,
    canvas_w: int,
    canvas_h: int,
) -> bytes | None:
    """Preserve original EXIF bytes via piexif, guarding against >64KB JPEG APP1 overflow."""
    try:
        import piexif

        with Image.open(src_path) as img:
            raw_exif = img.info.get("exif")
        if not raw_exif:
            return None
        exif_dict = piexif.load(raw_exif)
        if "0th" in exif_dict and isinstance(exif_dict["0th"], dict):
            exif_dict["0th"][piexif.ImageIFD.Orientation] = 1
        if "Exif" in exif_dict and isinstance(exif_dict["Exif"], dict):
            exif_dict["Exif"][piexif.ExifIFD.PixelXDimension] = int(canvas_w)
            exif_dict["Exif"][piexif.ExifIFD.PixelYDimension] = int(canvas_h)
            # Guard against known piexif TypeError when cameras write SceneType/FileSource as int instead of bytes
            for tag_id in (piexif.ExifIFD.SceneType, piexif.ExifIFD.FileSource):
                val = exif_dict["Exif"].get(tag_id)
                if isinstance(val, int):
                    exif_dict["Exif"][tag_id] = bytes([val & 0xFF])
        exif_dict["thumbnail"] = None
        if "1st" in exif_dict:
            exif_dict["1st"] = {}

        try:
            dumped = piexif.dump(exif_dict)
            if len(dumped) <= 60000:
                return dumped
        except Exception:
            dumped = b""

        # Strip oversized MakerNote (0x927C), UserComment (0x9286), XMLPacket (0x02BC) and retry
        if "Exif" in exif_dict and isinstance(exif_dict["Exif"], dict):
            exif_dict["Exif"].pop(0x927C, None)
            exif_dict["Exif"].pop(0x9286, None)
        if "0th" in exif_dict and isinstance(exif_dict["0th"], dict):
            exif_dict["0th"].pop(0x02BC, None)
        dumped = piexif.dump(exif_dict)
        return dumped if len(dumped) <= 62000 else None
    except Exception:
        return None
