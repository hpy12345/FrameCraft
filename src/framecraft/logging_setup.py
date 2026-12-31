"""Centralized rotating file logging for FrameCraft (never logs API keys or secrets)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from framecraft.paths import get_user_data_dir

_CONFIGURED = False


def get_logger(name: str = "framecraft") -> logging.Logger:
    return logging.getLogger(name)


def setup_logging(log_dir: Path | None = None) -> logging.Logger:
    """Configure a single rotating file handler under user data dir (idempotent)."""
    global _CONFIGURED
    root_logger = logging.getLogger("framecraft")
    if _CONFIGURED:
        return root_logger
    root_logger.setLevel(logging.INFO)
    try:
        target_dir = log_dir or (get_user_data_dir() / "logs")
        target_dir.mkdir(parents=True, exist_ok=True)
        log_path = target_dir / "framecraft.log"
        handler = RotatingFileHandler(
            str(log_path),
            maxBytes=1_048_576,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root_logger.addHandler(handler)
        _CONFIGURED = True
    except OSError:
        # Never block app startup if log folder is unwritable
        pass
    return root_logger
