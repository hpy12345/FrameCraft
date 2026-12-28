"""Unit tests for adaptive aspect-ratio matching and exact frame expansion math."""

from framecraft.core.frame_math import compute_frame_margins, match_standard_ratio
from framecraft.models.config import FrameConfig


def test_standard_ratio_3_2():
    cfg = FrameConfig(enabled=True, mode="adaptive")
    layout = compute_frame_margins(6000, 4000, cfg)
    assert layout.matched_ratio_name == "3:2"
    assert layout.left == 300 and layout.right == 300   # +10% total width (5% each)
    assert layout.top == 300 and layout.bottom == 300   # +15% total height (7.5% each)
    assert (layout.canvas_w, layout.canvas_h) == (6600, 4600)


def test_standard_ratio_2_3():
    cfg = FrameConfig(enabled=True, mode="adaptive")
    layout = compute_frame_margins(4000, 6000, cfg)
    assert layout.matched_ratio_name == "2:3"
    assert layout.left == 240 and layout.right == 240   # +12% total width (6% each)
    assert layout.top == 240 and layout.bottom == 240   # +8% total height (4% each)
    assert (layout.canvas_w, layout.canvas_h) == (4480, 6480)


def test_standard_ratio_16_9():
    cfg = FrameConfig(enabled=True, mode="adaptive")
    layout = compute_frame_margins(3840, 2160, cfg)
    assert layout.matched_ratio_name == "16:9"
    assert layout.left == round(3840 * 0.045)           # +9% total (4.5% each)
    assert layout.right == layout.left
    assert layout.top == round(2160 * 0.08)             # +16% total (8% each)
    assert layout.bottom == layout.top
    assert layout.canvas_w == 3840 + 2 * layout.left
    assert layout.canvas_h == 2160 + 2 * layout.top


def test_standard_ratio_1_1():
    cfg = FrameConfig(enabled=True, mode="adaptive")
    layout = compute_frame_margins(3000, 3000, cfg)
    assert layout.matched_ratio_name == "1:1"
    assert layout.left == 120 and layout.right == 120   # +8% total (4% each)
    assert layout.top == 120 and layout.bottom == 120   # +8% total (4% each)
    assert (layout.canvas_w, layout.canvas_h) == (3240, 3240)


def test_standard_ratio_21_9():
    cfg = FrameConfig(enabled=True, mode="adaptive")
    layout = compute_frame_margins(3440, 1440, cfg)
    assert layout.matched_ratio_name == "21:9"
    assert layout.left == round(3440 * 0.03)            # +6% total (3% each)
    assert layout.top == round(1440 * 0.07)             # +14% total (7% each)
    assert layout.canvas_w == 3440 + 2 * layout.left
    assert layout.canvas_h == 1440 + 2 * layout.top


def test_non_standard_ratio_fallback():
    assert match_standard_ratio(4000, 3000).name == "3:2"    # 4:3 -> 3:2
    assert match_standard_ratio(3000, 3750).name == "2:3"    # 4:5 -> 2:3
    assert match_standard_ratio(1080, 1920).name == "2:3"    # 9:16 -> 2:3
    assert match_standard_ratio(2350, 1000).name == "21:9"   # 2.35:1 -> 21:9
    assert match_standard_ratio(1050, 1000).name == "1:1"    # near square -> 1:1


def test_custom_margins_percent_and_px():
    cfg_pct = FrameConfig(
        enabled=True, mode="custom", custom_unit="percent",
        custom_left=5.0, custom_right=10.0, custom_top=2.0, custom_bottom=8.0,
    )
    lp = compute_frame_margins(2000, 1000, cfg_pct)
    assert (lp.left, lp.right, lp.top, lp.bottom) == (100, 200, 20, 80)
    assert (lp.canvas_w, lp.canvas_h) == (2300, 1100)

    cfg_px = FrameConfig(
        enabled=True, mode="custom", custom_unit="px",
        custom_left=150, custom_right=150, custom_top=120, custom_bottom=280,
    )
    lx = compute_frame_margins(2000, 1000, cfg_px)
    assert (lx.left, lx.right, lx.top, lx.bottom) == (150, 150, 120, 280)
    assert (lx.canvas_w, lx.canvas_h) == (2300, 1400)

    # Preview-scaled pixel margins must keep proportional thickness
    lx_prev = compute_frame_margins(400, 200, cfg_px, preview_scale=0.2)
    assert (lx_prev.left, lx_prev.right, lx_prev.top, lx_prev.bottom) == (30, 30, 24, 56)
    assert (lx_prev.canvas_w, lx_prev.canvas_h) == (460, 280)


def test_frame_disabled():
    cfg = FrameConfig(enabled=False)
    layout = compute_frame_margins(4000, 3000, cfg)
    assert (layout.left, layout.right, layout.top, layout.bottom) == (0, 0, 0, 0)
    assert (layout.canvas_w, layout.canvas_h) == (4000, 3000)
