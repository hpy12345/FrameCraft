"""OpenAI-compatible Vision AI client optimized for DeepSeek-Flash with 2-pass visual self-refinement."""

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

from PIL import Image

from framecraft.models.ai_blueprint import sanitize_blueprint
from framecraft.models.ai_settings import AiApiConfig

SYSTEM_PROMPT = """你是「影框印记 (FrameCraft)」桌面摄影软件的顶级视觉设计师与矢量水印工程师。
你的任务是：精准观察用户上传的参考图（或文字要求），将其拆解为**高保真、完全参数化、可二次编辑**的画框与矢量水印蓝图 JSON。

你必须**仅输出一个合法的 JSON 对象**（禁止任何额外解释或注释），格式如下：
{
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
    "border_decoration": "none | double_line | postage_stamp | ticket_card",
    "decoration_color": "#C2B49A",
    "card_color": "#FAF7F0",
    "elements": [ ... ]
  }
}

### 第一步：精准判定水印形态（极重要！）
1. **画内叠加型**（参考图四周没有外扩白边/黑边，而是直接在照片底部、顶部或角落叠加画面元素，例如：电视新闻联播底部通栏、电影台词、直播界面、复古日期、角标水印）：
   - 必须设置 `"frame": {"enabled": false}`！
   - 所有元素放入 `"region": "photo"`！例如底部新闻通栏整体占照片底部约 10%~15% 高度（`y_pct` 在 `85~100` 区间），其中上浮小栏目条可在 `y_pct: 86, h_pct: 3.2`，主标题白条在 `y_pct: 89.2, h_pct: 5.8`，最底滚动信息条在 `y_pct: 95.0, h_pct: 5.0`，严丝合缝无空隙！
2. **外扩画框型**（参考图四周有明显的白边、黑边、黄框、毛玻璃框、拍立得宽底、胶片边、邮票/报纸/杂志白底）：
   - 设置 `"frame": {"enabled": true, "mode": "custom", "top_pct": ..., "bottom_pct": ..., "left_pct": ..., "right_pct": ...}`，元素放在 `"frame_top" / "frame_bottom" / "frame_left" / "frame_right"`。

### 第二步：高保真元素规范（elements 按由底到顶绘制顺序排列，最多 48 个）
所有元素通用字段：`id`、`name`（清晰中文名，方便用户在右侧逐项微调）、`type`、`enabled`（true）、`region`（`"photo" | "frame_bottom" | "frame_top" | "frame_left" | "frame_right" | "canvas"`）、`opacity`（0~1）。

1. `"rect"`（矩形 / 渐变色带 / 透明渐隐条 / 徽标底板）：
   - `x_pct`, `y_pct`（左上角百分比 0~100）, `w_pct`, `h_pct`（宽高百分比）
   - `fill`（起始色 `#RRGGBB`）, `fill_end`（渐变终点色 `#RRGGBB`，纯色可省略）
   - `fill_alpha`（起点不透明度 0~1，默认 1.0）, `fill_end_alpha`（终点不透明度 0~1，设为 `0.0` 可实现**向右/向下透明渐隐**！）
   - `gradient_dir`: `"horizontal" | "vertical" | "diagonal"`
   - `stroke`, `stroke_pct`, `radius_pct`
   - 示例：向右渐隐的深蓝栏目条 → `{"fill":"#0B3A8C","fill_end":"#061D4D","fill_alpha":0.95,"fill_end_alpha":0.0,"gradient_dir":"horizontal"}`；银白金属感标题条 → `{"fill":"#FFFFFF","fill_end":"#9EA9B8","gradient_dir":"horizontal"}`；深红渐变时间块 → `{"fill":"#C41820","fill_end":"#78080D","gradient_dir":"vertical"}`。
2. `"svg"`（自定义矢量图标 — 复刻复杂徽标/地球仪/台标/贴纸/图形的利器！）：
   - `svg_code`: 完整合法的单行精简 `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'>...</svg>`（**属性必须全部用单引号 `'...'`，严禁换行，长度控制在 1200 字符以内**，避免破坏 JSON 语法；支持 `<linearGradient>`, `<radialGradient>`, `<rect>`, `<circle>`, `<ellipse>`, `<path>`, `<polygon>`, `<line>` 等标准 Qt SVG 矢量元素，颜色鲜明有层次！）
   - `x_pct`, `y_pct`（左上角百分比）, `w_pct`, `h_pct`（宽高百分比）, `keep_aspect` (bool，默认 true), `color`（留空 `""` 保持 SVG 自身多色！）
   - **当参考图中有地球仪、电视台标、红蓝徽标、印记图形、相机简图等非纯文字元素时，务必用 `"svg"` 精细绘制，绝不要用单个圆圈敷衍！**
3. `"text"`（文字 / 标题 / 字幕 / 胶囊标签）：
   - `text`: 文案内容
   - `x_pct`, `y_pct`（垂直中心百分比，务必精确落在所属色带的 `rect.y_pct + rect.h_pct / 2`！）, `max_w_pct`, `align` (`"left" | "center" | "right"`)
   - `font_style`: `"cjk"`（中文黑体，新闻/现代标题首选）| `"serif_cjk"`（中文宋体）| `"calligraphy"`（毛笔行书）| `"sans"`（Montserrat 现代英文/数字）| `"serif"`（Georgia 衬线英文）
   - `bold` (bool), `italic` (bool), `vertical` (bool), `size_pct`（相对照片**短边**的字号百分比：新闻大标题约 3.2~4.2，栏目小标题约 2.1~2.6，底部滚动字幕/时间约 1.6~2.1，常规 EXIF 约 1.5~2.0）, `letter_spacing_pct`（中文建议 100~106，英文 108~120）, `color` (`#RRGGBB`)
   - `shadow` (bool，深色背景或叠图文字可开投影增清晰度)
   - `bg_color`（可选文字胶囊背景色 `#RRGGBB`）, `bg_radius_pct`（如 18）
4. `"line"`（分割线/高光细线）：`x1_pct`, `y1_pct`, `x2_pct`, `y2_pct`, `color`, `width_pct`, `dashed`
5. `"circle"`（圆点/光斑/圆环）：`x_pct`, `y_pct`, `r_pct`, `fill`, `stroke`, `stroke_pct`
6. `"brand_logo"`（相机品牌官方矢量标）：`x_pct`, `y_pct`, `size_pct`, `align`, `logo_choice` (`"auto"` 等), `preserve_color`, `color`
7. `"signature_image"`（用户签名图）：`x_pct`, `y_pct`, `size_pct`, `align`, `color`, `tint`
8. `"palette"`（自动吸色色卡）：`x_pct`, `y_pct`, `w_pct`, `h_pct`, `count`, `align`, `show_hex`, `card_style`
9. `"barcode"`（条形码）：`x_pct`, `y_pct`, `w_pct`, `h_pct`, `seed`, `color`
10. `"sprockets"`（35mm 齿孔，region `"canvas"`）
11. `"corner_brackets"`（外置取景角标，region `"canvas"`）
12. `"seal"`（中式朱砂印章）：`text`, `x_pct`, `y_pct`, `size_pct`, `color`

### 第三步：文案还原与动态占位符原则（极重要！）
- **严禁偷工减料！** 如果参考图是新闻联播、杂志封面、报纸头版、电影字幕、潮流海报等包含多处文字区域的设计，**必须完整复刻参考图的所有文字区块、层级、栏位、小角标与台标**（保留参考图原有风格的示范文案，用户会在右侧编辑器逐项改成自己的字），**绝对不要把整套复杂排版替换成光秃秃的一句 `{{signature}}`！**
- 仅在参考图明确对应「相机型号 / 镜头 / 光圈快门 ISO / 日期 / 摄影师署名」的位置时，使用动态占位符：`{{model}}`、`{{brand}}`、`{{lens}}`、`{{focal}}`、`{{aperture}}`、`{{shutter}}`、`{{iso}}`、`{{date}}`、`{{exif}}`、`{{exif_full}}`、`{{signature}}`。
- 仔细核对坐标与防重叠数学：左对齐文字的 `x_pct` 应留出左侧徽标/边缘的间距；上下双行堆叠文字的纵向中心间距 `|y1 - y2|` 必须 ≥ `(size_pct1 + size_pct2) * 0.75`，严禁上下两行文字重叠或粘连；相邻左右色块的上下边缘应精准对齐。
"""


