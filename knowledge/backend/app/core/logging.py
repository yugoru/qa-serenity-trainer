"""Настройка логирования через loguru.

Один читаемый формат для всего backend. Уровень задаётся переменной
окружения LOG_LEVEL (по умолчанию INFO).
"""

import os
import sys

from loguru import logger


def configure_logging() -> None:
    """Настроить loguru: единый формат, уровень из окружения."""
    logger.remove()
    logger.add(
        sys.stderr,
        level=os.getenv("LOG_LEVEL", "INFO"),
        format=(
            "<green>{time:HH:mm:ss.SSS}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan> - <level>{message}</level>"
        ),
    )
