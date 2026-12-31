"""Style presets (frame + brand + exif + signature) supporting modification of BOTH built-in and custom presets."""

from __future__ import annotations

import copy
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
    ThemeWatermarkConfig,
    _filter_kwargs,
    normalize_watermark_order,
)
from framecraft.paths import get_presets_path

DEFAULT_GALLERY_PRESET_NAME = "默认画廊 · 顶标底签"

# Legacy built-in names mapped to unified v2.4 names so user customizations are 100% preserved untouched
_BUILTIN_NAME_ALIASES: dict[str, str] = {
    "默认画廊 · 顶图标底签名": DEFAULT_GALLERY_PRESET_NAME,
    "毛玻璃暗房 · 沉浸光影": "毛玻璃框 · 沉浸光影",
    "拍立得宽底 · 叙事胶片": "拍立得框 · 宽底叙事",
}


@dataclass
class StylePreset:
    name: str
    frame: dict[str, Any]
    brand: dict[str, Any]
    exif: dict[str, Any]
    signature: dict[str, Any]
    theme: dict[str, Any] | None = None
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
        config.theme = ThemeWatermarkConfig(**copy.deepcopy(_filter_kwargs(ThemeWatermarkConfig, self.theme)))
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
            theme=asdict(config.theme),
            watermark_order=normalize_watermark_order(config.watermark_order),
            is_builtin=is_builtin,
            is_modified=is_modified,
        )


