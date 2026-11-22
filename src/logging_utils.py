"""Centralized logging configuration for the local transcription utility."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

DEFAULT_LOG_DIR = Path("logs")
DEFAULT_LOG_FILE = "transcribe.log"


def setup_logging(verbose: bool = False, log_dir: Path = DEFAULT_LOG_DIR) -> logging.Logger:
    """Configure console and persistent file logging."""
    logger = logging.getLogger("transcribe")
    logger.setLevel(logging.DEBUG)

    if logger.handlers:
        return logger

    console_handler = logging.StreamHandler(stream=sys.stdout)
    console_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    if verbose:
        console_fmt = "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
    else:
        console_fmt = "%(asctime)s | %(levelname)-8s | %(message)s"
    console_handler.setFormatter(logging.Formatter(console_fmt, datefmt="%H:%M:%S"))
    logger.addHandler(console_handler)

    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_dir / DEFAULT_LOG_FILE, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_fmt = "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
        file_handler.setFormatter(logging.Formatter(file_fmt, datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(file_handler)
        logger.debug("=" * 70)
        logger.debug("New transcription run starting")
    except OSError as exc:
        logger.warning("Could not create log file in %s: %s", log_dir, exc)

    third_party_level = logging.DEBUG if verbose else logging.WARNING
    for noisy_logger in ("faster_whisper", "ctranslate2", "urllib3", "huggingface_hub"):
        logging.getLogger(noisy_logger).setLevel(third_party_level)

    return logger
