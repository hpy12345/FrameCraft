"""User AI API provider configuration with OS-protected local credential storage (separate from presets)."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from framecraft.logging_setup import get_logger
from framecraft.paths import get_ai_config_path

logger = get_logger("framecraft.ai_settings")

_DPAPI_PREFIX = "dpapi:"

# (Provider label, key, default_base_url, default_vision_model, hint)
AI_PROVIDER_PRESETS: list[tuple[str, str, str, str, str]] = [
    (
        "DeepSeek (deepseek-flash)",
        "deepseek",
        "https://api.deepseek.com",
        "deepseek-flash",
        "已专项优化：自动视觉预分析 + 2×标尺放大图 + 排版自检精修（支持 deepseek-flash 等视觉模型）",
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


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _protect_secret(secret: str) -> str:
    """Encrypt API key with Windows DPAPI (current user scope); returns original on non-Windows."""
    if not secret or sys.platform != "win32":
        return secret
    try:
        raw = secret.encode("utf-8")
        in_blob = _DATA_BLOB(len(raw), ctypes.cast(ctypes.create_string_buffer(raw, len(raw)), ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        if crypt32.CryptProtectData(ctypes.byref(in_blob), "FrameCraftAIKey", None, None, None, 0x1, ctypes.byref(out_blob)):
            try:
                enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                return _DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")
            finally:
                kernel32.LocalFree(out_blob.pbData)
    except Exception as exc:
        logger.warning("DPAPI encryption unavailable, falling back to restricted file permissions: %s", exc)
    return secret


def _unprotect_secret(stored: str) -> str:
    """Decrypt DPAPI-protected API key; seamlessly accepts legacy plaintext keys."""
    if not stored:
        return ""
    if not stored.startswith(_DPAPI_PREFIX):
        return stored
    if sys.platform != "win32":
        logger.warning("DPAPI-protected API key cannot be decrypted on non-Windows platform.")
        return ""
    try:
        enc = base64.b64decode(stored[len(_DPAPI_PREFIX) :])
        in_blob = _DATA_BLOB(len(enc), ctypes.cast(ctypes.create_string_buffer(enc, len(enc)), ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        if crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)):
            try:
                return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8", errors="replace")
            finally:
                kernel32.LocalFree(out_blob.pbData)
    except Exception as exc:
        logger.warning("Failed to decrypt DPAPI API key: %s", exc)
    return ""


@dataclass
class AiApiConfig:
    provider: str = "deepseek"
    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    model: str = "deepseek-flash"
    timeout_sec: int = 120
    allow_photo_preview_upload: bool = False  # Explicit opt-in before sending user photo render to third-party AI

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
        payload = asdict(self)
        if payload.get("api_key"):
            payload["api_key"] = _protect_secret(str(payload["api_key"]))
        content = json.dumps(payload, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".ai_cfg_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            if sys.platform != "win32":
                try:
                    os.chmod(tmp_name, 0o600)
                except OSError:
                    pass
            os.replace(tmp_name, target)
            if sys.platform != "win32":
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass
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
            filtered = {k: v for k, v in raw.items() if k in valid}
            if "api_key" in filtered and isinstance(filtered["api_key"], str):
                filtered["api_key"] = _unprotect_secret(filtered["api_key"])
            return cls(**filtered)
        except Exception as exc:
            logger.warning("Failed to load AI config from %s: %s", target, exc)
            return cls()