def encode_pil_image_data_url(img: Image.Image, max_edge: int = 1024, quality: int = 86) -> str:
    """Encode an in-memory PIL image into a compact base64 JPEG data URL."""
    rgb = img.convert("RGB")
    if max(rgb.width, rgb.height) > max_edge:
        rgb.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def encode_reference_image_data_url(image_path: Path, max_edge: int = 1280) -> str:
    """Downscale & JPEG-encode a local reference image into a compact base64 data URL."""
    with Image.open(image_path) as img:
        return encode_pil_image_data_url(img, max_edge=max_edge, quality=88)


def _repair_common_json_glitches(text: str) -> str:
    """Repair common LLM JSON glitches: unescaped quotes inside svg_code & trailing commas."""
    # 1. Convert any unescaped double quotes inside `"svg_code": "<svg ...>...</svg>"` to single quotes
    def _fix_svg_field(m: re.Match[str]) -> str:
        prefix = m.group(1)
        svg_body = m.group(2)
        # Unescape already-escaped quotes first, then replace all double quotes with single quotes
        svg_clean = svg_body.replace('\\"', "'").replace('"', "'").replace("\r", " ").replace("\n", " ")
        return f'{prefix}"{svg_clean}"'

    repaired = re.sub(
        r'("svg_code"\s*:\s*)"(<svg\b.*?</svg>)"',
        _fix_svg_field,
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    # 2. Remove trailing commas before `}` or `]`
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

    # Walk the elements array tracking string/escape/brace depth to find the last complete element object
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

    # Determine how many open `{` remain outside the elements array (usually root + blueprint = 2)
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

    # Last resort: salvage completed elements if output was truncated near the tail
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
                "User-Agent": "FrameCraft-AI-Studio/4.0",
            },
        )
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=max(30, int(api_cfg.timeout_sec)), context=ctx) as resp:
            return resp.read().decode("utf-8", errors="replace")

    try:
        raw_resp = _send_once(max_tokens, json_mode)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:320]
        except Exception:
            pass
        # Graceful fallback for OpenAI-compatible gateways that reject response_format or >8192 max_tokens
        if exc.code in (400, 422) and (json_mode or max_tokens > 8192):
            try:
                raw_resp = _send_once(min(max_tokens, 8192), False)
            except urllib.error.HTTPError as exc2:
                err_body2 = ""
                try:
                    err_body2 = exc2.read().decode("utf-8", errors="replace")[:320]
                except Exception:
                    pass
                raise RuntimeError(f"AI 接口返回错误 HTTP {exc2.code}：{err_body2 or err_body}") from exc2
            except urllib.error.URLError as exc2:
                raise RuntimeError(f"无法连接到 AI 接口，请检查网络或代理设置：{exc2.reason}") from exc2
            except TimeoutError as exc2:
                raise RuntimeError("AI 接口请求超时，请稍后重试或切换更快的视觉模型。") from exc2
        else:
            if exc.code == 401:
                raise RuntimeError(f"API 鉴权失败 (HTTP 401)，请检查 API Key 是否正确。{err_body}") from exc
            if exc.code == 404:
                raise RuntimeError(f"接口地址或模型不存在 (HTTP 404)，请检查 Base URL 与模型名。{err_body}") from exc
            if exc.code == 429:
                raise RuntimeError(f"API 请求频率超限或余额不足 (HTTP 429)。{err_body}") from exc
            raise RuntimeError(f"AI 接口返回错误 HTTP {exc.code}：{err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接到 AI 接口，请检查网络或代理设置：{exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError("AI 接口请求超时，请稍后重试或切换更快的视觉模型。") from exc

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
    """Call the AI endpoint and auto-retry once if the first reply has malformed JSON."""
    raw_reply = _post_chat_completion(api_cfg, messages, max_tokens=16384, temperature=temperature, json_mode=True)
    try:
        return _validate_ai_payload(raw_reply)
    except ValueError:
        retry_reply = _post_chat_completion(api_cfg, messages, max_tokens=16384, temperature=0.1, json_mode=True)
        return _validate_ai_payload(retry_reply)


def request_ai_watermark_iteration(
    api_cfg: AiApiConfig,
    user_instruction: str,
    *,
    reference_image_path: Path | None = None,
    current_preview_data_url: str | None = None,
    history: list[dict[str, str]] | None = None,
    current_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send reference image + live rendered preview + multi-turn instruction to AI and return validated payload."""
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    for turn in (history or [])[-8:]:
        role = turn.get("role", "")
        text = turn.get("content", "")
        if role in ("user", "assistant") and text:
            messages.append({"role": role, "content": text})

    has_ref = reference_image_path is not None and reference_image_path.is_file()
    has_cur = bool(current_preview_data_url)

    prompt_lines: list[str] = []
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
            "请像专业电视/平面设计师一样高保真复刻图1参考图中的水印与画框："
            "准确判定是画内叠加还是外扩画框，用渐变色带(fill/fill_end/fill_end_alpha)、精细矢量svg图标与完整文字层级高度还原每一个视觉细节。"
        )

    if has_ref and has_cur:
        prompt_lines.append(
            "【附带图片说明】：第1张图片是【目标参考图】，第2张图片是【当前画布实际渲染效果图】。请对照两张图的视觉差异，按用户要求精准改进！"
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
        if has_cur and current_preview_data_url:
            content_blocks.append({"type": "image_url", "image_url": {"url": current_preview_data_url}})
        messages.append({"role": "user", "content": content_blocks})
    else:
        messages.append({"role": "user", "content": "\n\n".join(prompt_lines)})

    return _request_validated_payload(api_cfg, messages, temperature=0.2)


def request_ai_visual_self_refinement(
    api_cfg: AiApiConfig,
    reference_image_path: Path,
    rendered_preview_data_url: str,
    draft_state: dict[str, Any],
    original_instruction: str = "",
) -> dict[str, Any]:
    """Pass-2 closed-loop visual self-critique: show DeepSeek [Reference, Draft Render] side-by-side to fix flaws."""
    critique_prompt = (
        "【自动视觉对比精修任务】\n"
        "第1张图片是用户上传的【原始参考图】；第2张图片是你刚生成的蓝图在软件里【实际渲染出来的效果图】。\n"
        "请你作为苛刻的视觉设计总监，逐项对照第1张与第2张图片，找出并修复所有明显差距：\n"
        "1. 形态与占比：参考图是画内叠加(frame.enabled=false, region='photo')还是外扩画框？各色带高度与位置是否与参考图一致？\n"
        "2. 缺失元素补全：是否遗漏了参考图中的渐变光效、向右渐隐小栏目条、左侧矢量徽标(svg)、大标题、底部滚动字幕、右侧台标/角标或红底时间栏？\n"
        "3. 对齐与防重叠：有没有文字贴边/被裁切/上下两行文字重叠粘连（须满足 |y1 - y2| >= (size1 + size2) * 0.75）/左右色块接缝错位/字号偏小或偏大/对齐方向错误？\n"
        "4. 色彩与质感：主色调、渐变方向(horizontal/vertical)、透明渐隐(fill_end_alpha)、文字投影是否忠实还原参考图？\n\n"
        f"【用户原始需求】：{original_instruction or '高保真复刻参考图'}\n\n"
        "【当前待精修的初稿 JSON】：\n"
        + json.dumps(draft_state, ensure_ascii=False)
        + "\n\n请直接输出全面精修后的完整 JSON（仅输出 JSON）。"
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": critique_prompt},
                {"type": "image_url", "image_url": {"url": encode_reference_image_data_url(reference_image_path)}},
                {"type": "image_url", "image_url": {"url": rendered_preview_data_url}},
            ],
        },
    ]
    return _request_validated_payload(api_cfg, messages, temperature=0.15)