def build_builtin_presets() -> list[StylePreset]:
    # 1. 默认画廊（保留原有默认画廊设置，绝不改动出厂与用户自定义参数）
    p_default = AppConfig()
    p_default.brand.enabled = True
    p_default.brand.anchor = "frame_top_center"
    p_default.exif.enabled = False
    p_default.signature.enabled = True
    p_default.signature.anchor = "frame_bottom_center"
    p_default.theme.style = "none"

    # 2. 国家地理 · 经典黄框
    p_natgeo = AppConfig()
    p_natgeo.frame.enabled = True
    p_natgeo.frame.style = "solid"
    p_natgeo.frame.mode = "adaptive"
    p_natgeo.frame.color = "#FFCC00"
    p_natgeo.frame.inner_style = "hairline"
    p_natgeo.brand.enabled = False
    p_natgeo.exif.enabled = False
    p_natgeo.signature.enabled = False
    p_natgeo.theme = ThemeWatermarkConfig(
        style="natgeo",
        title="NATIONAL GEOGRAPHIC",
        subtitle="CHINA · 2026",
        accent_color="#111111",
        show_exif=True,
    )

    # 3. 胶片底片 · 35mm齿孔
    p_film = AppConfig()
    p_film.frame.enabled = True
    p_film.frame.style = "solid"
    p_film.frame.mode = "adaptive"
    p_film.frame.color = "#0E0C0B"
    p_film.frame.inner_style = "none"
    p_film.brand.enabled = False
    p_film.exif.enabled = False
    p_film.signature.enabled = False
    p_film.theme = ThemeWatermarkConfig(
        style="film35mm",
        title="KODAK PORTRA 400",
        subtitle="5052  EM 400",
        frame_number="24A",
        accent_color="#E79C3A",
        show_exif=True,
    )

    # 4. 电影宽幕 · 双语字幕
    p_cinema = AppConfig()
    p_cinema.frame.enabled = True
    p_cinema.frame.style = "solid"
    p_cinema.frame.mode = "adaptive"
    p_cinema.frame.color = "#050507"
    p_cinema.frame.inner_style = "none"
    p_cinema.brand.enabled = False
    p_cinema.exif.enabled = False
    p_cinema.signature.enabled = False
    p_cinema.theme = ThemeWatermarkConfig(
        style="cinema",
        title="山海与微风之间，时间慢了下来。",
        subtitle="BETWEEN MOUNTAINS AND BREEZE, TIME STANDS STILL.",
        frame_number="00:14:28:12",
        accent_color="#F3E8C8",
        show_exif=True,
    )

    # 5. 美术馆签 · 藏品装裱
    p_museum = AppConfig()
    p_museum.frame.enabled = True
    p_museum.frame.style = "solid"
    p_museum.frame.mode = "adaptive"
    p_museum.frame.color = "#F4F1EA"
    p_museum.frame.inner_style = "shadow"
    p_museum.brand.enabled = False
    p_museum.exif.enabled = False
    p_museum.signature.enabled = False
    p_museum.theme = ThemeWatermarkConfig(
        style="museum",
        title="光影纪事 · 静谧时刻",
        subtitle="",
        frame_number="NO. 024",
        accent_color="#9A855B",
        show_exif=True,
        show_signature=True,
    )

    # 6. 复古机背 · 发光日期
    p_quartz = AppConfig()
    p_quartz.frame.enabled = True
    p_quartz.frame.style = "solid"
    p_quartz.frame.mode = "custom"
    p_quartz.frame.color = "#F2EDE2"
    p_quartz.frame.inner_style = "none"
    p_quartz.frame.custom_unit = "percent"
    p_quartz.frame.custom_left = 2.8
    p_quartz.frame.custom_right = 2.8
    p_quartz.frame.custom_top = 4.0
    p_quartz.frame.custom_bottom = 4.0
    p_quartz.brand.enabled = False
    p_quartz.exif.enabled = False
    p_quartz.signature.enabled = False
    p_quartz.theme = ThemeWatermarkConfig(
        style="quartz",
        title="",
        subtitle="",
        accent_color="#FF4A1C",
        quartz_on_photo=True,
    )

    # 7. 取景暗框 · 光学标尺
    p_hud = AppConfig()
    p_hud.frame.enabled = True
    p_hud.frame.style = "solid"
    p_hud.frame.mode = "adaptive"
    p_hud.frame.color = "#0B0C0F"
    p_hud.frame.inner_style = "none"
    p_hud.brand.enabled = False
    p_hud.exif.enabled = False
    p_hud.signature.enabled = False
    p_hud.theme = ThemeWatermarkConfig(
        style="viewfinder",
        title="[ RAW 14-BIT ]  ·  AF-S",
        subtitle="",
        accent_color="#D4A359",
        show_exif=True,
    )

    # 8. 毛玻璃框 · 沉浸光影（与上述均不重合，保留并优化质感）
    p_blur = AppConfig()
    p_blur.frame.enabled = True
    p_blur.frame.style = "blur"
    p_blur.frame.mode = "adaptive"
    p_blur.frame.inner_style = "shadow"
    p_blur.frame.blur_radius = 38.0
    p_blur.frame.blur_dim_pct = -24.0
    p_blur.brand.enabled = True
    p_blur.brand.anchor = "frame_top_center"
    p_blur.brand.color = "#F4F2ED"
    p_blur.exif.enabled = True
    p_blur.exif.anchor = "frame_bottom_center"
    p_blur.exif.color = "#ECE8E0"
    p_blur.exif.letter_spacing_pct = 108.0
    p_blur.signature.enabled = True
    p_blur.signature.anchor = "frame_bottom_right"
    p_blur.signature.color = "#F4F2ED"
    p_blur.theme.style = "none"

    # 9. 拍立得框 · 宽底叙事（与上述均不重合，保留并优化经典宽底排布）
    p_polaroid = AppConfig()
    p_polaroid.frame.enabled = True
    p_polaroid.frame.style = "solid"
    p_polaroid.frame.color = "#EFE9DC"
    p_polaroid.frame.mode = "polaroid"
    p_polaroid.frame.inner_style = "hairline"
    p_polaroid.brand.enabled = True
    p_polaroid.brand.anchor = "frame_bottom_left"
    p_polaroid.brand.color = "#1A1A1A"
    p_polaroid.exif.enabled = True
    p_polaroid.exif.anchor = "frame_bottom_center"
    p_polaroid.exif.color = "#3A3630"
    p_polaroid.exif.letter_spacing_pct = 108.0
    p_polaroid.signature.enabled = True
    p_polaroid.signature.anchor = "frame_bottom_right"
    p_polaroid.signature.color = "#1A1A1A"
    p_polaroid.signature.scale_pct = 3.5
    p_polaroid.theme.style = "none"

    # 10. 潘通色卡 · 自动配色
    p_pantone = AppConfig()
    p_pantone.frame.enabled = True
    p_pantone.frame.style = "solid"
    p_pantone.frame.mode = "adaptive"
    p_pantone.frame.color = "#F7F6F2"
    p_pantone.frame.inner_style = "shadow"
    p_pantone.brand.enabled = False
    p_pantone.exif.enabled = False
    p_pantone.signature.enabled = False
    p_pantone.theme = ThemeWatermarkConfig(
        style="pantone",
        title="COLOR PALETTE",
        subtitle="",
        accent_color="#1B1B1B",
        show_exif=True,
    )

    # 11. 中式卷轴 · 宣纸朱印
    p_scroll = AppConfig()
    p_scroll.frame.enabled = True
    p_scroll.frame.style = "solid"
    p_scroll.frame.mode = "adaptive"
    p_scroll.frame.color = "#F1EBDE"
    p_scroll.frame.inner_style = "none"
    p_scroll.brand.enabled = False
    p_scroll.exif.enabled = False
    p_scroll.signature.enabled = False
    p_scroll.theme = ThemeWatermarkConfig(
        style="chinese_scroll",
        title="雪岭映碧湖",
        subtitle="丙午冬月  晚来榕摄",
        frame_number="晚来榕印",
        accent_color="#B62B23",
        show_exif=False,
    )

    # 12. 音乐唱片 · 播放卡片
    p_music = AppConfig()
    p_music.frame.enabled = True
    p_music.frame.style = "blur"
    p_music.frame.mode = "adaptive"
    p_music.frame.inner_style = "shadow"
    p_music.frame.blur_radius = 44.0
    p_music.frame.blur_dim_pct = -38.0
    p_music.brand.enabled = False
    p_music.exif.enabled = False
    p_music.signature.enabled = False
    p_music.theme = ThemeWatermarkConfig(
        style="music_player",
        title="山海与微风的黄昏",
        subtitle="LIN JIAN WAN LAI RONG",
        frame_number="01:24 / 03:48",
        accent_color="#E85A6A",
        show_exif=True,
    )

    # 13. 复古邮票 · 锯齿邮戳
    p_stamp = AppConfig()
    p_stamp.frame.enabled = True
    p_stamp.frame.style = "solid"
    p_stamp.frame.mode = "adaptive"
    p_stamp.frame.color = "#DDD4C3"
    p_stamp.frame.inner_style = "none"
    p_stamp.brand.enabled = False
    p_stamp.exif.enabled = False
    p_stamp.signature.enabled = False
    p_stamp.theme = ThemeWatermarkConfig(
        style="postage_stamp",
        title="CHINA POST   ·   YUNNAN",
        subtitle="山河纪事",
        frame_number="80 FEN",
        accent_color="#8C3A2B",
        show_exif=True,
    )

    # 14. 旅行票根 · 登机卡片
    p_ticket = AppConfig()
    p_ticket.frame.enabled = True
    p_ticket.frame.style = "solid"
    p_ticket.frame.mode = "adaptive"
    p_ticket.frame.color = "#1A1C22"
    p_ticket.frame.inner_style = "none"
    p_ticket.brand.enabled = False
    p_ticket.exif.enabled = False
    p_ticket.signature.enabled = False
    p_ticket.theme = ThemeWatermarkConfig(
        style="boarding_pass",
        title="PEK  ✈  LJG",
        subtitle="BOARDING PASS  ·  PHOTOGRAPHY LOG",
        frame_number="FC · 2026 · 1229 · 024A",
        accent_color="#1B1D22",
        show_exif=True,
    )

    # 15. 复古报纸 · 头版画报
    p_news = AppConfig()
    p_news.frame.enabled = True
    p_news.frame.style = "solid"
    p_news.frame.mode = "adaptive"
    p_news.frame.color = "#EDE6D6"
    p_news.frame.inner_style = "hairline"
    p_news.brand.enabled = False
    p_news.exif.enabled = False
    p_news.signature.enabled = False
    p_news.theme = ThemeWatermarkConfig(
        style="newspaper",
        title="THE DAILY CHRONICLE",
        subtitle="GOLDEN HOUR OVER THE ALPINE PEAK",
        frame_number="VOL. XXVI  ·  NO. 363",
        accent_color="#1D1B18",
        show_exif=True,
    )

    # 16. 时尚杂志 · 封面画报
    p_mag = AppConfig()
    p_mag.frame.enabled = True
    p_mag.frame.style = "solid"
    p_mag.frame.mode = "adaptive"
    p_mag.frame.color = "#FAF9F6"
    p_mag.frame.inner_style = "none"
    p_mag.brand.enabled = False
    p_mag.exif.enabled = False
    p_mag.signature.enabled = False
    p_mag.theme = ThemeWatermarkConfig(
        style="magazine",
        title="KINFOLK",
        subtitle="The Quiet Light of Alpine Winters",
        frame_number="ISSUE 09   /   WINTER 2026",
        accent_color="#141414",
        show_exif=True,
    )

    return [
        StylePreset.from_config(DEFAULT_GALLERY_PRESET_NAME, p_default, is_builtin=True),
        StylePreset.from_config("国家地理 · 经典黄框", p_natgeo, is_builtin=True),
        StylePreset.from_config("胶片底片 · 35mm齿孔", p_film, is_builtin=True),
        StylePreset.from_config("电影宽幕 · 双语字幕", p_cinema, is_builtin=True),
        StylePreset.from_config("美术馆签 · 藏品装裱", p_museum, is_builtin=True),
        StylePreset.from_config("复古机背 · 发光日期", p_quartz, is_builtin=True),
        StylePreset.from_config("取景暗框 · 光学标尺", p_hud, is_builtin=True),
        StylePreset.from_config("潘通色卡 · 自动配色", p_pantone, is_builtin=True),
        StylePreset.from_config("中式卷轴 · 宣纸朱印", p_scroll, is_builtin=True),
        StylePreset.from_config("音乐唱片 · 播放卡片", p_music, is_builtin=True),
        StylePreset.from_config("复古邮票 · 锯齿邮戳", p_stamp, is_builtin=True),
        StylePreset.from_config("旅行票根 · 登机卡片", p_ticket, is_builtin=True),
        StylePreset.from_config("复古报纸 · 头版画报", p_news, is_builtin=True),
        StylePreset.from_config("时尚杂志 · 封面画报", p_mag, is_builtin=True),
        StylePreset.from_config("毛玻璃框 · 沉浸光影", p_blur, is_builtin=True),
        StylePreset.from_config("拍立得框 · 宽底叙事", p_polaroid, is_builtin=True),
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
                raw_name = str(item["name"]).strip()
                if not raw_name:
                    continue
                name = _BUILTIN_NAME_ALIASES.get(raw_name, raw_name)
                frame = item.get("frame") if isinstance(item.get("frame"), dict) else {}
                brand = item.get("brand") if isinstance(item.get("brand"), dict) else {}
                exif = item.get("exif") if isinstance(item.get("exif"), dict) else {}
                signature = item.get("signature") if isinstance(item.get("signature"), dict) else {}
                theme = item.get("theme") if isinstance(item.get("theme"), dict) else None
                if name in builtin_names:
                    # Prefer exact new name over legacy alias if both ever coexist
                    if name in self._builtin_overrides and raw_name != name:
                        continue
                    self._builtin_overrides[name] = StylePreset(
                        name=name,
                        frame=frame,
                        brand=brand,
                        exif=exif,
                        signature=signature,
                        theme=theme,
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
                            theme=theme,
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
                "theme": p.theme if isinstance(p.theme, dict) else asdict(ThemeWatermarkConfig()),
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
        canonical = _BUILTIN_NAME_ALIASES.get(name, name)
        for p in self.list_presets():
            if p.name == canonical:
                return p
        return None

    def save_preset(self, name: str, config: AppConfig) -> StylePreset:
        """Save or update ANY preset (both built-in and custom presets can be modified and saved!)."""
        clean = _BUILTIN_NAME_ALIASES.get(name.strip(), name.strip())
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
        canonical = _BUILTIN_NAME_ALIASES.get(name, name)
        if canonical in self._builtin_overrides:
            self._builtin_overrides.pop(canonical, None)
            self._save()
        return self.get_by_name(canonical)

    def delete_custom(self, name: str) -> bool:
        for i, existing in enumerate(self._customs):
            if existing.name == name:
                self._customs.pop(i)
                self._save()
                return True
        return False

    def export_single_preset(self, name: str, target_path: Path) -> Path:
        """Export one preset to a shareable JSON file (strictly excludes API keys & export dirs)."""
        from framecraft.models.ai_blueprint import sanitize_blueprint

        preset = self.get_by_name(name)
        if preset is None:
            raise ValueError(f"未找到预设：{name}")

        theme_dict = copy.deepcopy(preset.theme) if isinstance(preset.theme, dict) else asdict(ThemeWatermarkConfig())
        if theme_dict.get("style") == "ai_custom" and isinstance(theme_dict.get("ai_blueprint"), dict):
            theme_dict["ai_blueprint"] = sanitize_blueprint(theme_dict["ai_blueprint"])

        payload = {
            "format": "framecraft-preset",
            "schema_version": 2,
            "preset": {
                "name": preset.name,
                "frame": copy.deepcopy(preset.frame),
                "brand": copy.deepcopy(preset.brand),
                "exif": copy.deepcopy(preset.exif),
                "signature": copy.deepcopy(preset.signature),
                "theme": theme_dict,
                "watermark_order": normalize_watermark_order(preset.watermark_order),
            },
        }
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target_path

    def import_single_preset(self, source_path: Path) -> StylePreset:
        """Import a shared preset JSON safely (sanitizes AI SVGs & deduplicates colliding names)."""
        from framecraft.models.ai_blueprint import sanitize_blueprint

        raw = json.loads(source_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("预设文件格式无效：根节点必须是 JSON 对象")

        item = raw.get("preset") if isinstance(raw.get("preset"), dict) else raw
        if not isinstance(item, dict) or not any(k in item for k in ("frame", "theme", "brand", "signature")):
            raise ValueError("该 JSON 不是有效的影框印记预设文件")

        base_name = str(item.get("name") or source_path.stem or "导入预设").strip()[:40]
        existing_names = {p.name for p in self.list_presets()}
        final_name = base_name
        if final_name in existing_names:
            cand = f"{base_name} (导入)"
            n = 2
            while cand in existing_names:
                cand = f"{base_name} (导入 {n})"
                n += 1
            final_name = cand

        theme_raw = _filter_kwargs(ThemeWatermarkConfig, item.get("theme"))
        if theme_raw.get("style") == "ai_custom" and isinstance(theme_raw.get("ai_blueprint"), dict):
            theme_raw["ai_blueprint"] = sanitize_blueprint(theme_raw["ai_blueprint"])

        preset = StylePreset(
            name=final_name,
            frame=asdict(FrameConfig(**_filter_kwargs(FrameConfig, item.get("frame")))),
            brand=asdict(BrandWatermarkConfig(**_filter_kwargs(BrandWatermarkConfig, item.get("brand")))),
            exif=asdict(ExifWatermarkConfig(**_filter_kwargs(ExifWatermarkConfig, item.get("exif")))),
            signature=asdict(SignatureWatermarkConfig(**_filter_kwargs(SignatureWatermarkConfig, item.get("signature")))),
            theme=asdict(ThemeWatermarkConfig(**theme_raw)),
            watermark_order=normalize_watermark_order(item.get("watermark_order")),
            is_builtin=False,
            is_modified=False,
        )
        self._customs.append(preset)
        self._save()
        return preset
