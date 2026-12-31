"""Application configuration dataclasses with resilient JSON persistence."""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Literal

from framecraft.logging_setup import get_logger
from framecraft.paths import get_settings_path

logger = get_logger("framecraft.config")
CONFIG_SCHEMA_VERSION = 2

FRAME_COLOR_PRESETS: list[tuple[str, str]] = [
    ("无酸白", "#F4F2ED"),
    ("复古相纸", "#EFE9DC"),
    ("电影暗调", "#0E0D0C"),
]

ANCHOR_OPTIONS: list[str] = [
    "frame_top_left",
    "frame_top_center",
    "frame_top_right",
    "frame_bottom_left",
    "frame_bottom_center",
    "frame_bottom_right",
    "photo_top_left",
    "photo_top_center",
    "photo_top_right",
    "photo_bottom_left",
    "photo_bottom_center",
    "photo_bottom_right",
]

ANCHOR_LABELS: dict[str, str] = {
    "frame_top_left": "画框顶部左侧",
    "frame_top_center": "画框顶部居中",
    "frame_top_right": "画框顶部右侧",
    "frame_bottom_left": "画框底部左侧",
    "frame_bottom_center": "画框底部居中",
    "frame_bottom_right": "画框底部右侧",
    "photo_top_left": "照片顶部左侧",
    "photo_top_center": "照片顶部居中",
    "photo_top_right": "照片顶部右侧",
    "photo_bottom_left": "照片底部左侧",
    "photo_bottom_center": "照片底部居中",
    "photo_bottom_right": "照片底部右侧",
}

SEPARATOR_OPTIONS: list[tuple[str, str]] = [
    ("宽空格", "   "),
    ("间隔点 ·", "  ·  "),
    ("竖线 |", "  |  "),
    ("斜杠 /", "  /  "),
]

WATERMARK_ORDER_OPTIONS: list[tuple[str, list[str]]] = [
    ("签名在上 → 品牌 → 参数", ["signature", "brand", "exif"]),
    ("签名在上 → 参数 → 品牌", ["signature", "exif", "brand"]),
    ("品牌在上 → 签名 → 参数", ["brand", "signature", "exif"]),
    ("品牌在上 → 参数 → 签名", ["brand", "exif", "signature"]),
    ("参数在上 → 签名 → 品牌", ["exif", "signature", "brand"]),
    ("参数在上 → 品牌 → 签名", ["exif", "brand", "signature"]),
]

THEME_STYLE_OPTIONS: list[tuple[str, str]] = [
    ("无（自由组合）", "none"),
    ("国家地理 · 经典黄框", "natgeo"),
    ("胶片底片 · 35mm齿孔", "film35mm"),
    ("电影宽幕 · 双语字幕", "cinema"),
    ("美术馆签 · 藏品装裱", "museum"),
    ("复古机背 · 发光日期", "quartz"),
    ("取景暗框 · 光学标尺", "viewfinder"),
    ("潘通色卡 · 自动配色", "pantone"),
    ("中式卷轴 · 宣纸朱印", "chinese_scroll"),
    ("音乐唱片 · 播放卡片", "music_player"),
    ("复古邮票 · 锯齿邮戳", "postage_stamp"),
    ("旅行票根 · 登机卡片", "boarding_pass"),
    ("复古报纸 · 头版画报", "newspaper"),
    ("时尚杂志 · 封面画报", "magazine"),
    ("✨ AI 复刻自定义", "ai_custom"),
]

FILM_STOCK_PRESETS: list[str] = [
    "KODAK PORTRA 400",
    "FUJI PRO 400H",
    "CINESTILL 800T",
    "ILFORD HP5 PLUS",
]


def normalize_watermark_order(order: list[str] | tuple[str, ...] | None) -> list[str]:
    valid = [k for k in (order or []) if k in ("signature", "brand", "exif")]
    out: list[str] = []
    for k in valid + ["signature", "brand", "exif"]:
        if k not in out:
            out.append(k)
    return out


