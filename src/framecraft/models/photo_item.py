"""Photo item and EXIF metadata models (with per-photo independent override & selective export)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ExifInfo:
    make: str = ""
    brand_key: str = ""
    brand_display: str = ""
    model: str = ""
    lens: str = ""
    focal_length: str = ""
    aperture: str = ""
    shutter: str = ""
    iso: str = ""
    date_taken: str = ""
    orientation: int = 1
    has_exif: bool = False


@dataclass
class PhotoItem:
    path: Path
    width: int
    height: int
    exif: ExifInfo = field(default_factory=ExifInfo)
    icc_name: str = "未嵌入"
    aspect_label: str = ""
    bit_depth: int = 8
    manual_brand_override: str = ""
    manual_exif_override: str = ""
    export_selected: bool = True
    override_config: dict[str, Any] | None = None

    @property
    def has_override(self) -> bool:
        return self.override_config is not None

    @property
    def display_name(self) -> str:
        return self.path.name

    @property
    def resolution_text(self) -> str:
        return f"{self.width} × {self.height}"
