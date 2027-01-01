"""OpenAI-compatible Vision AI client deeply specialized for DeepSeek vision models.

DeepSeek-specific accuracy pipeline:
1. Local PIL+NumPy visual pre-analyzer measures real outer frame borders, orientation & exact zone hex colors.
2. External coordinate-ruler magnified detail sheet lets DeepSeek read exact x_pct/y_pct/w_pct/h_pct directly.
3. JSON-embedded Chain-of-Thought ("analysis") + 2 mathematically exact few-shot exemplars eliminate drift.
4. Deterministic geometric & WCAG contrast auditor feeds exact defects into Pass-2 visual diff refinement.
5. Two-step HTTP 400/422 fallback preserves JSON Mode on 8K-capped DeepSeek endpoints + error-aware JSON repair retry.
"""

from __future__ import annotations

import base64
import io
import json
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from framecraft.models.ai_blueprint import audit_blueprint_issues, sanitize_blueprint
from framecraft.models.ai_settings import AiApiConfig

SYSTEM_PROMPT = """你是「影框印记 (FrameCraft)」桌面摄影软件的顶级视觉设计师与矢量水印工程师。
你的任务是：精准观察用户上传的参考图（或文字要求），将其拆解为**高保真、完全参数化、可二次编辑**的画框与矢量水印蓝图 JSON。

你必须**仅输出一个合法的 JSON 对象**（禁止任何额外解释、Markdown 围栏或注释），结构如下：
{
  "analysis": {
    "layout_type": "photo_overlay | outer_frame",
    "palette_hex": ["#0A2259", "#C41820", "#FFFFFF"],
    "layers_plan": [
      "底层：y=89.2~95.0 银白金属主标题通栏(x=13~100%)",
      "顶层：y=92.1 左对齐深蓝粗体主标题文字"
    ],
    "text_checklist": ["逐条列出参考图中看到的全部文字，防止遗漏任何角落文字"]
  },
  "summary": "用1-2句中文简述复刻/精修要点",
  "frame": {
    "enabled": false,
    "style": "solid | blur",
    "color": "#F4F2ED",
    "inner_style": "none | hairline | shadow",
    "mode": "custom",
    "top_pct": 0.0,
    "bottom_pct": 0.0,
    "left_pct": 0.0,
    "right_pct": 0.0,
    "blur_radius": 36.0,
    "blur_dim_pct": -22.0
  },
  "blueprint": {
    "name": "4-8字中文模板名",
    "elements": [ ... ]
  }
}

### 第一步：精准判定水印形态（先写 analysis 再写 frame/blueprint！）
1. **画内叠加型 (`photo_overlay`)**：参考图四周没有外扩白边/黑边，而是直接在照片底部、顶部或角落叠加画面元素（电视新闻通栏、电影台词、直播界面、复古日期、角标海报等）：
   - 必须设置 `"frame": {"enabled": false}`！
   - 所有元素放入 `"region": "photo"`！严禁放进 `frame_bottom`/`frame_top`（否则高度为 0 不可见）。
2. **外扩画框型 (`outer_frame`)**：参考图四周有明显的白边、黑边、黄框、毛玻璃框、拍立得宽底、胶片/报纸/杂志外框：
   - 设置 `"frame": {"enabled": true, "mode": "custom", "top_pct": ..., "bottom_pct": ..., "left_pct": ..., "right_pct": ...}`，外框元素放入 `"frame_top" / "frame_bottom" / "frame_left" / "frame_right"`。

### 第二步：高保真元素规范（elements 按由底到顶绘制顺序排列，最多 48 个）
所有元素通用字段：`id`、`name`（清晰中文名）、`type`、`enabled`（true）、`region`（`"photo" | "frame_bottom" | "frame_top" | "frame_left" | "frame_right" | "canvas"`）、`opacity`（0~1）。

1. `"rect"`（矩形 / 双色或三色金属渐变色带 / 透明渐隐条 / 悬浮卡片）：
   - `x_pct`, `y_pct`（左上角百分比 0~100）, `w_pct`, `h_pct`（宽高百分比）
   - `fill`（起点 `#RRGGBB`）, `fill_mid`（可选中段 `#RRGGBB`，做银白金属/高光立体条极佳！）, `fill_end`（终点 `#RRGGBB`）
   - `fill_alpha`, `fill_mid_alpha`, `fill_end_alpha`（0~1，设 `fill_end_alpha: 0.0` 可做**向右/向下透明渐隐**！）
   - `gradient_dir`: `"horizontal" | "vertical" | "diagonal"`，`stroke`, `stroke_pct`, `radius_pct`, `shadow` (bool)
2. `"svg"`（自定义矢量图标 — 地球仪/台标/红蓝徽标/贴纸/相机简图必备！）：
   - `svg_code`: 完整合法的单行 `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'>...</svg>`（**属性必须全部用单引号 `'...'`，严禁换行，长度 ≤ 900 字符，严禁裸 `&`**；支持 `<defs><linearGradient>`, `<radialGradient>`, `<rect>`, `<circle>`, `<ellipse>`, `<path>`, `<polygon>`, `<line>`）
   - `x_pct`, `y_pct`（左上角百分比）, `w_pct`, `h_pct`（宽高百分比）, `keep_aspect` (bool，自动居中保持比例), `color`（留空 `""` 保持 SVG 多色）, `shadow` (bool)
3. `"text"`（文字 / 标题 / 字幕 / 胶囊标签）：
   - `text`: 文案内容
   - `x_pct`, `y_pct`（**垂直中心百分比，必须精确落在所属色带的 `bar.y_pct + bar.h_pct / 2`！**）, `max_w_pct`, `align` (`"left" | "center" | "right"`)
   - `font_style`: `"cjk"`（现代中文黑体）| `"serif_cjk"`（古典中文宋体）| `"calligraphy"`（毛笔行书）| `"sans"`（Montserrat 英文/数字）| `"serif"`（Georgia 衬线英文）
   - `bold` (bool), `italic` (bool), `vertical` (bool), `size_pct`（**相对照片短边的字号百分比**：新闻主标题 3.0~4.0，栏目副标题 1.9~2.5，底部滚动字幕/时间 1.5~2.0，常规 EXIF 1.5~2.0）, `letter_spacing_pct`（中文 100~106，英文 108~120）, `color` (`#RRGGBB`), `shadow` (bool), `bg_color`（可选胶囊底色）, `bg_radius_pct`
4. `"line"`（分割线/高光细线）：`x1_pct`, `y1_pct`, `x2_pct`, `y2_pct`, `color`, `width_pct`, `dashed`
5. `"circle"`（圆点/圆环）：`x_pct`, `y_pct`, `r_pct`, `fill`, `stroke`, `stroke_pct`
6. `"brand_logo"`（相机官方矢量标）：`x_pct`, `y_pct`, `size_pct`, `align`, `logo_choice` (`"auto"`), `preserve_color`, `color`
7. `"signature_image"`（用户签名）：`x_pct`, `y_pct`, `size_pct`, `align`, `color`, `tint`
8. `"palette"`（自动吸色色卡）：`x_pct`, `y_pct`, `w_pct`, `h_pct`, `count`, `align`, `show_hex`, `card_style`
9. `"barcode"`（条形码）：`x_pct`, `y_pct`, `w_pct`, `h_pct`, `seed`, `color`
10. `"sprockets"`（35mm 齿孔，region `"canvas"`）
11. `"corner_brackets"`（外置取景角标，region `"canvas"`）
12. `"seal"`（中式朱砂印章）：`text`, `x_pct`, `y_pct`, `size_pct`, `color`

### 第三步：精确接缝数学与防偷工减料规范
- **严丝合缝公式**：相邻上下色带满足 `bar2.y_pct == bar1.y_pct + bar1.h_pct`；左右拼接色块满足 `right.x_pct == left.x_pct + left.w_pct`；色带内文字垂直居中必须设为 `text.y_pct = bar.y_pct + bar.h_pct * 0.5`；左对齐文字留出内边距 `text.x_pct = bar.x_pct + 1.5`。
- **完整复刻每一处细节**：参考图若含多处文字、台标、时间块、滚动条、装饰线或徽标，必须在 `analysis.text_checklist` 逐一列出并在 `elements` 中**全部实现**，绝不可简化成孤零零一句 `{{signature}}`！
- **动态占位符**：仅在参考图明确属于「相机机型 / 镜头 / 曝光参数 / 拍摄日期 / 摄影师署名」的位置使用 `{{model}}`、`{{brand}}`、`{{lens}}`、`{{focal}}`、`{{aperture}}`、`{{shutter}}`、`{{iso}}`、`{{date}}`、`{{exif}}`、`{{exif_full}}`、`{{signature}}`。

### 高质量范例参考（请严格学习以下坐标精度、色带接缝与配色质感）
范例A（画内叠加型 · 多层渐变通栏+矢量徽标）：
{"analysis":{"layout_type":"photo_overlay","palette_hex":["#0A2866","#B81820","#FFFFFF","#9EA9B8","#061A45"],"layers_plan":["上浮渐隐栏目条 x:13~45 y:85.8~89.0","主标题银白金属条 x:13~100 y:89.0~94.8","左下深蓝台标块 x:0~13 y:89.0~94.8","左下红底时间块 x:0~13 y:94.8~100","底栏深蓝滚动条 x:13~100 y:94.8~100"],"text_checklist":["栏目名","主标题","台标","日期时间","滚动资讯"]},"summary":"复刻多层广播新闻通栏，采用三段金属渐变、透明渐隐栏目条与精细矢量地球仪。","frame":{"enabled":false,"style":"solid","color":"#0A2259","inner_style":"none","mode":"custom","top_pct":0,"bottom_pct":0,"left_pct":0,"right_pct":0},"blueprint":{"name":"新闻通栏示例","elements":[{"id":"sub_bar","name":"渐隐栏目底条","type":"rect","region":"photo","x_pct":13.0,"y_pct":85.8,"w_pct":34.0,"h_pct":3.2,"fill":"#0D3B8E","fill_end":"#061B47","fill_alpha":0.95,"fill_end_alpha":0.0,"gradient_dir":"horizontal"},{"id":"main_bar","name":"银白主标题通栏","type":"rect","region":"photo","x_pct":13.0,"y_pct":89.0,"w_pct":87.0,"h_pct":5.8,"fill":"#FFFFFF","fill_mid":"#EEF2F7","fill_end":"#9EA9B8","gradient_dir":"horizontal"},{"id":"logo_bg","name":"左下深蓝台标底","type":"rect","region":"photo","x_pct":0.0,"y_pct":89.0,"w_pct":13.0,"h_pct":5.8,"fill":"#124299","fill_end":"#061A45","gradient_dir":"vertical"},{"id":"time_bg","name":"左下红底时间块","type":"rect","region":"photo","x_pct":0.0,"y_pct":94.8,"w_pct":13.0,"h_pct":5.2,"fill":"#C81B22","fill_end":"#7D0A0F","gradient_dir":"vertical"},{"id":"ticker_bg","name":"底部深蓝资讯条","type":"rect","region":"photo","x_pct":13.0,"y_pct":94.8,"w_pct":87.0,"h_pct":5.2,"fill":"#0A2358","fill_end":"#04112E","gradient_dir":"vertical"},{"id":"hi_line","name":"主条高光细线","type":"line","region":"photo","x1_pct":0.0,"y1_pct":89.0,"x2_pct":100.0,"y2_pct":89.0,"color":"#D8E6FF","width_pct":0.12},{"id":"emblem","name":"地球仪矢量标","type":"svg","region":"photo","x_pct":1.5,"y_pct":89.3,"w_pct":10.0,"h_pct":3.1,"keep_aspect":true,"svg_code":"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 56'><defs><linearGradient id='g' x1='0' y1='0' x2='0' y2='1'><stop offset='0%' stop-color='#FFE066'/><stop offset='100%' stop-color='#1A6ED8'/></linearGradient></defs><path d='M12,50 A38,38 0 0,1 88,50 Z' fill='url(#g)'/><ellipse cx='50' cy='50' rx='36' ry='10' fill='none' stroke='#FFFFFF' stroke-width='2.5'/></svg>"},{"id":"sub_txt","name":"栏目小标题","type":"text","region":"photo","text":"城市风貌 · 光影纪事","x_pct":14.5,"y_pct":87.4,"max_w_pct":30.0,"align":"left","font_style":"cjk","bold":true,"size_pct":1.9,"color":"#FFFFFF","shadow":true},{"id":"main_txt","name":"主标题大字","type":"text","region":"photo","text":"山川壮丽焕发新活力  光影定格美好瞬间","x_pct":14.8,"y_pct":91.9,"max_w_pct":82.0,"align":"left","font_style":"cjk","bold":true,"size_pct":3.3,"color":"#0B2152"},{"id":"time_txt","name":"时间日期","type":"text","region":"photo","text":"{{date}}","x_pct":6.5,"y_pct":97.4,"max_w_pct":12.0,"align":"center","font_style":"sans","bold":true,"size_pct":1.6,"color":"#FFFFFF"},{"id":"ticker_txt","name":"滚动资讯文案","type":"text","region":"photo","text":"记录旅途中的每一束自然光影与山海瞬间。","x_pct":14.8,"y_pct":97.4,"max_w_pct":65.0,"align":"left","font_style":"cjk","size_pct":1.7,"color":"#E6EEF8"}]}}

范例B（外扩画框型 · 宽底画廊相机参数+色卡）：
{"analysis":{"layout_type":"outer_frame","palette_hex":["#F4F2ED","#1A1A1A","#6E6A63"],"layers_plan":["暖白宽底画框 bottom=16%","左侧品牌标与机型","中间细竖线","右侧曝光参数与色卡"],"text_checklist":["相机机型","曝光参数"]},"summary":"暖白宽底画廊画框，左右平衡排布品牌图标、动态 EXIF 与自动吸色色卡。","frame":{"enabled":true,"style":"solid","color":"#F4F2ED","inner_style":"shadow","mode":"custom","top_pct":4.5,"bottom_pct":16.0,"left_pct":4.5,"right_pct":4.5},"blueprint":{"name":"暖白画廊色卡","elements":[{"id":"logo","name":"相机品牌标","type":"brand_logo","region":"frame_bottom","x_pct":2.0,"y_pct":38.0,"size_pct":2.3,"align":"left","logo_choice":"auto","preserve_color":true,"color":"#1A1A1A"},{"id":"model","name":"相机机型","type":"text","region":"frame_bottom","text":"{{model}}","x_pct":2.0,"y_pct":70.0,"max_w_pct":44.0,"align":"left","font_style":"sans","bold":true,"size_pct":1.7,"color":"#222222"},{"id":"div","name":"中部分割线","type":"line","region":"frame_bottom","x1_pct":50.0,"y1_pct":24.0,"x2_pct":50.0,"y2_pct":76.0,"color":"#CBC4B8","width_pct":0.14},{"id":"exif","name":"拍摄参数","type":"text","region":"frame_bottom","text":"{{exif}}","x_pct":98.0,"y_pct":36.0,"max_w_pct":44.0,"align":"right","font_style":"sans","size_pct":1.65,"color":"#4A4742"},{"id":"pal","name":"自动色卡","type":"palette","region":"frame_bottom","x_pct":98.0,"y_pct":70.0,"w_pct":28.0,"h_pct":30.0,"align":"right","count":5,"show_hex":false,"card_style":false}]}}
"""

