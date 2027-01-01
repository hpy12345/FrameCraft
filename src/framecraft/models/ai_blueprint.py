"""Declarative parametric watermark blueprint schema generated & refined by AI, yet 100% user-editable."""

from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from typing import Any

VALID_REGIONS = ("frame_top", "frame_bottom", "frame_left", "frame_right", "photo", "canvas")
VALID_ALIGNS = ("left", "center", "right")
VALID_FONT_STYLES = ("sans", "serif", "cjk", "serif_cjk", "calligraphy")
VALID_ELEMENT_TYPES = (
    "text",
    "rect",
    "line",
    "circle",
    "svg",
    "brand_logo",
    "signature_image",
    "palette",
    "barcode",
    "sprockets",
    "corner_brackets",
    "seal",
)

ELEMENT_TYPE_LABELS: dict[str, str] = {
    "text": "文字",
    "rect": "矩形/渐变条",
    "line": "分割线",
    "circle": "圆点/圆环",
    "svg": "矢量图标(SVG)",
    "brand_logo": "品牌图标",
    "signature_image": "签名图片",
    "palette": "自动色卡",
    "barcode": "条形码",
    "sprockets": "胶片齿孔",
    "corner_brackets": "取景角标",
    "seal": "朱砂印章",
}

REGION_LABELS: dict[str, str] = {
    "frame_top": "画框顶部",
    "frame_bottom": "画框底部",
    "frame_left": "画框左侧",
    "frame_right": "画框右侧",
    "photo": "照片画内",
    "canvas": "整张画布",
}

FONT_STYLE_LABELS: dict[str, str] = {
    "sans": "现代无衬线 (Montserrat)",
    "serif": "经典衬线 (Georgia)",
    "cjk": "现代中文黑体",
    "serif_cjk": "古典中文宋体",
    "calligraphy": "毛笔书法体",
}


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if f != f:  # NaN check
        return default
    return max(lo, min(hi, f))


_SAFE_SVG_TAGS: set[str] = {
    "svg",
    "g",
    "defs",
    "lineargradient",
    "radialgradient",
    "stop",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "path",
    "text",
    "tspan",
    "clippath",
    "mask",
    "title",
    "desc",
}
_EXTERNAL_URL_RE = re.compile(r"(?:https?:|file:|javascript:|data:)", re.IGNORECASE)
_CSS_URL_RE = re.compile(r"url\(\s*['\"]?([^)'\"\s]+)['\"]?\s*\)", re.IGNORECASE)
_BARE_AMP_RE = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)")


def sanitize_svg_code(svg_code: str) -> str:
    """Strictly whitelist inline SVG tags & attributes; strip scripts, event handlers, and external URLs."""
    raw = (svg_code or "").strip()
    if not raw or "<svg" not in raw.lower():
        return ""
    raw = _BARE_AMP_RE.sub("&amp;", raw[:12000])
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return ""

    def _local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()

    if _local_tag(root.tag) != "svg":
        return ""

    def _clean_elem(elem: ET.Element) -> ET.Element | None:
        ltag = _local_tag(elem.tag)
        if ltag not in _SAFE_SVG_TAGS:
            return None
        elem.tag = elem.tag.split("}", 1)[-1] if "}" in elem.tag else elem.tag

        clean_attrs: dict[str, str] = {}
        for k, v in list(elem.attrib.items()):
            lk = k.split("}", 1)[-1].lower() if "}" in k else k.lower()
            if lk.startswith("on") or lk in ("href", "xlink:href"):
                continue
            val_str = str(v)
            if _EXTERNAL_URL_RE.search(val_str):
                continue
            bad_url = False
            for m in _CSS_URL_RE.finditer(val_str):
                if not m.group(1).startswith("#"):
                    bad_url = True
                    break
            if bad_url:
                continue
            clean_key = k.split("}", 1)[-1] if "}" in k else k
            clean_attrs[clean_key] = val_str
        elem.attrib.clear()
        elem.attrib.update(clean_attrs)

        kept_children: list[ET.Element] = []
        for child in list(elem):
            cleaned = _clean_elem(child)
            if cleaned is not None:
                kept_children.append(cleaned)
        elem[:] = kept_children
        return elem

    cleaned_root = _clean_elem(root)
    if cleaned_root is None:
        return ""
    cleaned_root.attrib.setdefault("xmlns", "http://www.w3.org/2000/svg")
    return ET.tostring(cleaned_root, encoding="unicode")


