"""Highest-quality export pipeline preserving original files, ICC profiles, EXIF (8-bit & 16-bit), and 4:4:4 JPG."""

from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import tifffile
from PIL import Image

from framecraft.core.exif_reader import prepare_exif_bytes_for_export
from framecraft.core.frame_math import FrameLayout
from framecraft.core.renderer import (
    PhotoRenderer,
    WatermarkStamp,
    compose_full_resolution_with_stamps,
)
from framecraft.logging_setup import get_logger
from framecraft.models.config import AppConfig, ExportConfig
from framecraft.models.photo_item import PhotoItem

logger = get_logger("framecraft.exporter")


@dataclass
class ExportResult:
    source: Path
    output: Path | None
    ok: bool
    message: str = ""
    canvas_w: int = 0
    canvas_h: int = 0


def resolve_output_extension(src_path: Path, export_cfg: ExportConfig) -> str:
    mode = export_cfg.format_mode
    if mode == "jpg":
        return ".jpg"
    if mode == "png":
        return ".png"
    if mode == "tiff":
        return ".tif"
    ext = src_path.suffix
    if ext.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
        return ext
    return ".jpg"


def _norm_key(p: Path) -> str:
    try:
        return str(p.resolve()).lower()
    except OSError:
        return str(p.absolute()).lower()


def compute_output_path(
    src_path: Path,
    export_cfg: ExportConfig,
    reserved_paths: set[str] | None = None,
) -> Path:
    """Compute target output path `{stem}_水印版{ext}`, protecting source & same-batch collisions."""
    if export_cfg.output_dir and export_cfg.output_dir.strip():
        out_dir = Path(export_cfg.output_dir.strip())
    else:
        out_dir = src_path.parent / "输出_水印版"

    ext = resolve_output_extension(src_path, export_cfg)
    src_key = _norm_key(src_path)
    reserved = reserved_paths if reserved_paths is not None else set()

    def _is_taken(cand: Path) -> bool:
        k = _norm_key(cand)
        if k == src_key:
            return True
        if k in reserved:
            return True
        if not export_cfg.overwrite_existing and cand.exists():
            return True
        return False

    candidate = out_dir / f"{src_path.stem}_水印版{ext}"
    if not _is_taken(candidate):
        if reserved_paths is not None:
            reserved_paths.add(_norm_key(candidate))
        return candidate

    # If colliding within the same batch across subdirectories, try disambiguating with parent folder name first
    parent_tag = src_path.parent.name.strip()
    if parent_tag and parent_tag not in (".", ".."):
        alt_parent = out_dir / f"{src_path.stem}_{parent_tag}_水印版{ext}"
        if not _is_taken(alt_parent):
            if reserved_paths is not None:
                reserved_paths.add(_norm_key(alt_parent))
            return alt_parent

    idx = 1
    while True:
        alt = out_dir / f"{src_path.stem}_水印版_{idx}{ext}"
        if not _is_taken(alt):
            if reserved_paths is not None:
                reserved_paths.add(_norm_key(alt))
            return alt
        idx += 1


def _extract_16bit_tiff_metadata(
    src: Path,
) -> tuple[list[tuple[Any, ...]], tuple[float, float] | None, int | None, str | None, str | None]:
    """Read standard EXIF/IFD0 tags & DPI resolution from a source TIFF/image for lossless 16-bit writeback."""
    extratags: list[tuple[Any, ...]] = []
    resolution: tuple[float, float] | None = None
    resolution_unit: int | None = None
    description: str | None = None
    software: str | None = None

    # Standard ASCII IFD0 tags safe to round-trip via tifffile extratags (270/305 passed via dedicated kwargs)
    _ASCII_TAGS = (271, 272, 306, 315, 33432)  # Make, Model, DateTime, Artist, Copyright
    seen_codes: set[int] = set()

    if src.suffix.lower() in (".tif", ".tiff"):
        try:
            with tifffile.TiffFile(src) as tif:
                page = tif.pages[0]
                t_desc = page.tags.get(270)
                if t_desc is not None and isinstance(t_desc.value, str) and t_desc.value.strip():
                    description = t_desc.value.strip()
                t_sw = page.tags.get(305)
                if t_sw is not None and isinstance(t_sw.value, str) and t_sw.value.strip():
                    software = t_sw.value.strip()
                for code in _ASCII_TAGS:
                    tag = page.tags.get(code)
                    if tag is not None and isinstance(tag.value, str) and tag.value.strip():
                        val = tag.value.strip()
                        extratags.append((code, "s", len(val.encode("utf-8")) + 1, val, True))
                        seen_codes.add(code)
                xres = page.tags.get(282)
                yres = page.tags.get(283)
                runit = page.tags.get(296)
                if xres is not None and yres is not None:
                    def _rat(v: Any) -> float:
                        if isinstance(v, tuple) and len(v) == 2 and v[1]:
                            return float(v[0]) / float(v[1])
                        return float(v)
                    rx, ry = _rat(xres.value), _rat(yres.value)
                    if rx > 0 and ry > 0:
                        resolution = (rx, ry)
                if runit is not None:
                    try:
                        resolution_unit = int(runit.value)
                    except (TypeError, ValueError):
                        pass
        except Exception as exc:
            logger.warning("Failed to read TIFF metadata tags from %s: %s", src, exc)

    # Fallback via Pillow getexif() for tags not yet captured
    try:
        with Image.open(src) as img:
            exif = img.getexif()
            if exif:
                if description is None and isinstance(exif.get(270), str) and exif.get(270).strip():
                    description = exif.get(270).strip()
                if software is None and isinstance(exif.get(305), str) and exif.get(305).strip():
                    software = exif.get(305).strip()
                for code in _ASCII_TAGS:
                    if code in seen_codes:
                        continue
                    val = exif.get(code)
                    if isinstance(val, str) and val.strip():
                        s = val.strip()
                        extratags.append((code, "s", len(s.encode("utf-8")) + 1, s, True))
                        seen_codes.add(code)
    except Exception as exc:
        logger.debug("Pillow EXIF fallback skipped for %s: %s", src, exc)

    return extratags, resolution, resolution_unit, description, software