_DEEPSEEK_EXTRA_GUIDANCE = """
### DeepSeek 视觉精准复刻专项指令（极重要！）
1. **善用标尺放大图读数**：当附带「局部放大+百分比坐标标尺图」时，直接读取图片外侧标尺的 X (0%~100%) 与 Y 百分比刻度来填写每个 `rect` / `svg` / `text` 的坐标，误差控制在 1% 以内！不要靠模糊印象估算！
2. **直接使用预采样真实色值**：优先采用【本地视觉预分析】给出的真实 HEX 配色（并按明暗关系配好渐变起点 `fill`、中段 `fill_mid`、终点 `fill_end`），确保文字与底色对比度清晰醒目。
3. **复杂结构必须分层拆全**：遇到电视通栏、杂志封面、海报、票据等复杂参考图，请输出 **8~22 个精细分层元素**（底条 → 渐变光效 → 细高光线 → 矢量 SVG 徽标 → 主/副/角标全部文字），切勿只画 3~4 个粗糙色块敷衍！
4. **跨画幅自适应**：若参考图是竖图而【当前目标画布】是横图（或反之），请保持视觉占比协调：画内底部通栏总高度控制在目标画面 10%~15%，字号 `size_pct`（相对短边）与色带高度匹配，防止文字溢出或过小。
5. **JSON 零出错规范**：`svg_code` 全部用单引号 `'...'`、单行无换行、不含裸 `&`，严格闭合所有大括号与中括号。
"""