def _clean_hex(val: Any, default: str = "#1A1A1A", allow_empty: bool = False) -> str:
    s = str(val or "").strip()
    if not s:
        return "" if allow_empty else default
    if s.lower() in ("none", "transparent"):
        return "" if allow_empty else default
    if not s.startswith("#"):
        s = "#" + s
    raw = s[1:]
    if len(raw) == 3 and all(c in "0123456789abcdefABCDEF" for c in raw):
        raw = "".join(c * 2 for c in raw)
    if len(raw) == 6 and all(c in "0123456789abcdefABCDEF" for c in raw):
        return "#" + raw.upper()
    return "" if allow_empty else default


def sanitize_element(raw: dict[str, Any], index: int = 0) -> dict[str, Any] | None:
    """Validate and normalize a single declarative blueprint element dict."""
    if not isinstance(raw, dict):
        return None
    el_type = str(raw.get("type", "")).strip().lower()
    if el_type not in VALID_ELEMENT_TYPES:
        return None

    region = str(raw.get("region", "frame_bottom")).strip().lower()
    if region not in VALID_REGIONS:
        region = "frame_bottom"

    name = str(raw.get("name", "")).strip() or f"{ELEMENT_TYPE_LABELS.get(el_type, el_type)} {index + 1}"
    base: dict[str, Any] = {
        "id": str(raw.get("id", f"el_{index + 1}")).strip() or f"el_{index + 1}",
        "name": name,
        "type": el_type,
        "enabled": bool(raw.get("enabled", True)),
        "region": region,
        "opacity": _clamp_float(raw.get("opacity", 1.0), 0.0, 1.0, 1.0),
    }

    if el_type == "text":
        align = str(raw.get("align", "center")).strip().lower()
        font_style = str(raw.get("font_style", "sans")).strip().lower()
        base.update(
            {
                "text": str(raw.get("text", "")),
                "x_pct": _clamp_float(raw.get("x_pct", 50.0), -20.0, 120.0, 50.0),
                "y_pct": _clamp_float(raw.get("y_pct", 50.0), -20.0, 120.0, 50.0),
                "max_w_pct": _clamp_float(raw.get("max_w_pct", 88.0), 5.0, 100.0, 88.0),
                "align": align if align in VALID_ALIGNS else "center",
                "font_style": font_style if font_style in VALID_FONT_STYLES else "sans",
                "bold": bool(raw.get("bold", False)),
                "italic": bool(raw.get("italic", False)),
                "vertical": bool(raw.get("vertical", False)),
                "size_pct": _clamp_float(raw.get("size_pct", 2.2), 0.5, 16.0, 2.2),
                "letter_spacing_pct": _clamp_float(raw.get("letter_spacing_pct", 104.0), 80.0, 220.0, 104.0),
                "color": _clean_hex(raw.get("color"), "#1A1A1A"),
                "shadow": bool(raw.get("shadow", False)),
                "bg_color": _clean_hex(raw.get("bg_color"), "", allow_empty=True),
                "bg_radius_pct": _clamp_float(raw.get("bg_radius_pct", 20.0), 0.0, 50.0, 20.0),
            }
        )
    elif el_type == "rect":
        grad_dir = str(raw.get("gradient_dir", "horizontal")).strip().lower()
        if grad_dir not in ("horizontal", "vertical", "diagonal"):
            grad_dir = "horizontal"
        base.update(
            {
                "x_pct": _clamp_float(raw.get("x_pct", 5.0), -10.0, 110.0, 5.0),
                "y_pct": _clamp_float(raw.get("y_pct", 25.0), -10.0, 110.0, 25.0),
                "w_pct": _clamp_float(raw.get("w_pct", 10.0), 0.2, 110.0, 10.0),
                "h_pct": _clamp_float(raw.get("h_pct", 50.0), 0.2, 110.0, 50.0),
                "fill": _clean_hex(raw.get("fill"), "", allow_empty=True),
                "fill_mid": _clean_hex(raw.get("fill_mid"), "", allow_empty=True),
                "fill_end": _clean_hex(raw.get("fill_end"), "", allow_empty=True),
                "fill_alpha": _clamp_float(raw.get("fill_alpha", 1.0), 0.0, 1.0, 1.0),
                "fill_mid_alpha": _clamp_float(raw.get("fill_mid_alpha", 1.0), 0.0, 1.0, 1.0),
                "fill_end_alpha": _clamp_float(raw.get("fill_end_alpha", 1.0), 0.0, 1.0, 1.0),
                "gradient_dir": grad_dir,
                "stroke": _clean_hex(raw.get("stroke"), "", allow_empty=True),
                "stroke_pct": _clamp_float(raw.get("stroke_pct", 0.25), 0.05, 3.0, 0.25),
                "radius_pct": _clamp_float(raw.get("radius_pct", 0.0), 0.0, 50.0, 0.0),
                "shadow": bool(raw.get("shadow", False)),
            }
        )
    elif el_type == "svg":
        svg_code = sanitize_svg_code(str(raw.get("svg_code", "")))
        if not svg_code:
            return None
        base.update(
            {
                "svg_code": svg_code[:12000],
                "x_pct": _clamp_float(raw.get("x_pct", 5.0), -10.0, 110.0, 5.0),
                "y_pct": _clamp_float(raw.get("y_pct", 50.0), -10.0, 110.0, 50.0),
                "w_pct": _clamp_float(raw.get("w_pct", 8.0), 0.5, 100.0, 8.0),
                "h_pct": _clamp_float(raw.get("h_pct", 8.0), 0.5, 100.0, 8.0),
                "keep_aspect": bool(raw.get("keep_aspect", True)),
                "color": _clean_hex(raw.get("color"), "", allow_empty=True),
                "shadow": bool(raw.get("shadow", False)),
            }
        )
    elif el_type == "line":
        base.update(
            {
                "x1_pct": _clamp_float(raw.get("x1_pct", 5.0), 0.0, 100.0, 5.0),
                "y1_pct": _clamp_float(raw.get("y1_pct", 50.0), 0.0, 100.0, 50.0),
                "x2_pct": _clamp_float(raw.get("x2_pct", 95.0), 0.0, 100.0, 95.0),
                "y2_pct": _clamp_float(raw.get("y2_pct", 50.0), 0.0, 100.0, 50.0),
                "color": _clean_hex(raw.get("color"), "#888888"),
                "width_pct": _clamp_float(raw.get("width_pct", 0.16), 0.05, 2.5, 0.16),
                "dashed": bool(raw.get("dashed", False)),
            }
        )
    elif el_type == "circle":
        base.update(
            {
                "x_pct": _clamp_float(raw.get("x_pct", 50.0), 0.0, 100.0, 50.0),
                "y_pct": _clamp_float(raw.get("y_pct", 50.0), 0.0, 100.0, 50.0),
                "r_pct": _clamp_float(raw.get("r_pct", 1.2), 0.15, 20.0, 1.2),
                "fill": _clean_hex(raw.get("fill"), "", allow_empty=True),
                "stroke": _clean_hex(raw.get("stroke"), "", allow_empty=True),
                "stroke_pct": _clamp_float(raw.get("stroke_pct", 0.18), 0.05, 2.0, 0.18),
            }
        )
    elif el_type == "brand_logo":
        align = str(raw.get("align", "center")).strip().lower()
        base.update(
            {
                "x_pct": _clamp_float(raw.get("x_pct", 50.0), 0.0, 100.0, 50.0),
                "y_pct": _clamp_float(raw.get("y_pct", 50.0), 0.0, 100.0, 50.0),
                "size_pct": _clamp_float(raw.get("size_pct", 2.6), 0.6, 12.0, 2.6),
                "align": align if align in VALID_ALIGNS else "center",
                "logo_choice": str(raw.get("logo_choice", "auto")).strip().lower() or "auto",
                "preserve_color": bool(raw.get("preserve_color", True)),
                "color": _clean_hex(raw.get("color"), "#1A1A1A"),
            }
        )
    elif el_type == "signature_image":
        align = str(raw.get("align", "center")).strip().lower()
        base.update(
            {
                "x_pct": _clamp_float(raw.get("x_pct", 50.0), 0.0, 100.0, 50.0),
                "y_pct": _clamp_float(raw.get("y_pct", 50.0), 0.0, 100.0, 50.0),
                "size_pct": _clamp_float(raw.get("size_pct", 3.0), 0.8, 12.0, 3.0),
                "align": align if align in VALID_ALIGNS else "center",
                "color": _clean_hex(raw.get("color"), "#1A1A1A"),
                "tint": bool(raw.get("tint", False)),
            }
        )
    elif el_type == "palette":
        align = str(raw.get("align", "left")).strip().lower()
        base.update(
            {
                "x_pct": _clamp_float(raw.get("x_pct", 5.0), 0.0, 100.0, 5.0),
                "y_pct": _clamp_float(raw.get("y_pct", 50.0), 0.0, 100.0, 50.0),
                "w_pct": _clamp_float(raw.get("w_pct", 44.0), 10.0, 95.0, 44.0),
                "h_pct": _clamp_float(raw.get("h_pct", 58.0), 15.0, 90.0, 58.0),
                "count": int(_clamp_float(raw.get("count", 5), 3, 7, 5)),
                "align": align if align in VALID_ALIGNS else "left",
                "show_hex": bool(raw.get("show_hex", True)),
                "card_style": bool(raw.get("card_style", True)),
            }
        )
    elif el_type == "barcode":
        base.update(
            {
                "x_pct": _clamp_float(raw.get("x_pct", 76.0), 0.0, 100.0, 76.0),
                "y_pct": _clamp_float(raw.get("y_pct", 50.0), 0.0, 100.0, 50.0),
                "w_pct": _clamp_float(raw.get("w_pct", 18.0), 5.0, 60.0, 18.0),
                "h_pct": _clamp_float(raw.get("h_pct", 42.0), 10.0, 85.0, 42.0),
                "seed": str(raw.get("seed", "FRAMECRAFT-AI")).strip() or "FRAMECRAFT-AI",
                "color": _clean_hex(raw.get("color"), "#1A1A1A"),
            }
        )
    elif el_type == "sprockets":
        base["region"] = "canvas"
        base.update(
            {
                "color": _clean_hex(raw.get("color"), "#242327"),
                "border_color": _clean_hex(raw.get("border_color"), "#55555E"),
            }
        )
    elif el_type == "corner_brackets":
        base["region"] = "canvas"
        base.update(
            {
                "color": _clean_hex(raw.get("color"), "#D4A359"),
                "length_pct": _clamp_float(raw.get("length_pct", 4.5), 1.5, 12.0, 4.5),
                "width_pct": _clamp_float(raw.get("width_pct", 0.22), 0.08, 1.0, 0.22),
            }
        )
    elif el_type == "seal":
        base.update(
            {
                "text": str(raw.get("text", "印记")).strip()[:4] or "印记",
                "x_pct": _clamp_float(raw.get("x_pct", 50.0), 0.0, 100.0, 50.0),
                "y_pct": _clamp_float(raw.get("y_pct", 78.0), 0.0, 100.0, 78.0),
                "size_pct": _clamp_float(raw.get("size_pct", 5.5), 2.0, 14.0, 5.5),
                "color": _clean_hex(raw.get("color"), "#B62B23"),
            }
        )

    return base