def _filter_kwargs(cls: type, data: dict[str, Any] | None) -> dict[str, Any]:
    """Filter unknown keys and coerce/guard basic scalar types against corrupted JSON."""
    if not isinstance(data, dict):
        return {}
    defaults = cls()
    out: dict[str, Any] = {}
    for f in fields(cls):
        if f.name not in data:
            continue
        val = data[f.name]
        default_val = getattr(defaults, f.name)
        if isinstance(default_val, bool):
            out[f.name] = bool(val)
        elif isinstance(default_val, int) and not isinstance(default_val, bool):
            try:
                out[f.name] = int(val)
            except (TypeError, ValueError):
                out[f.name] = default_val
        elif isinstance(default_val, float):
            try:
                out[f.name] = float(val)
            except (TypeError, ValueError):
                out[f.name] = default_val
        elif isinstance(default_val, str):
            out[f.name] = str(val) if val is not None else default_val
        elif isinstance(default_val, dict):
            out[f.name] = val if isinstance(val, dict) else copy.deepcopy(default_val)
        elif isinstance(default_val, list):
            out[f.name] = val if isinstance(val, list) else copy.deepcopy(default_val)
        else:
            out[f.name] = val
    return out


@dataclass
class FrameConfig:
    enabled: bool = True
    style: Literal["solid", "blur"] = "solid"
    mode: Literal["adaptive", "polaroid", "custom"] = "adaptive"
    color: str = "#F4F2ED"
    inner_style: Literal["none", "hairline", "shadow"] = "none"
    blur_radius: float = 32.0
    blur_dim_pct: float = -18.0
    custom_unit: Literal["percent", "px"] = "percent"
    custom_top: float = 7.5
    custom_bottom: float = 7.5
    custom_left: float = 5.0
    custom_right: float = 5.0
    lock_horizontal: bool = True
    lock_vertical: bool = True


@dataclass
class BrandWatermarkConfig:
    enabled: bool = True
    style: Literal["logo", "text"] = "logo"
    logo_choice: str = "auto"
    preserve_logo_color: bool = True
    anchor: str = "frame_top_center"
    scale_pct: float = 2.3
    color: str = "#1A1A1A"
    opacity: float = 0.92
    offset_x_pct: float = 0.0
    offset_y_pct: float = 0.0
    manual_brand: str = ""
    font_family: str = ""


@dataclass
class ExifWatermarkConfig:
    enabled: bool = False  # Default gallery preset is Top Icon + Bottom Signature
    anchor: str = "frame_bottom_center"
    scale_pct: float = 1.85
    letter_spacing_pct: float = 106.0
    color: str = "#1A1A1A"
    opacity: float = 0.92
    offset_x_pct: float = 0.0
    offset_y_pct: float = 0.0
    show_model: bool = True
    show_lens: bool = False
    show_focal: bool = True
    show_aperture: bool = True
    show_shutter: bool = True
    show_iso: bool = True
    show_date: bool = False
    separator: str = "   "
    font_family: str = ""
    manual_fallback_text: str = ""


@dataclass
class SignatureWatermarkConfig:
    enabled: bool = True
    mode: Literal["text", "image"] = "text"
    text: str = "林间晚来榕"
    font_family: str = ""
    image_path: str = ""
    tint_image: bool = False
    anchor: str = "frame_bottom_center"
    scale_pct: float = 3.2
    color: str = "#1A1A1A"
    opacity: float = 0.95
    offset_x_pct: float = 0.0
    offset_y_pct: float = 0.0


@dataclass
class ThemeWatermarkConfig:
    style: Literal[
        "none",
        "natgeo",
        "film35mm",
        "cinema",
        "museum",
        "quartz",
        "viewfinder",
        "pantone",
        "chinese_scroll",
        "music_player",
        "postage_stamp",
        "boarding_pass",
        "newspaper",
        "magazine",
        "ai_custom",
    ] = "none"
    title: str = ""
    subtitle: str = ""
    frame_number: str = ""
    accent_color: str = ""
    show_exif: bool = True
    show_signature: bool = True
    quartz_on_photo: bool = True
    opacity: float = 1.0
    ai_blueprint: dict[str, Any] | None = None
    item_offsets: dict[str, list[float]] = field(default_factory=dict)


@dataclass
class ExportConfig:
    output_dir: str = ""
    format_mode: Literal["original", "jpg", "png", "tiff"] = "original"
    jpg_quality: int = 100
    jpg_subsampling_zero: bool = True
    preserve_icc: bool = True
    preserve_exif: bool = True
    overwrite_existing: bool = False
    auto_remove_exported: bool = False