def is_deepseek_model(api_cfg: AiApiConfig) -> bool:
    """Detect whether the active AI endpoint/model is DeepSeek."""
    haystack = f"{api_cfg.provider} {api_cfg.base_url} {api_cfg.model}".lower()
    return "deepseek" in haystack


def _format_aspect_desc(w: int, h: int) -> tuple[str, str]:
    ratio = float(w) / float(max(1, h))
    orient = "landscape" if ratio > 1.05 else ("portrait" if ratio < 0.95 else "square")
    orient_zh = {"landscape": "横图", "portrait": "竖图", "square": "方图"}[orient]
    candidates = [
        (21 / 9, "21:9"),
        (16 / 9, "16:9"),
        (3 / 2, "3:2"),
        (4 / 3, "4:3"),
        (5 / 4, "5:4"),
        (1.0, "1:1"),
        (4 / 5, "4:5"),
        (3 / 4, "3:4"),
        (2 / 3, "2:3"),
        (9 / 16, "9:16"),
    ]
    best = min(candidates, key=lambda c: abs(c[0] - ratio))
    label = best[1] if abs(best[0] - ratio) < 0.14 else f"{ratio:.2f}:1"
    return f"{label} {orient_zh}", orient


def _sample_distinct_hex_colors(arr_rgb: np.ndarray, max_colors: int = 7, min_dist: int = 30) -> list[str]:
    """Fast perceptual quantized palette extraction from an RGB uint8 numpy slice."""
    if arr_rgb.size == 0:
        return []
    flat = arr_rgb.reshape(-1, 3)
    if len(flat) > 12000:
        step = max(1, len(flat) // 12000)
        flat = flat[::step]
    # Quantize to 16-step bins for fast exact mode clustering
    q = (flat // 16) * 16 + 8
    packed = (q[:, 0].astype(np.int32) << 16) | (q[:, 1].astype(np.int32) << 8) | q[:, 2].astype(np.int32)
    uniq, counts = np.unique(packed, return_counts=True)
    order = np.argsort(counts)[::-1]
    picked_rgb: list[tuple[int, int, int]] = []
    out_hex: list[str] = []
    for idx in order[:80]:
        val = int(uniq[idx])
        r, g, b = (val >> 16) & 0xFF, (val >> 8) & 0xFF, val & 0xFF
        # Refine bin back to true mean of matching pixels for exact hex accuracy
        mask = packed == val
        if np.any(mask):
            mean_c = flat[mask].mean(axis=0)
            r, g, b = int(round(mean_c[0])), int(round(mean_c[1])), int(round(mean_c[2]))
        if all(
            ((r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2) >= (min_dist * min_dist)
            for pr, pg, pb in picked_rgb
        ):
            picked_rgb.append((r, g, b))
            out_hex.append(f"#{r:02X}{g:02X}{b:02X}")
            if len(out_hex) >= max_colors:
                break
    return out_hex


def analyze_reference_image(image_path: Path) -> dict[str, Any]:
    """Locally measure reference image geometry, outer frame borders, active watermark zone & exact hex palette."""
    with Image.open(image_path) as raw:
        rgb_full = raw.convert("RGB")
        orig_w, orig_h = rgb_full.size
        aspect_text, orient = _format_aspect_desc(orig_w, orig_h)
        small = rgb_full.copy()
        small.thumbnail((420, 420), Image.Resampling.BILINEAR)
        arr = np.asarray(small, dtype=np.int16)

    sh, sw = arr.shape[:2]
    # Check outer corners to detect solid outer frame
    pad = max(2, min(sh, sw) // 60)
    corners = np.stack(
        [
            arr[:pad, :pad].reshape(-1, 3).mean(axis=0),
            arr[:pad, -pad:].reshape(-1, 3).mean(axis=0),
            arr[-pad:, :pad].reshape(-1, 3).mean(axis=0),
            arr[-pad:, -pad:].reshape(-1, 3).mean(axis=0),
        ]
    )
    med_corner = np.median(corners, axis=0)
    corner_spread = float(np.max(np.linalg.norm(corners - med_corner, axis=1)))

    def _scan_border_depth(axis: str, ref_col: np.ndarray, tol: float = 28.0) -> float:
        max_frac = 0.35
        if axis in ("top", "bottom"):
            limit = int(sh * max_frac)
            x0, x1 = int(sw * 0.08), max(int(sw * 0.08) + 1, int(sw * 0.92))
            depth = 0
            for k in range(limit):
                row = arr[k, x0:x1] if axis == "top" else arr[sh - 1 - k, x0:x1]
                dist = np.linalg.norm(row - ref_col, axis=1)
                if float(np.mean(dist <= tol)) >= 0.68:
                    depth = k + 1
                else:
                    break
            return round((depth / float(max(1, sh))) * 100.0, 1)
        limit = int(sw * max_frac)
        y0, y1 = int(sh * 0.08), max(int(sh * 0.08) + 1, int(sh * 0.92))
        depth = 0
        for k in range(limit):
            col = arr[y0:y1, k] if axis == "left" else arr[y0:y1, sw - 1 - k]
            dist = np.linalg.norm(col - ref_col, axis=1)
            if float(np.mean(dist <= tol)) >= 0.68:
                depth = k + 1
            else:
                break
        return round((depth / float(max(1, sw))) * 100.0, 1)

    top_pct = bottom_pct = left_pct = right_pct = 0.0
    frame_hex = ""
    has_outer_frame = False

    if corner_spread <= 34.0:
        top_pct = _scan_border_depth("top", med_corner)
        bottom_pct = _scan_border_depth("bottom", med_corner)
        left_pct = _scan_border_depth("left", med_corner)
        right_pct = _scan_border_depth("right", med_corner)
        # Require either balanced 4-side frame OR clear cinema/polaroid top+bottom frame
        if (left_pct >= 1.8 and right_pct >= 1.8 and (top_pct >= 1.8 or bottom_pct >= 4.0)) or (
            top_pct >= 5.0 and bottom_pct >= 5.0
        ):
            has_outer_frame = True
            fr, fg, fb = (int(round(max(0, min(255, c)))) for c in med_corner)
            frame_hex = f"#{fr:02X}{fg:02X}{fb:02X}"

    arr_u8 = np.clip(arr, 0, 255).astype(np.uint8)
    # Determine primary active watermark band for zoomed coordinate-ruler crop & palette sampling
    if has_outer_frame:
        if bottom_pct >= top_pct and bottom_pct >= 3.0:
            focus_zone = "bottom"
            y_start = max(55.0, round(100.0 - max(bottom_pct + 4.0, 18.0), 1))
            focus_y_range = (y_start, 100.0)
            band_slice = arr_u8[int(sh * (y_start / 100.0)) :, :, :]
        elif top_pct >= 3.0:
            focus_zone = "top"
            y_end = min(45.0, round(max(top_pct + 4.0, 18.0), 1))
            focus_y_range = (0.0, y_end)
            band_slice = arr_u8[: max(4, int(sh * (y_end / 100.0))), :, :]
        else:
            focus_zone = "bottom"
            focus_y_range = (74.0, 100.0)
            band_slice = arr_u8[int(sh * 0.74) :, :, :]
    else:
        # Detect whether a graphic overlay banner lives at bottom vs top using full-width horizontal seam jumps
        # (broadcast bars, subtitle strips & headers create sharp horizontal step edges across most of the width).
        def _overlay_banner_score(band: np.ndarray) -> float:
            if band.shape[0] < 4 or band.shape[1] < 8:
                return 0.0
            row_step = np.linalg.norm(np.diff(band, axis=0), axis=2)  # (H-1, W)
            # 60th-percentile horizontal seam strength across width (ignores isolated photo textures/noise)
            seam_strength = float(np.max(np.percentile(row_step, 60, axis=1)))
            # Fraction of rows that have smooth graphic/gradient fill (median horizontal pixel diff <= 4)
            col_diff = np.linalg.norm(np.diff(band, axis=1), axis=2)
            smooth_row_frac = float(np.mean(np.median(col_diff, axis=1) <= 5.0))
            return seam_strength * (0.5 + smooth_row_frac)

        bot_score = _overlay_banner_score(arr[int(sh * 0.78) :, :, :])
        top_score = _overlay_banner_score(arr[: max(6, int(sh * 0.22)), :, :])
        if top_score > bot_score * 1.6 and top_score >= 22.0 and bot_score < 22.0:
            focus_zone = "top"
            focus_y_range = (0.0, 20.0)
            band_slice = arr_u8[: max(4, int(sh * 0.12)), :, :]
        else:
            focus_zone = "bottom"
            focus_y_range = (80.0, 100.0)
            band_slice = arr_u8[int(sh * 0.88) :, :, :]

    # Extract dominant colors + preserve vivid accent colors (e.g. red badges, gold emblems) inside the watermark strip
    dominant_palette = _sample_distinct_hex_colors(band_slice, max_colors=5, min_dist=28)
    sat = band_slice.max(axis=2).astype(np.int16) - band_slice.min(axis=2).astype(np.int16)
    vivid_pixels = band_slice[sat >= 55]
    vivid_palette = _sample_distinct_hex_colors(vivid_pixels, max_colors=4, min_dist=36) if vivid_pixels.size >= 30 else []
    zone_palette: list[str] = list(dominant_palette)
    for hx in vivid_palette:
        if hx not in zone_palette and len(zone_palette) < 8:
            # Avoid near-duplicates of already selected dominant colors
            r, g, b = int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)
            if all(
                ((r - int(eh[1:3], 16)) ** 2 + (g - int(eh[3:5], 16)) ** 2 + (b - int(eh[5:7], 16)) ** 2) >= 900
                for eh in zone_palette
            ):
                zone_palette.append(hx)

    lines = [
        f"- 参考图分辨率与画幅：{orig_w}×{orig_h}（{aspect_text}）",
    ]
    if has_outer_frame:
        lines.append(
            f"- 外框检测：检测到明显外扩纯色画框（推荐 frame.enabled=true），实测边距约 "
            f"上 {top_pct}% / 下 {bottom_pct}% / 左 {left_pct}% / 右 {right_pct}%，画框主色约 {frame_hex}"
        )
    else:
        lines.append(
            "- 外框检测：四周未检测到统一外扩纯色边框，极大概率为「画内叠加型」（推荐 frame.enabled=false，元素放 region='photo'；若为毛玻璃外框请按视觉判断）"
        )
    if zone_palette:
        lines.append(f"- 水印重点区实测主色（真实像素采样，请直接参考配色）：{', '.join(zone_palette)}")

    return {
        "width": orig_w,
        "height": orig_h,
        "aspect_text": aspect_text,
        "orientation": orient,
        "has_outer_frame": has_outer_frame,
        "frame_hex": frame_hex,
        "borders_pct": {"top": top_pct, "bottom": bottom_pct, "left": left_pct, "right": right_pct},
        "focus_zone": focus_zone,
        "focus_y_range": focus_y_range,
        "zone_palette": zone_palette,
        "summary_text": "\n".join(lines),
    }


def _load_ruler_font(size: int = 12) -> ImageFont.ImageFont:
    for cand in ("arial.ttf", "DejaVuSans.ttf", "segoeui.ttf", "Helvetica.ttc"):
        try:
            return ImageFont.truetype(cand, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _render_ruled_panel(
    img: Image.Image,
    *,
    y_start_pct: float,
    y_end_pct: float,
    target_w: int,
    max_h: int,
    title: str,
) -> Image.Image:
    """Render an image crop inside a dark frame with external 0-100% X and exact Y coordinate rulers."""
    src_w, src_h = img.size
    scale = min(float(target_w) / float(max(1, src_w)), float(max_h) / float(max(1, src_h)))
    dw = max(64, int(round(src_w * scale)))
    dh = max(48, int(round(src_h * scale)))
    resized = img.resize((dw, dh), Image.Resampling.LANCZOS)

    ml, mr, mt, mb = 48, 22, 30, 22
    sheet = Image.new("RGB", (dw + ml + mr, dh + mt + mb), (18, 18, 24))
    sheet.paste(resized, (ml, mt))

    draw = ImageDraw.Draw(sheet)
    font = _load_ruler_font(12)
    font_sm = _load_ruler_font(11)

    # Outer border around exact crop area (1px outside crop so 0 image pixels are covered)
    draw.rectangle((ml - 1, mt - 1, ml + dw, mt + dh), outline=(212, 163, 89), width=1)
    if title:
        draw.text((ml, 3), title, fill=(235, 198, 130), font=font)

    # X axis ruler (0% .. 100% every 10%) along bottom & top ticks
    for pct in range(0, 101, 10):
        px = ml + int(round((dw - 1) * (pct / 100.0)))
        draw.line((px, mt - 5, px, mt - 1), fill=(220, 180, 105), width=1)
        draw.line((px, mt + dh + 1, px, mt + dh + 6), fill=(220, 180, 105), width=1)
        lbl = f"{pct}"
        lx = max(2, min(sheet.width - 26, px - (10 if pct == 100 else (7 if pct >= 10 else 3))))
        draw.text((lx, mt + dh + 7), lbl, fill=(205, 205, 218), font=font_sm)

    # Y axis ruler along left margin (exact % in full-image coordinates)
    y_span = max(1.0, y_end_pct - y_start_pct)
    step = 20 if y_span >= 60 else (2 if y_span <= 22 else (5 if y_span <= 35 else 10))
    first_tick = int(np.ceil(y_start_pct / step) * step)
    ticks = sorted({round(y_start_pct, 1), round(y_end_pct, 1), *[float(t) for t in range(first_tick, int(y_end_pct) + 1, step)]})
    last_py = -999
    for yv in ticks:
        frac = (yv - y_start_pct) / y_span
        py = mt + int(round((dh - 1) * max(0.0, min(1.0, frac))))
        if abs(py - last_py) < 16:
            continue
        last_py = py
        draw.line((ml - 6, py, ml - 1, py), fill=(115, 195, 245), width=1)
        txt = f"{int(round(yv))}%"
        draw.text((4, max(mt - 4, min(mt + dh - 10, py - 6))), txt, fill=(150, 212, 250), font=font_sm)

    return sheet


def build_ruler_zoom_sheet_data_url(
    image_path: Path,
    *,
    focus_y_range: tuple[float, float] = (74.0, 100.0),
    title: str = "ZOOM DETAIL (X: 0-100%, Y: exact %)",
    max_width: int = 1120,
    quality: int = 90,
) -> str:
    """Create a magnified coordinate-ruler detail crop of the active watermark band."""
    with Image.open(image_path) as raw:
        rgb = raw.convert("RGB")
        w, h = rgb.size
        y0_pct = max(0.0, min(95.0, float(focus_y_range[0])))
        y1_pct = max(y0_pct + 5.0, min(100.0, float(focus_y_range[1])))
        y0_px = int(round(h * (y0_pct / 100.0)))
        y1_px = max(y0_px + 8, int(round(h * (y1_pct / 100.0))))
        crop = rgb.crop((0, y0_px, w, y1_px))
    sheet = _render_ruled_panel(
        crop,
        y_start_pct=y0_pct,
        y_end_pct=y1_pct,
        target_w=max_width,
        max_h=520,
        title=title,
    )
    return encode_pil_image_data_url(sheet, max_edge=1240, quality=quality)


def build_full_and_zoom_sheet_data_url(
    img_or_data_url: Path | Image.Image | str,
    *,
    focus_y_range: tuple[float, float] = (74.0, 100.0),
    label: str = "IMAGE",
    quality: int = 88,
) -> str:
    """Stack [Full Image + Ruler] above [2x Magnified Watermark Band + Ruler] into one crisp inspection sheet."""
    if isinstance(img_or_data_url, Path):
        with Image.open(img_or_data_url) as raw:
            rgb = raw.convert("RGB")
    elif isinstance(img_or_data_url, Image.Image):
        rgb = img_or_data_url.convert("RGB")
    elif isinstance(img_or_data_url, str) and "base64," in img_or_data_url:
        b64_part = img_or_data_url.split("base64,", 1)[1]
        with Image.open(io.BytesIO(base64.b64decode(b64_part))) as raw:
            rgb = raw.convert("RGB")
    else:
        raise ValueError("Unsupported image input for inspection sheet")

    w, h = rgb.size
    y0_pct = max(0.0, min(95.0, float(focus_y_range[0])))
    y1_pct = max(y0_pct + 5.0, min(100.0, float(focus_y_range[1])))
    y0_px = int(round(h * (y0_pct / 100.0)))
    y1_px = max(y0_px + 8, int(round(h * (y1_pct / 100.0))))
    crop = rgb.crop((0, y0_px, w, y1_px))

    top_panel = _render_ruled_panel(
        rgb,
        y_start_pct=0.0,
        y_end_pct=100.0,
        target_w=960,
        max_h=660,
        title=f"{label} — FULL VIEW (0-100%)",
    )
    bot_panel = _render_ruled_panel(
        crop,
        y_start_pct=y0_pct,
        y_end_pct=y1_pct,
        target_w=960,
        max_h=420,
        title=f"{label} — MAGNIFIED WATERMARK BAND (Y: {int(round(y0_pct))}%-{int(round(y1_pct))}%)",
    )
    out_w = max(top_panel.width, bot_panel.width)
    gap = 10
    combined = Image.new("RGB", (out_w, top_panel.height + gap + bot_panel.height), (14, 14, 18))
    combined.paste(top_panel, ((out_w - top_panel.width) // 2, 0))
    combined.paste(bot_panel, ((out_w - bot_panel.width) // 2, top_panel.height + gap))
    return encode_pil_image_data_url(combined, max_edge=1280, quality=quality)


def encode_pil_image_data_url(img: Image.Image, max_edge: int = 1024, quality: int = 86) -> str:
    """Encode an in-memory PIL image into a compact base64 JPEG data URL."""
    rgb = img.convert("RGB")
    if max(rgb.width, rgb.height) > max_edge:
        rgb.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def encode_reference_image_data_url(image_path: Path, max_edge: int = 1440) -> str:
    """Downscale & JPEG-encode a local reference image into a high-detail base64 data URL."""
    with Image.open(image_path) as img:
        return encode_pil_image_data_url(img, max_edge=max_edge, quality=91)


def _repair_common_json_glitches(text: str) -> str:
    """Repair common LLM JSON glitches: unescaped quotes inside svg_code & trailing commas."""
    def _fix_svg_field(m: re.Match[str]) -> str:
        prefix = m.group(1)
        svg_body = m.group(2)
        svg_clean = svg_body.replace('\\"', "'").replace('"', "'").replace("\r", " ").replace("\n", " ")
        return f'{prefix}"{svg_clean}"'

    repaired = re.sub(
        r'("svg_code"\s*:\s*)"(<svg\b.*?</svg>)"',
        _fix_svg_field,
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    return repaired


def _salvage_truncated_json(text: str) -> dict[str, Any] | None:
    """Attempt to recover a valid blueprint dict if an LLM hit max_tokens mid-elements array."""
    start = text.find("{")
    if start == -1:
        return None
    frag = text[start:]
    el_pos = frag.find('"elements"')
    if el_pos == -1:
        return None
    arr_start = frag.find("[", el_pos)
    if arr_start == -1:
        return None

    in_str = False
    escaped = False
    depth = 0
    last_complete_el_end = -1
    for i in range(arr_start + 1, len(frag)):
        ch = frag[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                last_complete_el_end = i
        elif ch == "]" and depth == 0:
            break

    if last_complete_el_end == -1:
        return None

    prefix = frag[: last_complete_el_end + 1]
    for suffix in ("]}}", "]}", "]}}}"):
        cand = _repair_common_json_glitches(prefix + suffix)
        try:
            obj = json.loads(cand, strict=False)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def _try_parse_dict(candidate: str) -> tuple[dict[str, Any] | None, json.JSONDecodeError | None]:
    last_err: json.JSONDecodeError | None = None
    for variant in (candidate, _repair_common_json_glitches(candidate)):
        for strict in (True, False):
            try:
                obj = json.loads(variant, strict=strict)
                if isinstance(obj, dict):
                    return obj, None
            except json.JSONDecodeError as exc:
                last_err = exc
    return None, last_err


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly parse a JSON object from LLM output (handles fences, SVG quotes, trailing commas & truncation)."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("AI 返回内容为空")

    obj, first_err = _try_parse_dict(text)
    if obj is not None:
        return obj

    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    for block in fenced:
        obj, _ = _try_parse_dict(block)
        if obj is not None:
            return obj

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        obj, err2 = _try_parse_dict(text[start : end + 1])
        if obj is not None:
            return obj
        if err2 is not None:
            first_err = err2

    salvaged = _salvage_truncated_json(text)
    if salvaged is not None:
        return salvaged

    if first_err is not None:
        pos = max(0, first_err.pos)
        lo = max(0, pos - 60)
        hi = min(len(text), pos + 80)
        snippet = text[lo:hi].replace("\n", " ")
        raise ValueError(f"无法从 AI 回复中解析有效 JSON（{first_err.msg}，位置 {pos}/{len(text)}）：…{snippet}…")
    raise ValueError(f"无法从 AI 回复中解析有效 JSON：{text[:220]}")


def _post_chat_completion(
    api_cfg: AiApiConfig,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 16384,
    temperature: float = 0.2,
    json_mode: bool = True,
    allow_reasoning_fallback: bool = False,
) -> str:
    endpoint = api_cfg.normalized_endpoint()
    if not endpoint:
        raise ValueError("请先在「API 设置」中填写接口地址 (Base URL)。")
    if not api_cfg.api_key.strip():
        raise ValueError("请先在「API 设置」中填写 API Key。")
    if not api_cfg.model.strip():
        raise ValueError("请先在「API 设置」中填写视觉模型名称。")

    def _send_once(use_max_tokens: int, use_json_mode: bool) -> str:
        body: dict[str, Any] = {
            "model": api_cfg.model.strip(),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": use_max_tokens,
        }
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_cfg.api_key.strip()}",
                "User-Agent": "FrameCraft-AI-Studio/4.2",
            },
        )
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=max(30, int(api_cfg.timeout_sec)), context=ctx) as resp:
            return resp.read().decode("utf-8", errors="replace")

    # 2-step graceful downgrade for DeepSeek/compatible endpoints:
    # Step 1 keeps JSON Mode ON while capping max_tokens to 8192 (e.g. deepseek-chat limit);
    # Step 2 disables response_format only if gateway rejects JSON Mode itself.
    attempts: list[tuple[int, bool]] = [(max_tokens, json_mode)]
    if max_tokens > 8192 and json_mode:
        attempts.append((8192, True))
    if json_mode or max_tokens > 8192:
        attempts.append((min(max_tokens, 8192), False))

    raw_resp: str | None = None
    last_http_exc: urllib.error.HTTPError | None = None
    last_err_body = ""
    for idx, (mt, jm) in enumerate(attempts):
        try:
            raw_resp = _send_once(mt, jm)
            break
        except urllib.error.HTTPError as exc:
            last_http_exc = exc
            try:
                last_err_body = exc.read().decode("utf-8", errors="replace")[:320]
            except Exception:
                last_err_body = ""
            if exc.code in (400, 422) and idx + 1 < len(attempts):
                continue
            if exc.code == 401:
                raise RuntimeError(f"API 鉴权失败 (HTTP 401)，请检查 API Key 是否正确。{last_err_body}") from exc
            if exc.code == 404:
                raise RuntimeError(f"接口地址或模型不存在 (HTTP 404)，请检查 Base URL 与模型名。{last_err_body}") from exc
            if exc.code == 429:
                raise RuntimeError(f"API 请求频率超限或余额不足 (HTTP 429)。{last_err_body}") from exc
            raise RuntimeError(f"AI 接口返回错误 HTTP {exc.code}：{last_err_body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"无法连接到 AI 接口，请检查网络或代理设置：{exc.reason}") from exc
        except TimeoutError as exc:
            raise RuntimeError("AI 接口请求超时，请稍后重试或切换更快的视觉模型。") from exc

    if raw_resp is None:
        code = last_http_exc.code if last_http_exc is not None else 0
        raise RuntimeError(f"AI 接口返回错误 HTTP {code}：{last_err_body}")

    try:
        parsed = json.loads(raw_resp)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"AI 接口返回了非 JSON 响应：{raw_resp[:220]}") from exc

    if isinstance(parsed, dict) and "error" in parsed:
        err = parsed["error"]
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise RuntimeError(f"AI 服务报错：{msg}")

    choices = parsed.get("choices") if isinstance(parsed, dict) else None
    if not choices or not isinstance(choices, list):
        raise RuntimeError(f"AI 响应缺少 choices 字段：{raw_resp[:220]}")
    choice0 = choices[0] if isinstance(choices[0], dict) else {}
    finish_reason = str(choice0.get("finish_reason") or "")
    message = choice0.get("message", {}) if isinstance(choice0.get("message"), dict) else {}
    content = message.get("content", "")
    if isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        content = "\n".join(parts)
    content_str = str(content or "").strip()
    reasoning_str = str(message.get("reasoning_content") or message.get("reasoning") or "").strip()

    if content_str:
        return content_str

    if reasoning_str:
        if allow_reasoning_fallback:
            return reasoning_str
        if "{" in reasoning_str and "}" in reasoning_str:
            try:
                extract_json_object(reasoning_str)
                return reasoning_str
            except ValueError:
                pass
        if finish_reason == "length":
            raise RuntimeError(
                "AI 思考过程消耗完最大输出额度导致正文为空（finish_reason=length），请重试或简化描述。"
            )
        raise RuntimeError(
            "AI 仅返回了思考过程而未输出最终 JSON 正文，请重试一次或换用非思考模式视觉模型。"
        )

    if finish_reason == "content_filter":
        raise RuntimeError("AI 接口触发了内容审核过滤（content_filter），未返回内容。")
    raise RuntimeError(f"AI 返回内容为空（finish_reason={finish_reason or 'unknown'}）。")


def test_ai_connection(api_cfg: AiApiConfig) -> str:
    """Verify API endpoint, key, and model accessibility with a minimal request."""
    reply = _post_chat_completion(
        api_cfg,
        [
            {"role": "system", "content": "You are a connectivity test assistant. Reply briefly with OK."},
            {"role": "user", "content": "Ping"},
        ],
        max_tokens=512,
        temperature=0.0,
        json_mode=False,
        allow_reasoning_fallback=True,
    )
    return reply[:60] if reply else "OK"


def _validate_ai_payload(raw_reply: str) -> dict[str, Any]:
    parsed = extract_json_object(raw_reply)
    bp_raw = parsed.get("blueprint") if isinstance(parsed.get("blueprint"), dict) else parsed
    bp = sanitize_blueprint(bp_raw)
    if (
        not bp.get("elements")
        and bp.get("border_decoration", "none") == "none"
        and not isinstance(parsed.get("frame"), dict)
    ):
        raise ValueError("AI 返回的蓝图缺少有效的画框或水印元素，请尝试补充更具体的描述或更换视觉模型。")
    parsed["blueprint"] = bp
    return parsed


def _request_validated_payload(
    api_cfg: AiApiConfig,
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.2,
) -> dict[str, Any]:
    """Call the AI endpoint and run an error-aware repair retry if malformed/truncated JSON occurs."""
    raw_reply = _post_chat_completion(api_cfg, messages, max_tokens=16384, temperature=temperature, json_mode=True)
    try:
        return _validate_ai_payload(raw_reply)
    except ValueError as err:
        repair_messages = list(messages) + [
            {"role": "assistant", "content": raw_reply[:1600]},
            {
                "role": "user",
                "content": (
                    f"上一轮回复未能解析为完整有效的蓝图 JSON（原因：{err}）。\n"
                    "请直接输出修复后的完整合法 JSON：确保 `svg_code` 全部使用单引号、单行无换行且控制在 800 字符内，所有括号完整闭合。"
                ),
            },
        ]
        retry_reply = _post_chat_completion(api_cfg, repair_messages, max_tokens=16384, temperature=0.05, json_mode=True)
        return _validate_ai_payload(retry_reply)


def _system_prompt_for(api_cfg: AiApiConfig) -> str:
    if is_deepseek_model(api_cfg):
        return SYSTEM_PROMPT + "\n" + _DEEPSEEK_EXTRA_GUIDANCE
    return SYSTEM_PROMPT


def request_ai_watermark_iteration(
    api_cfg: AiApiConfig,
    user_instruction: str,
    *,
    reference_image_path: Path | None = None,
    current_preview_data_url: str | None = None,
    history: list[dict[str, str]] | None = None,
    current_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send reference image (+ magnified coordinate ruler for DeepSeek) + live preview to AI."""
    deepseek = is_deepseek_model(api_cfg)
    messages: list[dict[str, Any]] = [{"role": "system", "content": _system_prompt_for(api_cfg)}]

    for turn in (history or [])[-8:]:
        role = turn.get("role", "")
        text = turn.get("content", "")
        if role in ("user", "assistant") and text:
            messages.append({"role": role, "content": text})

    has_ref = reference_image_path is not None and reference_image_path.is_file()
    has_cur = bool(current_preview_data_url)
    ref_analysis: dict[str, Any] | None = None
    if has_ref and reference_image_path is not None:
        try:
            ref_analysis = analyze_reference_image(reference_image_path)
        except Exception:
            ref_analysis = None

    prompt_lines: list[str] = []
    if current_state and current_state.get("target_canvas"):
        tc = current_state["target_canvas"]
        prompt_lines.append(
            f"【当前目标画布比例】：{tc.get('width')}×{tc.get('height')}（{tc.get('aspect_label')}，"
            f"{'横图' if tc.get('orientation') == 'landscape' else ('竖图' if tc.get('orientation') == 'portrait' else '方图')}）。"
            "请确保所有色带高度、宽度与字号在该目标画幅上比例协调、文字不溢出。"
        )
    if ref_analysis is not None:
        prompt_lines.append(f"【本地视觉预分析测量数据（高可信度，请直接参考配色与比例）】：\n{ref_analysis['summary_text']}")

    if current_state and current_state.get("blueprint"):
        prompt_lines.append(
            "【当前画布最新蓝图 JSON（含用户手动微调，请在此基础上精准修改）】：\n"
            + json.dumps(current_state, ensure_ascii=False)
        )
    elif current_state and current_state.get("user_signature_text"):
        prompt_lines.append(f"【用户当前个人签名文案】：{current_state['user_signature_text']}")

    clean_instruction = (user_instruction or "").strip()
    if not clean_instruction and not has_ref:
        raise ValueError("请上传参考水印图片，或输入您想制作/微调的水印描述。")
    if not clean_instruction:
        clean_instruction = (
            "请像专业电视/平面设计师一样高保真复刻参考图中的水印与画框："
            "先在 analysis 中完整梳理版式、配色与全部文案清单，再用三段/双色渐变色带、精细矢量 svg 图标与完整文字层级严丝合缝地还原每一个视觉细节。"
        )

    attach_ruler_zoom = bool(deepseek and has_ref and not has_cur and ref_analysis is not None)
    if has_ref and has_cur:
        prompt_lines.append(
            "【附带图片说明】：第1张是【目标参考图】，第2张是【当前画布实际渲染效果图】。请逐项对照视觉差异，按用户要求精准改进！"
        )
    elif attach_ruler_zoom and ref_analysis is not None:
        y0, y1 = ref_analysis["focus_y_range"]
        prompt_lines.append(
            f"【附带图片说明】：第1张是【完整原始参考图】；第2张是【水印重点区 2× 放大 + 精确百分比坐标标尺图（X: 0~100%，Y: {int(round(y0))}%~{int(round(y1))}%）】。"
            "请结合第2张标尺图直接读出每个色块、徽标与文字的精准 x_pct / y_pct / w_pct / h_pct 坐标！"
        )
    elif has_ref:
        prompt_lines.append("【附带图片说明】：请仔细观察附带的参考图，完整复刻其色彩渐变、布局比例、图标与所有文字区块。")
    elif has_cur:
        prompt_lines.append("【附带图片说明】：附带图片为【当前画布实际渲染效果图】，请结合视觉现状按用户要求微调。")

    prompt_lines.append(f"【用户要求】：{clean_instruction}")

    if has_ref or has_cur:
        content_blocks: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(prompt_lines)}]
        if has_ref and reference_image_path is not None:
            content_blocks.append(
                {"type": "image_url", "image_url": {"url": encode_reference_image_data_url(reference_image_path)}}
            )
            if attach_ruler_zoom and ref_analysis is not None:
                try:
                    zoom_url = build_ruler_zoom_sheet_data_url(
                        reference_image_path,
                        focus_y_range=ref_analysis["focus_y_range"],
                    )
                    content_blocks.append({"type": "image_url", "image_url": {"url": zoom_url}})
                except Exception:
                    pass
        if has_cur and current_preview_data_url:
            content_blocks.append({"type": "image_url", "image_url": {"url": current_preview_data_url}})
        messages.append({"role": "user", "content": content_blocks})
    else:
        messages.append({"role": "user", "content": "\n\n".join(prompt_lines)})

    temp = 0.15 if deepseek else 0.2
    return _request_validated_payload(api_cfg, messages, temperature=temp)


def request_ai_visual_self_refinement(
    api_cfg: AiApiConfig,
    reference_image_path: Path,
    rendered_preview_data_url: str,
    draft_state: dict[str, Any],
    original_instruction: str = "",
) -> dict[str, Any]:
    """Pass-2 closed-loop visual self-critique with magnified coordinate-ruler sheets + deterministic defect audit."""
    deepseek = is_deepseek_model(api_cfg)
    ref_analysis: dict[str, Any] | None = None
    try:
        ref_analysis = analyze_reference_image(reference_image_path)
    except Exception:
        ref_analysis = None

    focus_y = ref_analysis["focus_y_range"] if ref_analysis is not None else (74.0, 100.0)
    audit_issues = audit_blueprint_issues(draft_state.get("blueprint"), draft_state.get("frame"))

    audit_block = ""
    if audit_issues:
        audit_block = (
            "\n【程序自动排版体检发现以下具体问题，本轮务必全部修复】：\n"
            + "\n".join(f"- {iss}" for iss in audit_issues)
            + "\n"
        )
    telemetry_block = ""
    if ref_analysis is not None:
        telemetry_block = f"\n【参考图真实采样数据】：\n{ref_analysis['summary_text']}\n"

    sheet_note = (
        "两张图均采用【上半全图 + 下半水印区 2× 放大坐标标尺】排版，请直接对比两张图下半放大标尺区的接缝、对齐、色彩与细节差异！"
        if deepseek
        else "第1张是用户上传的【原始参考图】；第2张是当前蓝图【实际渲染效果图】。"
    )

    critique_prompt = (
        "【自动视觉对比精修任务】\n"
        f"{sheet_note}\n"
        "请你作为苛刻的视觉设计总监，逐项对照图1与图2，彻底修复所有视觉差距：\n"
        "1. 形态与占比：核对 frame.enabled 与各色带在标尺上的起止 y_pct / h_pct / x_pct / w_pct，相邻色块严格严丝合缝。\n"
        "2. 缺失元素补全：核对参考图中的每一个细节——渐变高光、向右渐隐小栏目条、精细矢量 svg 徽标（非敷衍圆圈）、主/副/角标全部文字、右侧台标或红底时间栏，缺一不可。\n"
        "3. 对齐与防重叠：文字垂直居中精确落在所属色带中线；消除任何裁切、贴边或上下行重叠。\n"
        "4. 色彩与质感：用三段/双色渐变（fill / fill_mid / fill_end）、透明渐隐（fill_end_alpha）与文字投影逼近参考图真实质感。\n"
        f"{telemetry_block}{audit_block}\n"
        f"【用户原始需求】：{original_instruction or '高保真复刻参考图'}\n\n"
        "【当前待精修的初稿 JSON】：\n"
        + json.dumps(draft_state, ensure_ascii=False)
        + "\n\n请直接输出全面精修后的完整 JSON（仅输出 JSON）。"
    )

    if deepseek:
        try:
            img1_url = build_full_and_zoom_sheet_data_url(
                reference_image_path, focus_y_range=focus_y, label="REFERENCE"
            )
            img2_url = build_full_and_zoom_sheet_data_url(
                rendered_preview_data_url, focus_y_range=focus_y, label="CURRENT RENDER"
            )
        except Exception:
            img1_url = encode_reference_image_data_url(reference_image_path)
            img2_url = rendered_preview_data_url
    else:
        img1_url = encode_reference_image_data_url(reference_image_path)
        img2_url = rendered_preview_data_url

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _system_prompt_for(api_cfg)},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": critique_prompt},
                {"type": "image_url", "image_url": {"url": img1_url}},
                {"type": "image_url", "image_url": {"url": img2_url}},
            ],
        },
    ]
    temp = 0.10 if deepseek else 0.15
    return _request_validated_payload(api_cfg, messages, temperature=temp)