def sanitize_blueprint(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize an AI-generated watermark blueprint dict."""
    if not isinstance(raw, dict):
        return {
            "name": "AI 创意水印",
            "summary": "",
            "scale": 1.0,
            "offset_x_pct": 0.0,
            "offset_y_pct": 0.0,
            "border_decoration": "none",
            "decoration_color": "#C2B49A",
            "card_color": "#FAF7F0",
            "elements": [],
        }

    deco = str(raw.get("border_decoration", "none")).strip().lower()
    if deco not in ("none", "double_line", "postage_stamp", "ticket_card"):
        deco = "none"

    elements_out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    raw_els = raw.get("elements")
    if isinstance(raw_els, list):
        for idx, item in enumerate(raw_els[:48]):
            clean_el = sanitize_element(item, index=idx)
            if clean_el is not None:
                eid = clean_el["id"]
                if eid in seen_ids:
                    n = 2
                    while f"{eid}_{n}" in seen_ids:
                        n += 1
                    clean_el["id"] = f"{eid}_{n}"
                seen_ids.add(clean_el["id"])
                elements_out.append(clean_el)

    return {
        "name": str(raw.get("name", "AI 创意水印")).strip() or "AI 创意水印",
        "summary": str(raw.get("summary", "")).strip(),
        "scale": _clamp_float(raw.get("scale", 1.0), 0.4, 2.5, 1.0),
        "offset_x_pct": _clamp_float(raw.get("offset_x_pct", 0.0), -30.0, 30.0, 0.0),
        "offset_y_pct": _clamp_float(raw.get("offset_y_pct", 0.0), -30.0, 30.0, 0.0),
        "border_decoration": deco,
        "decoration_color": _clean_hex(raw.get("decoration_color"), "#C2B49A"),
        "card_color": _clean_hex(raw.get("card_color"), "#FAF7F0"),
        "elements": elements_out,
    }


def apply_ai_response_to_config(ai_payload: dict[str, Any], config) -> tuple[dict[str, Any], str]:
    """Apply a validated AI JSON response to AppConfig (frame + blueprint), returning (blueprint, summary)."""
    frame_patch = ai_payload.get("frame")
    if isinstance(frame_patch, dict):
        f = config.frame
        if "enabled" in frame_patch:
            f.enabled = bool(frame_patch["enabled"])
        style = str(frame_patch.get("style", "")).strip().lower()
        if style in ("solid", "blur"):
            f.style = style
        inner = str(frame_patch.get("inner_style", "")).strip().lower()
        if inner in ("none", "hairline", "shadow"):
            f.inner_style = inner
        if "color" in frame_patch:
            f.color = _clean_hex(frame_patch["color"], f.color)
        if "blur_radius" in frame_patch:
            f.blur_radius = _clamp_float(frame_patch["blur_radius"], 8.0, 80.0, f.blur_radius)
        if "blur_dim_pct" in frame_patch:
            f.blur_dim_pct = _clamp_float(frame_patch["blur_dim_pct"], -60.0, 40.0, f.blur_dim_pct)

        mode = str(frame_patch.get("mode", "")).strip().lower()
        if mode in ("adaptive", "polaroid", "custom"):
            f.mode = mode
        elif any(k in frame_patch for k in ("top_pct", "bottom_pct", "left_pct", "right_pct")):
            f.mode = "custom"
            f.custom_unit = "percent"

        if f.mode == "custom":
            f.custom_unit = "percent"
            if "top_pct" in frame_patch:
                f.custom_top = _clamp_float(frame_patch["top_pct"], 0.0, 45.0, f.custom_top)
            if "bottom_pct" in frame_patch:
                f.custom_bottom = _clamp_float(frame_patch["bottom_pct"], 0.0, 45.0, f.custom_bottom)
            if "left_pct" in frame_patch:
                f.custom_left = _clamp_float(frame_patch["left_pct"], 0.0, 45.0, f.custom_left)
            if "right_pct" in frame_patch:
                f.custom_right = _clamp_float(frame_patch["right_pct"], 0.0, 45.0, f.custom_right)
            f.lock_horizontal = abs(f.custom_left - f.custom_right) < 0.05
            f.lock_vertical = abs(f.custom_top - f.custom_bottom) < 0.05

    # Turn off standard legacy watermark layers when AI builds a complete blueprint (unless explicitly requested)
    if not bool(ai_payload.get("keep_standard_layers", False)):
        config.brand.enabled = False
        config.exif.enabled = False
        config.signature.enabled = False

    bp_raw = ai_payload.get("blueprint") if isinstance(ai_payload.get("blueprint"), dict) else ai_payload
    blueprint = sanitize_blueprint(bp_raw)
    if ai_payload.get("summary") and not blueprint.get("summary"):
        blueprint["summary"] = str(ai_payload["summary"]).strip()

    # Deterministic visibility guards so DeepSeek never leaves elements stranded in a 0px frame strip
    elements = blueprint.get("elements", [])
    if not config.frame.enabled:
        for el in elements:
            reg = el.get("region", "")
            if reg in ("frame_bottom", "frame_top", "frame_left", "frame_right"):
                el["region"] = "photo"
                if el.get("type") == "line":
                    for k in ("y1_pct", "y2_pct"):
                        v = float(el.get(k, 50.0))
                        el[k] = (86.0 + v * 0.13) if reg == "frame_bottom" else ((1.0 + v * 0.13) if reg == "frame_top" else v)
                elif "y_pct" in el:
                    v = float(el.get("y_pct", 50.0))
                    if reg == "frame_bottom":
                        el["y_pct"] = round(86.0 + v * 0.13, 2)
                        if "h_pct" in el:
                            el["h_pct"] = round(max(1.5, float(el["h_pct"]) * 0.14), 2)
                    elif reg == "frame_top":
                        el["y_pct"] = round(1.0 + v * 0.13, 2)
                        if "h_pct" in el:
                            el["h_pct"] = round(max(1.5, float(el["h_pct"]) * 0.14), 2)
    elif config.frame.mode == "custom" and config.frame.custom_unit == "percent":
        used_regions = {el.get("region") for el in elements if el.get("enabled", True)}
        if "frame_bottom" in used_regions and config.frame.custom_bottom < 2.0:
            config.frame.custom_bottom = 12.0
        if "frame_top" in used_regions and config.frame.custom_top < 2.0:
            config.frame.custom_top = 8.0
        if "frame_left" in used_regions and config.frame.custom_left < 2.0:
            config.frame.custom_left = 6.0
        if "frame_right" in used_regions and config.frame.custom_right < 2.0:
            config.frame.custom_right = 6.0

    config.theme.style = "ai_custom"
    config.theme.ai_blueprint = copy.deepcopy(blueprint)
    if blueprint.get("name"):
        config.theme.title = blueprint["name"]
    return blueprint, blueprint.get("summary") or f"已生成水印方案「{blueprint['name']}」（共 {len(blueprint['elements'])} 个可调元素）"


def _hex_luminance(hex_color: str) -> float | None:
    s = _clean_hex(hex_color, "", allow_empty=True)
    if len(s) != 7:
        return None
    r, g, b = int(s[1:3], 16) / 255.0, int(s[3:5], 16) / 255.0, int(s[5:7], 16) / 255.0

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_ratio(hex1: str, hex2: str) -> float | None:
    l1, l2 = _hex_luminance(hex1), _hex_luminance(hex2)
    if l1 is None or l2 is None:
        return None
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def audit_blueprint_issues(blueprint: dict[str, Any] | None, frame_info: dict[str, Any] | None = None) -> list[str]:
    """Deterministically detect concrete geometric, contrast, and region defects to feed into Pass-2 critique."""
    if not isinstance(blueprint, dict):
        return ["当前蓝图为空，请生成完整元素列表。"]
    elements = [el for el in blueprint.get("elements", []) if isinstance(el, dict) and el.get("enabled", True)]
    if not elements:
        return ["elements 为空，请补充完整的色带、图标与文字元素。"]

    issues: list[str] = []
    frame_enabled = bool((frame_info or {}).get("enabled", True))
    frame_color = str((frame_info or {}).get("color", "#F4F2ED") or "#F4F2ED")

    # 1. Check elements accidentally targeting zero-size frame regions
    if not frame_enabled:
        bad_reg = [el.get("name", el.get("id", "?")) for el in elements if el.get("region") in ("frame_top", "frame_bottom", "frame_left", "frame_right")]
        if bad_reg:
            issues.append(f"画框已关闭但元素 {bad_reg[:4]} 仍放在 frame_* 区域导致不可见，请改为 region='photo'。")

    # 2. Check text readability / contrast against underlying rect or frame background
    rects_by_region: dict[str, list[dict[str, Any]]] = {}
    texts_by_region: dict[str, list[dict[str, Any]]] = {}
    for idx, el in enumerate(elements):
        reg = str(el.get("region", "frame_bottom"))
        if el.get("type") == "rect" and el.get("fill"):
            rects_by_region.setdefault(reg, []).append({**el, "_z": idx})
        elif el.get("type") == "text":
            texts_by_region.setdefault(reg, []).append({**el, "_z": idx})

    for reg, t_list in texts_by_region.items():
        r_list = rects_by_region.get(reg, [])
        for t in t_list:
            tx = float(t.get("x_pct", 50.0))
            ty = float(t.get("y_pct", 50.0))
            if ty < 1.5 or ty > 98.8:
                issues.append(f"文字「{t.get('name', t.get('text', ''))[:12]}」的 y_pct={ty:.1f}% 过于贴近边缘，易被裁切。")
            # Find topmost covering rect behind this text
            bg_hex = ""
            if t.get("bg_color"):
                bg_hex = str(t["bg_color"])
            else:
                for r in reversed(r_list):
                    if r["_z"] > t["_z"]:
                        continue
                    rx, ry = float(r.get("x_pct", 0.0)), float(r.get("y_pct", 0.0))
                    rw, rh = float(r.get("w_pct", 0.0)), float(r.get("h_pct", 0.0))
                    if (rx - 2.0) <= tx <= (rx + rw + 2.0) and (ry - 0.5) <= ty <= (ry + rh + 0.5):
                        if float(r.get("fill_alpha", 1.0)) >= 0.45:
                            bg_hex = str(r.get("fill", ""))
                            break
                if not bg_hex and reg.startswith("frame_") and frame_enabled and (frame_info or {}).get("style", "solid") == "solid":
                    bg_hex = frame_color
            if bg_hex:
                cr = _contrast_ratio(str(t.get("color", "#1A1A1A")), bg_hex)
                if cr is not None and cr < 2.8:
                    issues.append(
                        f"文字「{t.get('name', '')[:12]}」(色 {t.get('color')}) 与背景 {bg_hex} 对比度过低 ({cr:.1f}:1)，请提高明暗对比。"
                    )

        # 3. Check vertical overlap between sibling text items in the same horizontal span
        for i in range(len(t_list)):
            for j in range(i + 1, len(t_list)):
                a, b = t_list[i], t_list[j]
                if a.get("vertical") or b.get("vertical"):
                    continue
                ya, yb = float(a.get("y_pct", 50.0)), float(b.get("y_pct", 50.0))
                sa, sb = float(a.get("size_pct", 2.0)), float(b.get("size_pct", 2.0))
                min_y_gap = (sa + sb) * (0.48 if reg == "photo" else 3.2)
                if abs(ya - yb) >= min_y_gap:
                    continue

                def _x_span(el: dict[str, Any]) -> tuple[float, float]:
                    x = float(el.get("x_pct", 50.0))
                    w = min(float(el.get("max_w_pct", 50.0)), max(8.0, len(str(el.get("text", ""))) * float(el.get("size_pct", 2.0)) * 0.72))
                    al = str(el.get("align", "center")).lower()
                    if al == "left":
                        return x, x + w
                    if al == "right":
                        return x - w, x
                    return x - w * 0.5, x + w * 0.5

                ax0, ax1 = _x_span(a)
                bx0, bx1 = _x_span(b)
                if min(ax1, bx1) - max(ax0, bx0) > 2.5:
                    issues.append(
                        f"文字「{a.get('name', '')[:10]}」(y={ya:.1f}%) 与「{b.get('name', '')[:10]}」(y={yb:.1f}%) 可能发生重叠，请拉开间距或错开水平区间。"
                    )
                    if len(issues) >= 8:
                        return issues[:8]

    return issues[:8]


def snapshot_config_for_ai(config, photo=None) -> dict[str, Any]:
    """Build a compact JSON snapshot of the user's current frame + AI blueprint + target photo geometry."""
    f = config.frame
    frame_info: dict[str, Any] = {
        "enabled": f.enabled,
        "style": f.style,
        "color": f.color,
        "inner_style": f.inner_style,
        "mode": f.mode,
    }
    if f.style == "blur":
        frame_info["blur_radius"] = f.blur_radius
        frame_info["blur_dim_pct"] = f.blur_dim_pct
    if f.mode == "custom" and f.custom_unit == "percent":
        frame_info["top_pct"] = f.custom_top
        frame_info["bottom_pct"] = f.custom_bottom
        frame_info["left_pct"] = f.custom_left
        frame_info["right_pct"] = f.custom_right

    bp = config.theme.ai_blueprint if config.theme.style == "ai_custom" else None
    snap: dict[str, Any] = {
        "frame": frame_info,
        "blueprint": sanitize_blueprint(bp) if isinstance(bp, dict) else None,
        "user_signature_text": config.signature.text,
    }
    if photo is not None and getattr(photo, "width", 0) > 0 and getattr(photo, "height", 0) > 0:
        w, h = int(photo.width), int(photo.height)
        orient = "landscape" if w > h * 1.05 else ("portrait" if h > w * 1.05 else "square")
        snap["target_canvas"] = {
            "width": w,
            "height": h,
            "aspect_label": getattr(photo, "aspect_label", f"{w}:{h}"),
            "orientation": orient,
        }
    return snap
