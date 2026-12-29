"""Adaptive aspect-ratio matching and exact frame margin expansion math."""

from __future__ import annotations

import math
from dataclasses import dataclass

from framecraft.models.config import FrameConfig


@dataclass(frozen=True)
class RatioSpec:
    name: str
    ratio: float
    total_w_pct: float  # Total width expansion fraction (split equally left/right)
    total_h_pct: float  # Total height expansion fraction (split equally top/bottom)


STANDARD_RATIOS: tuple[RatioSpec, ...] = (
    RatioSpec("3:2", 3.0 / 2.0, 0.10, 0.15),   # left/right 5.0%, top/bottom 7.5%
    RatioSpec("2:3", 2.0 / 3.0, 0.12, 0.08),   # left/right 6.0%, top/bottom 4.0%
    RatioSpec("16:9", 16.0 / 9.0, 0.09, 0.16), # left/right 4.5%, top/bottom 8.0%
    RatioSpec("1:1", 1.0, 0.08, 0.08),         # left/right 4.0%, top/bottom 4.0%
    RatioSpec("21:9", 21.0 / 9.0, 0.06, 0.14), # left/right 3.0%, top/bottom 7.0%
)


@dataclass(frozen=True)
class FrameLayout:
    left: int
    right: int
    top: int
    bottom: int
    canvas_w: int
    canvas_h: int
    matched_ratio_name: str
    total_w_pct: float
    total_h_pct: float

    @property
    def photo_w(self) -> int:
        return self.canvas_w - self.left - self.right

    @property
    def photo_h(self) -> int:
        return self.canvas_h - self.top - self.bottom


def match_standard_ratio(width: int, height: int) -> RatioSpec:
    """Match arbitrary dimensions to the closest standard ratio using log distance.

    Log distance is symmetric between landscape (r > 1) and portrait (r < 1).
    """
    if width <= 0 or height <= 0:
        return STANDARD_RATIOS[0]
    r = float(width) / float(height)
    return min(STANDARD_RATIOS, key=lambda spec: abs(math.log(r / spec.ratio)))