@dataclass
class AppConfig:
    frame: FrameConfig = field(default_factory=FrameConfig)
    brand: BrandWatermarkConfig = field(default_factory=BrandWatermarkConfig)
    exif: ExifWatermarkConfig = field(default_factory=ExifWatermarkConfig)
    signature: SignatureWatermarkConfig = field(default_factory=SignatureWatermarkConfig)
    theme: ThemeWatermarkConfig = field(default_factory=ThemeWatermarkConfig)
    export: ExportConfig = field(default_factory=ExportConfig)
    watermark_order: list[str] = field(default_factory=lambda: ["signature", "brand", "exif"])
    schema_version: int = CONFIG_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["schema_version"] = CONFIG_SCHEMA_VERSION
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AppConfig":
        if not isinstance(data, dict):
            return cls()
        return cls(
            frame=FrameConfig(**_filter_kwargs(FrameConfig, data.get("frame"))),
            brand=BrandWatermarkConfig(**_filter_kwargs(BrandWatermarkConfig, data.get("brand"))),
            exif=ExifWatermarkConfig(**_filter_kwargs(ExifWatermarkConfig, data.get("exif"))),
            signature=SignatureWatermarkConfig(
                **_filter_kwargs(SignatureWatermarkConfig, data.get("signature"))
            ),
            theme=ThemeWatermarkConfig(**copy.deepcopy(_filter_kwargs(ThemeWatermarkConfig, data.get("theme")))),
            export=ExportConfig(**_filter_kwargs(ExportConfig, data.get("export"))),
            watermark_order=normalize_watermark_order(data.get("watermark_order")),
            schema_version=CONFIG_SCHEMA_VERSION,
        )

    def save(self, path: Path | None = None) -> None:
        target = path or get_settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Keep a rolling backup before overwriting a healthy settings file
        if target.is_file():
            bak = target.with_suffix(target.suffix + ".bak")
            try:
                shutil.copy2(target, bak)
            except OSError:
                pass
        content = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        target = path or get_settings_path()
        if not target.is_file():
            return cls()
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("settings root must be a JSON object")
            return cls.from_dict(raw)
        except Exception as exc:
            logger.warning("Corrupted settings.json at %s: %s", target, exc)
            # Preserve the corrupted file safely before attempting backup recovery
            corrupt_bak = target.with_suffix(target.suffix + ".corrupt.bak")
            try:
                shutil.copy2(target, corrupt_bak)
            except OSError:
                pass
            bak = target.with_suffix(target.suffix + ".bak")
            if bak.is_file():
                try:
                    raw_bak = json.loads(bak.read_text(encoding="utf-8"))
                    if isinstance(raw_bak, dict):
                        logger.info("Recovered settings from backup %s", bak)
                        cfg = cls.from_dict(raw_bak)
                        setattr(cfg, "_load_warning", "配置文件已损坏，已自动从备份恢复。")
                        return cfg
                except Exception as exc2:
                    logger.warning("Failed to recover settings from backup %s: %s", bak, exc2)
            cfg = cls()
            setattr(cfg, "_load_warning", f"配置文件损坏，已备份至 {corrupt_bak.name} 并回退默认设置。")
            setattr(cfg, "_corrupt_recovery", True)
            return cfg

    def reset_defaults(self) -> None:
        fresh = AppConfig()
        self.frame = fresh.frame
        self.brand = fresh.brand
        self.exif = fresh.exif
        self.signature = fresh.signature
        self.theme = fresh.theme
        self.export = fresh.export
        self.watermark_order = list(fresh.watermark_order)


def extract_visual_dict(cfg: AppConfig) -> dict[str, Any]:
    """Snapshot only visual styling fields (frame, watermarks, theme, order) for per-photo overrides."""
    return {
        "frame": asdict(cfg.frame),
        "brand": asdict(cfg.brand),
        "exif": asdict(cfg.exif),
        "signature": asdict(cfg.signature),
        "theme": asdict(cfg.theme),
        "watermark_order": normalize_watermark_order(cfg.watermark_order),
    }


def resolve_photo_config(photo, global_cfg: AppConfig) -> AppConfig:
    """Return effective AppConfig for a photo: per-photo override if present, otherwise global_cfg."""
    ov = getattr(photo, "override_config", None)
    if not isinstance(ov, dict):
        return global_cfg
    return AppConfig(
        frame=FrameConfig(**_filter_kwargs(FrameConfig, ov.get("frame"))),
        brand=BrandWatermarkConfig(**_filter_kwargs(BrandWatermarkConfig, ov.get("brand"))),
        exif=ExifWatermarkConfig(**_filter_kwargs(ExifWatermarkConfig, ov.get("exif"))),
        signature=SignatureWatermarkConfig(**_filter_kwargs(SignatureWatermarkConfig, ov.get("signature"))),
        theme=ThemeWatermarkConfig(**copy.deepcopy(_filter_kwargs(ThemeWatermarkConfig, ov.get("theme")))),
        export=ExportConfig(**asdict(global_cfg.export)),
        watermark_order=normalize_watermark_order(ov.get("watermark_order")),
    )
