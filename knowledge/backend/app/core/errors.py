"""Единый формат ошибок приложения.

Любая предсказуемая ошибка — это AppError с двумя полями:
- message: что случилось;
- hint: что сделать пользователю, на человеческом языке.

FastAPI-обработчик (см. main.py) превращает AppError в JSON
{"error": "...", "hint": "..."} — этот формат обещан в контракте API,
и frontend показывает оба поля.
"""


class AppError(Exception):
    """Ошибка, которую можно показать пользователю."""

    def __init__(self, message: str, hint: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.status_code = status_code


class NotFoundError(AppError):
    """Запрошенный объект не существует."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message, hint, status_code=404)


class EmbeddingModelMismatchError(AppError):
    """Индекс построен одной моделью эмбеддингов, а искать пытаются другой.

    Это учебный момент курса: вектора разных моделей живут в разных
    «системах координат» и несравнимы между собой.
    """

    def __init__(self, index_model: str, current_model: str):
        super().__init__(
            message=(
                f"Индекс построен моделью эмбеддингов «{index_model}», "
                f"а сейчас выбрана «{current_model}». "
                "Вектора разных моделей несовместимы."
            ),
            hint=(
                "Запустите переиндексацию (Документы → «Переиндексировать всё») "
                "или верните прежнюю модель в Настройках → Embeddings."
            ),
            status_code=409,
        )