def compute_frame_margins(
    width: int,
    height: int,
    cfg: FrameConfig,
    *,
    preview_scale: float = 1.0,
    theme_style: str = "none",
) -> FrameLayout:
    """Compute exact integer expansion margins in pixels for given photo dimensions.

    When computing margins for a downscaled preview image in custom pixel (``px``) mode,
    pass ``preview_scale = preview_w / original_w`` so the preview border thickness
    matches the full-resolution export proportionally.
    """
    spec = match_standard_ratio(width, height)
    if not cfg.enabled or width <= 0 or height <= 0:
        return FrameLayout(
            left=0,
            right=0,
            top=0,
            bottom=0,
            canvas_w=max(0, width),
            canvas_h=max(0, height),
            matched_ratio_name=spec.name,
            total_w_pct=0.0,
            total_h_pct=0.0,
        )

    if cfg.mode == "adaptive":
        short_side = min(width, height)
        if theme_style == "natgeo":
            side = max(1, round(short_side * 0.068))
            bottom = max(1, round(short_side * 0.138))
            return FrameLayout(
                left=side,
                right=side,
                top=side,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + side + bottom,
                matched_ratio_name="国家地理黄框",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((side + bottom) / height) * 100.0,
            )
        if theme_style == "film35mm":
            side = max(1, round(short_side * 0.036))
            band = max(1, round(short_side * 0.148))
            return FrameLayout(
                left=side,
                right=side,
                top=band,
                bottom=band,
                canvas_w=width + side * 2,
                canvas_h=height + band * 2,
                matched_ratio_name="35mm胶片齿孔",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((band * 2) / height) * 100.0,
            )
        if theme_style == "cinema":
            band = max(1, round(short_side * 0.145))
            return FrameLayout(
                left=0,
                right=0,
                top=band,
                bottom=band,
                canvas_w=width,
                canvas_h=height + band * 2,
                matched_ratio_name="电影宽银幕",
                total_w_pct=0.0,
                total_h_pct=((band * 2) / height) * 100.0,
            )
        if theme_style == "museum":
            side = max(1, round(short_side * 0.092))
            top = max(1, round(short_side * 0.082))
            bottom = max(1, round(short_side * 0.195))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="美术馆装裱",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "viewfinder":
            side = max(1, round(short_side * 0.064))
            top = max(1, round(short_side * 0.078))
            bottom = max(1, round(short_side * 0.128))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="取景器暗框",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "pantone":
            side = max(1, round(short_side * 0.078))
            top = max(1, round(short_side * 0.068))
            bottom = max(1, round(short_side * 0.228))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="潘通色卡",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "chinese_scroll":
            left = max(1, round(short_side * 0.076))
            top = max(1, round(short_side * 0.076))
            bottom = top
            right = max(1, round(short_side * 0.235))
            return FrameLayout(
                left=left,
                right=right,
                top=top,
                bottom=bottom,
                canvas_w=width + left + right,
                canvas_h=height + top + bottom,
                matched_ratio_name="中式卷轴",
                total_w_pct=((left + right) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "music_player":
            side = max(1, round(short_side * 0.125))
            top = max(1, round(short_side * 0.095))
            bottom = max(1, round(short_side * 0.335))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="音乐唱片",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "postage_stamp":
            outer = max(1, round(short_side * 0.082))
            side = outer + max(1, round(short_side * 0.068))
            top = outer + max(1, round(short_side * 0.062))
            bottom = outer + max(1, round(short_side * 0.140))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="复古邮票",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "boarding_pass":
            outer = max(1, round(short_side * 0.064))
            pad_in = max(1, round(short_side * 0.044))
            side = outer + pad_in
            top = outer + pad_in
            bottom = outer + pad_in + max(1, round(short_side * 0.275))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="旅行登机牌",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "newspaper":
            side = max(1, round(short_side * 0.075))
            top = max(1, round(short_side * 0.205))
            bottom = max(1, round(short_side * 0.215))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="复古报纸",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )
        if theme_style == "magazine":
            side = max(1, round(short_side * 0.088))
            top = max(1, round(short_side * 0.188))
            bottom = max(1, round(short_side * 0.165))
            return FrameLayout(
                left=side,
                right=side,
                top=top,
                bottom=bottom,
                canvas_w=width + side * 2,
                canvas_h=height + top + bottom,
                matched_ratio_name="时尚杂志",
                total_w_pct=((side * 2) / width) * 100.0,
                total_h_pct=((top + bottom) / height) * 100.0,
            )

        left = round(width * (spec.total_w_pct / 2.0))
        right = left
        top = round(height * (spec.total_h_pct / 2.0))
        bottom = top
        return FrameLayout(
            left=left,
            right=right,
            top=top,
            bottom=bottom,
            canvas_w=width + left + right,
            canvas_h=height + top + bottom,
            matched_ratio_name=spec.name,
            total_w_pct=spec.total_w_pct * 100.0,
            total_h_pct=spec.total_h_pct * 100.0,
        )

    if cfg.mode == "polaroid":
        short_side = min(width, height)
        side = max(1, round(short_side * 0.055))
        bottom = max(1, round(short_side * 0.185))
        return FrameLayout(
            left=side,
            right=side,
            top=side,
            bottom=bottom,
            canvas_w=width + side * 2,
            canvas_h=height + side + bottom,
            matched_ratio_name="拍立得宽底",
            total_w_pct=((side * 2) / width) * 100.0,
            total_h_pct=((side + bottom) / height) * 100.0,
        )

    # Custom mode
    if cfg.custom_unit == "px":
        ps = max(1e-4, float(preview_scale))
        left = max(0, round(cfg.custom_left * ps))
        right = max(0, round(cfg.custom_right * ps))
        top = max(0, round(cfg.custom_top * ps))
        bottom = max(0, round(cfg.custom_bottom * ps))
    else:
        left = max(0, round(width * (cfg.custom_left / 100.0)))
        right = max(0, round(width * (cfg.custom_right / 100.0)))
        top = max(0, round(height * (cfg.custom_top / 100.0)))
        bottom = max(0, round(height * (cfg.custom_bottom / 100.0)))

    total_w_pct = ((left + right) / width) * 100.0
    total_h_pct = ((top + bottom) / height) * 100.0
    return FrameLayout(
        left=left,
        right=right,
        top=top,
        bottom=bottom,
        canvas_w=width + left + right,
        canvas_h=height + top + bottom,
        matched_ratio_name=spec.name,
        total_w_pct=total_w_pct,
        total_h_pct=total_h_pct,
    )
