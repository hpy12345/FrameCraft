"""Highest-quality export pipeline preserving original files, ICC profiles, EXIF, and 4:4:4 JPG."""

from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path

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
from framecraft.models.config import AppConfig, ExportConfig
from framecraft.models.photo_item import PhotoItem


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


def compute_output_path(src_path: Path, export_cfg: ExportConfig) -> Path:
    """Compute target output path `{stem}_水印版{ext}`, protecting source from overwrite."""
    if export_cfg.output_dir and export_cfg.output_dir.strip():
        out_dir = Path(export_cfg.output_dir.strip())
    else:
        out_dir = src_path.parent / "输出_水印版"

    ext = resolve_output_extension(src_path, export_cfg)
    candidate = out_dir / f"{src_path.stem}_水印版{ext}"

    if candidate.resolve() == src_path.resolve():
        candidate = out_dir / f"{src_path.stem}_水印版_1{ext}"

    if not export_cfg.overwrite_existing and candidate.exists():
        idx = 1
        while True:
            alt = out_dir / f"{src_path.stem}_水印版_{idx}{ext}"
            if not alt.exists() and alt.resolve() != src_path.resolve():
                return alt
            idx += 1
    return candidate


def export_photo_with_stamps(
    photo: PhotoItem,
    config: AppConfig,
    layout: FrameLayout,
    stamps: list[WatermarkStamp],
) -> ExportResult:
    """100% pure Pillow/numpy thread-safe export. ZERO Qt calls — safe on worker threads."""
    src = photo.path
    try:
        out_path = compute_output_path(src, config.export)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.resolve() == src.resolve():
            return ExportResult(source=src, output=None, ok=False, message="拒绝覆盖原文件")

        rendered = compose_full_resolution_with_stamps(photo, config, layout, stamps)
        ext_low = out_path.suffix.lower()
        icc_bytes = rendered.icc_bytes if config.export.preserve_icc else None

        if rendered.array_u16 is not None and ext_low in (".tif", ".tiff"):
            extratags = []
            if icc_bytes:
                extratags.append((34675, "B", len(icc_bytes), icc_bytes, False))
            extrasamples = [2] if rendered.is_rgba else None
            tifffile.imwrite(
                str(out_path),
                rendered.array_u16,
                photometric="rgb",
                extrasamples=extrasamples,
                compression="adobe_deflate",
                extratags=extratags if extratags else None,
            )
            cw, ch = rendered.layout.canvas_w, rendered.layout.canvas_h
            del rendered
            gc.collect()
            return ExportResult(
                source=src, output=out_path, ok=True,
                message="16-bit 无损 TIFF 导出成功", canvas_w=cw, canvas_h=ch,
            )

        exif_bytes: bytes | None = None
        if config.export.preserve_exif:
            exif_bytes = prepare_exif_bytes_for_export(
                src, rendered.layout.canvas_w, rendered.layout.canvas_h
            )

        if rendered.pil_image is not None:
            out_img = rendered.pil_image
        else:
            arr8 = np.clip(
                np.round(rendered.array_u16.astype(np.float32) / 257.0), 0, 255
            ).astype(np.uint8)
            out_img = Image.fromarray(arr8, mode="RGBA" if rendered.is_rgba else "RGB")

        save_kwargs: dict = {}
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
        return ExportResult(
            source=src, output=out_path, ok=True,
            message="导出成功", canvas_w=cw, canvas_h=ch,
        )
    except Exception as exc:
        gc.collect()
        return ExportResult(source=src, output=None, ok=False, message=str(exc))


def export_photo(
    photo: PhotoItem,
    config: AppConfig,
    renderer: PhotoRenderer,
) -> ExportResult:
    """Convenience single-thread/main-thread export helper."""
    from framecraft.core.frame_math import compute_frame_margins

    layout = compute_frame_margins(photo.width, photo.height, config.frame, theme_style=config.theme.style)
    stamps = renderer.render_watermark_stamps(photo, layout, config)
    return export_photo_with_stamps(photo, config, layout, stamps)
