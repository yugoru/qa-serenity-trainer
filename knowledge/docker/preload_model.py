"""Предзагрузка модели эмбеддингов при старте контейнера.

Зачем: модель скачивается один раз, а не при первом запросе.
Модель скачивается в кэш HuggingFace (volume hf-cache) при ПЕРВОМ запуске
контейнера; все последующие старты используют кэш и стартуют мгновенно.

Если сети нет, а кэш уже наполнен — всё работает офлайн.
Если сети нет и кэша нет — приложение всё равно стартует (принцип
«старт без ключей и сети»), но локальные эмбеддинги будут недоступны
до появления сети.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.core.settings import AppPaths, load_config  # noqa: E402


def main() -> None:
    paths = AppPaths()
    config = load_config(paths.config_dir, paths.storage_dir)
    if config.embeddings.provider != "local":
        print(f"Предзагрузка не нужна: провайдер эмбеддингов «{config.embeddings.provider}»")
        return

    model_name = config.embeddings.model
    print(f"Проверяю кэш модели эмбеддингов: {model_name} ...")
    try:
        from sentence_transformers import SentenceTransformer

        SentenceTransformer(model_name)  # скачает при первом запуске, дальше — кэш
        print("Модель эмбеддингов готова ✅")
    except Exception as exc:  # нет сети и кэша — не блокируем старт приложения
        print(f"⚠️ Не удалось подготовить модель ({exc}). "
              "Приложение стартует, но локальные эмбеддинги недоступны, "
              "пока модель не скачается.")


if __name__ == "__main__":
    main()
