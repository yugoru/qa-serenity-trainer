"""SettingsService — управление настройками и профилями.

Хранение описано в core/settings.py (дефолты + правки пользователя + .env).
Здесь — работа с настройками во время жизни приложения:
- чтение и частичное обновление (из UI);
- экспорт/импорт профиля одним JSON;
- вычисление «индекс устарел»: параметры, влияющие на индекс,
  изменились после последней индексации.
"""

from __future__ import annotations

from typing import Any

from loguru import logger

from backend.app.core.constants import DEFAULT_SYSTEM_PROMPT
from backend.app.core.errors import AppError
from backend.app.core.providers import connect, provider_table
from backend.app.core.settings import (
    AppConfig,
    AppPaths,
    Secrets,
    deep_merge,
    index_fingerprint,
    llm_env,
    load_config,
    save_user_config,
)
from backend.app.models.db import Database


class SettingsService:
    def __init__(self, paths: AppPaths, secrets: Secrets, db: Database):
        self.paths = paths
        self.secrets = secrets
        self.db = db
        self._config = load_config(paths.config_dir, paths.storage_dir)

    @property
    def config(self) -> AppConfig:
        return self._config

    # ── обновление ───────────────────────────────────────────────────

    def update(self, partial: dict[str, Any]) -> AppConfig:
        """Частичное обновление: присылают только изменённые секции."""
        merged = deep_merge(self._config.model_dump(mode="json"), partial)
        try:
            new_config = AppConfig.model_validate(merged)
        except Exception as exc:
            raise AppError(
                f"Некорректные настройки: {exc}",
                hint="Проверьте значения — допустимые диапазоны видны в подсказках полей.",
            ) from exc
        self._config = new_config
        save_user_config(new_config, self.paths.storage_dir)
        logger.info("Настройки обновлены: {}", list(partial.keys()))
        return new_config

    def import_profile(self, data: dict[str, Any]) -> AppConfig:
        """Импорт профиля целиком (экспортированный ранее JSON)."""
        try:
            new_config = AppConfig.model_validate(data)
        except Exception as exc:
            raise AppError(
                f"Файл профиля не подошёл: {exc}",
                hint="Импортируйте JSON, выгруженный кнопкой «Экспорт профиля».",
            ) from exc
        self._config = new_config
        save_user_config(new_config, self.paths.storage_dir)
        return new_config

    def export_profile(self) -> dict[str, Any]:
        """Экспорт профиля (без секретов — их в конфиге и нет)."""
        return self._config.model_dump(mode="json")

    # ── статус индекса ───────────────────────────────────────────────

    def index_stale(self) -> tuple[bool, str | None]:
        """Устарел ли индекс относительно текущих настроек."""
        current = index_fingerprint(self._config)
        stored = self.db.state_get("index_fingerprint")
        if stored is None:
            if self.db.counts()["documents"] > 0:
                return True, "Документы загружены, но ещё не проиндексированы."
            return False, None
        if stored != current:
            return True, (
                "Параметры индексации изменились (chunk_size, overlap или модель "
                "эмбеддингов). Найденные чанки могут не соответствовать настройкам."
            )
        return False, None

    # ── справка для UI ───────────────────────────────────────────────

    def llm_presets_for_ui(self) -> list[dict[str, Any]]:
        """Провайдеры из реестра + задан ли ключ и все ли настройки на месте."""
        env = llm_env(self.secrets)
        result = []
        for row in provider_table():
            if row["id"] == "fake":
                continue  # служебный провайдер, в UI не показываем
            connection = connect(row["id"], {k: v for k, v in env.items()
                                             if k not in ("LLM_MODEL", "LLM_BASE_URL")})
            result.append(
                {
                    **row,
                    "base_url": connection.base_url,
                    "default_model": connection.model,
                    "key_env_var": row["key_env"] or None,
                    "key_set": bool(connection.api_key),
                    "missing": connection.missing,
                }
            )
        return result

    @staticmethod
    def default_system_prompt() -> str:
        return DEFAULT_SYSTEM_PROMPT