def export_photo_with_stamps(
    photo: PhotoItem,
    config: AppConfig,
    layout: FrameLayout,
    stamps: list[WatermarkStamp],
    *,
    reserved_paths: set[str] | None = None,
) -> ExportResult:
    """100% pure Pillow/numpy thread-safe export. ZERO Qt calls — safe on worker threads."""
    src = photo.path
    try:
        out_path = compute_output_path(src, config.export, reserved_paths=reserved_paths)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if _norm_key(out_path) == _norm_key(src):
            return ExportResult(source=src, output=None, ok=False, message="拒绝覆盖原文件")

        rendered = compose_full_resolution_with_stamps(photo, config, layout, stamps)
        ext_low = out_path.suffix.lower()
        icc_bytes = rendered.icc_bytes if config.export.preserve_icc else None

        if rendered.array_u16 is not None and ext_low in (".tif", ".tiff"):
            extratags: list[tuple[Any, ...]] = []
            resolution: tuple[float, float] | None = None
            res_unit: int | None = None
            description: str | None = None
            software: str | None = None
            if icc_bytes:
                extratags.append((34675, "B", len(icc_bytes), icc_bytes, False))
            if config.export.preserve_exif:
                meta_tags, resolution, res_unit, description, software = _extract_16bit_tiff_metadata(src)
                extratags.extend(meta_tags)
            extrasamples = [2] if rendered.is_rgba else None
            write_kwargs: dict[str, Any] = {
                "photometric": "rgb",
                "extrasamples": extrasamples,
                "compression": "adobe_deflate",
                "extratags": extratags if extratags else None,
            }
            if description:
                write_kwargs["description"] = description
            if software:
                write_kwargs["software"] = software
            if resolution is not None:
                write_kwargs["resolution"] = resolution
                if res_unit in (1, 2, 3):
                    write_kwargs["resolutionunit"] = res_unit
            tifffile.imwrite(str(out_path), rendered.array_u16, **write_kwargs)
            cw, ch = rendered.layout.canvas_w, rendered.layout.canvas_h
            del rendered
            gc.collect()
            return ExportResult(
                source=src,
                output=out_path,
                ok=True,
                message="16-bit 无损 TIFF 导出成功",
                canvas_w=cw,
                canvas_h=ch,
            )

        exif_bytes: bytes | None = None
        if config.export.preserve_exif:
            exif_bytes = prepare_exif_bytes_for_export(
                src, rendered.layout.canvas_w, rendered.layout.canvas_h
            )

        downgraded_from_16 = rendered.bit_depth == 16
        if rendered.pil_image is not None:
            out_img = rendered.pil_image
        else:
            arr8 = np.clip(
                np.round(rendered.array_u16.astype(np.float32) / 257.0), 0, 255
            ).astype(np.uint8)
            out_img = Image.fromarray(arr8, mode="RGBA" if rendered.is_rgba else "RGB")

        save_kwargs: dict[str, Any] = {}
        if icc_bytes:
            save_kwargs["icc_profile"] = icc_bytes

        if ext_low in (".jpg", ".jpeg"):
            if out_img.mode != "RGB":
                out_img = out_img.convert("RGB")
            save_kwargs["quality"] = max(1, min(100, int(config.export.jpg_quality)))
            save_kwargs["subsampling"] = 0 if config.export.jpg_subsampling_zero else 2
            save_kwargs["optimize"] = True
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            out_img.save(str(out_path), format="JPEG", **save_kwargs)
        elif ext_low == ".png":
            save_kwargs["compress_level"] = 6
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            out_img.save(str(out_path), format="PNG", **save_kwargs)
        elif ext_low in (".tif", ".tiff"):
            save_kwargs["compression"] = "tiff_adobe_deflate"
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            out_img.save(str(out_path), format="TIFF", **save_kwargs)
        else:
            return ExportResult(source=src, output=None, ok=False, message=f"不支持的导出格式: {ext_low}")

        cw, ch = rendered.layout.canvas_w, rendered.layout.canvas_h
        del out_img
        del rendered
        gc.collect()
        if downgraded_from_16 and ext_low == ".png":
            msg = "已转为 8-bit 无损 PNG 导出（如需保留 16-bit 请选 TIFF 格式）"
        elif downgraded_from_16 and ext_low in (".jpg", ".jpeg"):
            msg = "已转为 8-bit JPG 导出（原图为 16-bit）"
        else:
            msg = "导出成功"
        return ExportResult(
            source=src,
            output=out_path,
            ok=True,
            message=msg,
            canvas_w=cw,
            canvas_h=ch,
        )
    except Exception as exc:
        logger.exception("Export failed for %s", src)
        gc.collect()
        return ExportResult(source=src, output=None, ok=False, message=str(exc))


def export_photo(
    photo: PhotoItem,
    config: AppConfig,
    renderer: PhotoRenderer,
    *,
    reserved_paths: set[str] | None = None,
) -> ExportResult:
    """Convenience wrapper for single-shot/headless export (runs Qt stamp rendering on caller thread)."""
    from framecraft.core.frame_math import compute_frame_margins

    layout = compute_frame_margins(
        photo.width, photo.height, config.frame, theme_style=config.theme.style
    )
    stamps = renderer.render_watermark_stamps(photo, layout, config)
    return export_photo_with_stamps(photo, config, layout, stamps, reserved_paths=reserved_paths)
