"""Style presets (frame + brand + exif + signature) supporting modification of BOTH built-in and custom presets."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from framecraft.models.config import (
    AppConfig,
    BrandWatermarkConfig,
    ExifWatermarkConfig,
    FrameConfig,
    SignatureWatermarkConfig,
    _filter_kwargs,
    normalize_watermark_order,
)
from framecraft.paths import get_presets_path


@dataclass
class StylePreset:
    name: str
    frame: dict[str, Any]
    brand: dict[str, Any]
    exif: dict[str, Any]
    signature: dict[str, Any]
    watermark_order: list[str] | None = None
    is_builtin: bool = False
    is_modified: bool = False

    def apply_to(self, config: AppConfig) -> None:
        """Apply visual style fields without touching export output directory or quality prefs."""
        config.frame = FrameConfig(**_filter_kwargs(FrameConfig, self.frame))
        config.brand = BrandWatermarkConfig(**_filter_kwargs(BrandWatermarkConfig, self.brand))
        config.exif = ExifWatermarkConfig(**_filter_kwargs(ExifWatermarkConfig, self.exif))
        config.signature = SignatureWatermarkConfig(
            **_filter_kwargs(SignatureWatermarkConfig, self.signature)
        )
        config.watermark_order = normalize_watermark_order(self.watermark_order)

    @classmethod
    def from_config(
        cls,
        name: str,
        config: AppConfig,
        is_builtin: bool = False,
        is_modified: bool = False,
    ) -> "StylePreset":
        return cls(
            name=name.strip(),
            frame=asdict(config.frame),
            brand=asdict(config.brand),
            exif=asdict(config.exif),
            signature=asdict(config.signature),
            watermark_order=normalize_watermark_order(config.watermark_order),
            is_builtin=is_builtin,
            is_modified=is_modified,
        )


def build_builtin_presets() -> list[StylePreset]:
    # 1. Default gallery: Top Brand Icon + Bottom Signature
    p1 = AppConfig()
    p1.brand.enabled = True
    p1.brand.anchor = "frame_top_center"
    p1.exif.enabled = False
    p1.signature.enabled = True
    p1.signature.anchor = "frame_bottom_center"

    # 2. Gallery Camera Specs: Top Brand + Bottom Montserrat Specs
    p2 = AppConfig()
    p2.brand.enabled = True
    p2.brand.anchor = "frame_top_center"
    p2.exif.enabled = True
    p2.exif.anchor = "frame_bottom_center"
    p2.exif.letter_spacing_pct = 106.0
    p2.exif.separator = "   "
    p2.signature.enabled = False

    # 3. Full gallery: Top Brand + Bottom Specs + Bottom-Right Signature
    p3 = AppConfig()
    p3.brand.enabled = True
    p3.brand.anchor = "frame_top_center"
    p3.exif.enabled = True
    p3.exif.anchor = "frame_bottom_center"
    p3.signature.enabled = True
    p3.signature.anchor = "frame_bottom_right"

    # 4. Cinema dark frame
    p4 = AppConfig()
    p4.frame.color = "#0E0D0C"
    p4.brand.enabled = True
    p4.brand.anchor = "frame_top_center"
    p4.brand.color = "#F2F0EC"
    p4.exif.enabled = False
    p4.exif.color = "#D8D4CC"
    p4.signature.enabled = True
    p4.signature.anchor = "frame_bottom_center"
    p4.signature.color = "#F2F0EC"

    # 5. Signature only
    p5 = AppConfig()
    p5.brand.enabled = False
    p5.exif.enabled = False
    p5.signature.enabled = True
    p5.signature.anchor = "frame_bottom_right"
    p5.signature.scale_pct = 3.4

    # 6. Frosted-glass ambient blur darkroom (v2.0)
    p6 = AppConfig()
    p6.frame.style = "blur"
    p6.frame.mode = "adaptive"
    p6.frame.inner_style = "shadow"
    p6.frame.blur_radius = 36.0
    p6.frame.blur_dim_pct = -22.0
    p6.brand.enabled = True
    p6.brand.anchor = "frame_top_center"
    p6.brand.color = "#F4F2ED"
    p6.exif.enabled = True
    p6.exif.anchor = "frame_bottom_center"
    p6.exif.color = "#ECE8E0"
    p6.exif.letter_spacing_pct = 106.0
    p6.signature.enabled = True
    p6.signature.anchor = "frame_bottom_right"
    p6.signature.color = "#F4F2ED"

    # 7. Polaroid wide-chin film gallery (v2.0)
    p7 = AppConfig()
    p7.frame.style = "solid"
    p7.frame.color = "#EFE9DC"
    p7.frame.mode = "polaroid"
    p7.frame.inner_style = "hairline"
    p7.brand.enabled = True
    p7.brand.anchor = "frame_bottom_left"
    p7.brand.color = "#1A1A1A"
    p7.exif.enabled = True
    p7.exif.anchor = "frame_bottom_center"
    p7.exif.color = "#2A2A2A"
    p7.exif.letter_spacing_pct = 106.0
    p7.signature.enabled = True
    p7.signature.anchor = "frame_bottom_right"
    p7.signature.color = "#1A1A1A"

    return [
        StylePreset.from_config("默认画廊 · 顶图标底签名", p1, is_builtin=True),
        StylePreset.from_config("影像参数 · 顶图标底参数", p2, is_builtin=True),
        StylePreset.from_config("全信息画廊", p3, is_builtin=True),
        StylePreset.from_config("电影暗调", p4, is_builtin=True),
        StylePreset.from_config("毛玻璃暗房 · 沉浸光影", p6, is_builtin=True),
        StylePreset.from_config("拍立得宽底 · 叙事胶片", p7, is_builtin=True),
        StylePreset.from_config("纯签名印记", p5, is_builtin=True),
    ]


class PresetManager:
    """Manages built-in presets (now editable & restorable!) and custom user presets."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path if path is not None else get_presets_path()
        self._factory_builtins: list[StylePreset] = build_builtin_presets()
        self._builtin_overrides: dict[str, StylePreset] = {}
        self._customs: list[StylePreset] = []
        self._load_error = False
        self.load()

    def _builtin_names(self) -> set[str]:
        return {b.name for b in self._factory_builtins}

    def load(self) -> None:
        self._builtin_overrides.clear()
        self._customs.clear()
        self._load_error = False
        if not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            # Preserve existing file on disk; never silently wipe user presets on transient/corrupt read
            self._load_error = True
            return
        if not isinstance(raw, list):
            self._load_error = True
            return

        builtin_names = self._builtin_names()
        for item in raw:
            try:
                if not isinstance(item, dict) or not item.get("name"):
                    continue
                name = str(item["name"]).strip()
                if not name:
                    continue
                frame = item.get("frame") if isinstance(item.get("frame"), dict) else {}
                brand = item.get("brand") if isinstance(item.get("brand"), dict) else {}
                exif = item.get("exif") if isinstance(item.get("exif"), dict) else {}
                signature = item.get("signature") if isinstance(item.get("signature"), dict) else {}
                if name in builtin_names:
                    self._builtin_overrides[name] = StylePreset(
                        name=name,
                        frame=frame,
                        brand=brand,
                        exif=exif,
                        signature=signature,
                        watermark_order=item.get("watermark_order"),
                        is_builtin=True,
                        is_modified=True,
                    )
                else:
                    self._customs.append(
                        StylePreset(
                            name=name,
                            frame=frame,
                            brand=brand,
                            exif=exif,
                            signature=signature,
                            watermark_order=item.get("watermark_order"),
                            is_builtin=False,
                            is_modified=False,
                        )
                    )
            except Exception:
                continue

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Keep a safety backup of existing presets.json before replacing so updates/edits never lose user presets
        if self._path.is_file():
            try:
                bak_path = self._path.with_suffix(".json.bak")
                if self._load_error:
                    # Preserve unreadable original file under a distinct rescue name before writing fresh state
                    bak_path = self._path.with_suffix(".json.corrupt.bak")
                shutil.copy2(self._path, bak_path)
            except OSError:
                pass
        all_saved = [*self._builtin_overrides.values(), *self._customs]
        payload = [
            {
                "name": p.name,
                "frame": p.frame,
                "brand": p.brand,
                "exif": p.exif,
                "signature": p.signature,
                "watermark_order": normalize_watermark_order(p.watermark_order),
            }
            for p in all_saved
        ]
        content = json.dumps(payload, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".presets_", suffix=".tmp", dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            os.replace(tmp_name, self._path)
            self._load_error = False
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def list_presets(self) -> list[StylePreset]:
        merged_builtins = [
            self._builtin_overrides.get(b.name, b) for b in self._factory_builtins
        ]
        return [*merged_builtins, *self._customs]

    def get_by_name(self, name: str) -> StylePreset | None:
        for p in self.list_presets():
            if p.name == name:
                return p
        return None

    def save_preset(self, name: str, config: AppConfig) -> StylePreset:
        """Save or update ANY preset (both built-in and custom presets can be modified and saved!)."""
        clean = name.strip()
        if not clean:
            raise ValueError("样式名称不能为空")
        if clean in self._builtin_names():
            preset = StylePreset.from_config(clean, config, is_builtin=True, is_modified=True)
            self._builtin_overrides[clean] = preset
            self._save()
            return preset

        preset = StylePreset.from_config(clean, config, is_builtin=False, is_modified=False)
        for i, existing in enumerate(self._customs):
            if existing.name == clean:
                self._customs[i] = preset
                self._save()
                return preset
        self._customs.append(preset)
        self._save()
        return preset

    # Backwards-compatible alias
    def save_custom(self, name: str, config: AppConfig) -> StylePreset:
        return self.save_preset(name, config)

    def reset_builtin(self, name: str) -> StylePreset | None:
        """Restore a modified built-in preset back to its factory defaults."""
        if name in self._builtin_overrides:
            self._builtin_overrides.pop(name, None)
            self._save()
        return self.get_by_name(name)

    def delete_custom(self, name: str) -> bool:
        for i, existing in enumerate(self._customs):
            if existing.name == name:
                self._customs.pop(i)
                self._save()
                return True
        return False
