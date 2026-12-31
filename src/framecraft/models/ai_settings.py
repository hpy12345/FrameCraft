"""User AI API provider configuration with atomic local persistence (stored separately from presets)."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from framecraft.paths import get_ai_config_path

# (Provider label, key, default_base_url, default_vision_model, hint)
AI_PROVIDER_PRESETS: list[tuple[str, str, str, str, str]] = [
    (
        "DeepSeek (deepseek-flash)",
        "deepseek",
        "https://api.deepseek.com",
        "deepseek-flash",
        "DeepSeek 官方多模态视觉接口（支持参考图复刻）",
    ),
    (
        "OpenAI (GPT-4o / GPT-4.1)",
        "openai",
        "https://api.openai.com/v1",
        "gpt-4o",
        "支持原生图像视觉理解，推荐使用 gpt-4o 或 gpt-4.1",
    ),
    (
        "Google Gemini (OpenAI 兼容)",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-2.5-flash",
        "使用 Gemini API Key，推荐 gemini-2.5-flash 或 gemini-2.5-pro",
    ),
    (
        "阿里云百炼 (Qwen-VL)",
        "dashscope",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "qwen2.5-vl-72b-instruct",
        "国内直连，推荐 qwen2.5-vl-72b-instruct 或 qwen-vl-max",
    ),
    (
        "智谱 AI (GLM-4V)",
        "zhipu",
        "https://open.bigmodel.cn/api/paas/v4",
        "glm-4v-plus",
        "国内直连，推荐 glm-4v-plus 或 glm-4.5v",
    ),
    (
        "硅基流动 (SiliconFlow)",
        "siliconflow",
        "https://api.siliconflow.cn/v1",
        "Qwen/Qwen2.5-VL-72B-Instruct",
        "国内直连，支持多款开源视觉大模型",
    ),
    (
        "OpenRouter (多模型聚合)",
        "openrouter",
        "https://openrouter.ai/api/v1",
        "google/gemini-2.5-flash",
        "聚合 GPT-4o / Claude / Gemini 视觉模型",
    ),
    (
        "自定义 OpenAI 兼容接口",
        "custom",
        "",
        "",
        "填写任意兼容 /chat/completions 的中转站或本地视觉模型地址",
    ),
]


@dataclass
class AiApiConfig:
    provider: str = "dashscope"
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key: str = ""
    model: str = "qwen2.5-vl-72b-instruct"
    timeout_sec: int = 120

    def is_configured(self) -> bool:
        return bool(self.base_url.strip() and self.api_key.strip() and self.model.strip())

    def normalized_endpoint(self) -> str:
        url = self.base_url.strip().rstrip("/")
        if not url:
            return ""
        if url.endswith("/chat/completions"):
            return url
        return f"{url}/chat/completions"

    def save(self, path: Path | None = None) -> None:
        target = path or get_ai_config_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(asdict(self), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".ai_cfg_", suffix=".tmp", dir=str(target.parent))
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
    def load(cls, path: Path | None = None) -> "AiApiConfig":
        target = path or get_ai_config_path()
        if not target.is_file():
            return cls()
        try:
            raw: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            valid = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in raw.items() if k in valid})
        except Exception:
            return cls()
