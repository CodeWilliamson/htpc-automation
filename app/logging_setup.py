from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
LOG_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-8s [%(name)s] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def get_log_dir() -> Path:
    """Return the configured log directory, creating it if needed."""
    configured = os.environ.get("HTPC_LOG_DIR")
    log_dir = Path(configured).expanduser() if configured else APP_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def configure_logging(level: int | None = None) -> logging.Logger:
    """Configure the application logger once and return it."""
    logger = logging.getLogger("htpc")
    if level is None:
        configured = os.environ.get("HTPC_LOG_LEVEL", "INFO").strip().upper()
        level = getattr(logging, configured, logging.INFO)
        if not isinstance(level, int):
            level = logging.INFO
    logger.setLevel(level)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)

    try:
        log_file = get_log_dir() / "htpc.log"
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except Exception as exc:
        logger.warning("file_logging.unavailable error=%s", exc)

    logger.propagate = False
    return logger
