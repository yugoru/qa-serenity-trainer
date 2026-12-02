"""Настройки приложения.

Настройки собираются из трёх слоёв (от нижнего к верхнему):

1. ``config/settings.default.json`` — дефолты, лежат в репозитории;
2. ``storage/settings.json`` — то, что пользователь поменял в UI
   (создаётся автоматически при первом сохранении);
3. переменные окружения / ``.env`` — секреты (API-ключи), пути и стартовый
   выбор LLM (``LLM_PROVIDER``, ``LLM_MODEL``, ``LLM_BASE_URL``). Переменные
   LLM задают значения по умолчанию: правки из UI (storage/settings.json)
   имеют приоритет над ними.

Важно: секреты никогда не сохраняются в settings.json и никогда
не отдаются наружу через API — только флаг «ключ задан / не задан».
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.app.core.constants import DEFAULT_SYSTEM_PROMPT

# ──────────────────────────────────────────────────────────────────────
# Редактируемые настройки (видны и меняются в UI)
# ──────────────────────────────────────────────────────────────────────


class LLMSettings(BaseModel):
    """Подключение к LLM: любой OpenAI-совместимый API.

    provider выбирает пресет (адрес + имя ключа в .env), см. LLM_PRESETS.
    base_url можно переопределить вручную для пресета «custom».
    """

    provider: Literal[
        "openai", "deepseek", "openrouter", "kimi", "ollama", "lmstudio", "custom", "fake"
    ] = "ollama"
    base_url: str | None = None
    model: str = "qwen2.5:7b-instruct"
    temperature: float = Field(0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(1024, ge=1, le=32000)
    timeout_seconds: float = Field(90.0, ge=1.0)
    max_retries: int = Field(2, ge=0, le=10)


class EmbeddingsSettings(BaseModel):
    """Модель эмбеддингов: локальная (sentence-transformers) или API."""

    provider: Literal["local", "api", "fake"] = "local"
    # Локальные модели: BAAI/bge-m3 (по умолчанию),
    # intfloat/multilingual-e5-small (лёгкая), all-MiniLM-L6-v2 (совсем лёгкая, en)
    model: str = "BAAI/bge-m3"
    # Для provider="api": любой OpenAI-совместимый endpoint эмбеддингов
    api_base_url: str = "https://api.openai.com/v1"
    api_model: str = "text-embedding-3-small"
    batch_size: int = Field(16, ge=1, le=256)
    normalize: bool = True

    @property
    def active_model(self) -> str:
        """Имя модели, которой реально считаются вектора."""
        if self.provider == "api":
            return self.api_model
        if self.provider == "fake":
            return "fake-hash-embedder"
        return self.model


class ChunkingSettings(BaseModel):
    """Параметры нарезки текста на чанки."""

    chunk_size: int = Field(700, ge=100, le=2000, description="Максимальный размер чанка, символов")
    chunk_overlap: int = Field(100, ge=0, le=400, description="Перекрытие чанков, символов")
    code_chunk_lines: int = Field(60, ge=10, le=400, description="Размер чанка кода, строк")
    code_overlap_lines: int = Field(10, ge=0, le=100, description="Перекрытие чанков кода, строк")
    # doc2query: при индексации LLM генерирует вопросы к каждому чанку,
    # и их вектора индексируются рядом — вопрос пользователя ближе
    # к «вопросу о тексте», чем к самому тексту. Требует работающего LLM
    # и удорожает индексацию (один LLM-вызов на чанк).
    generate_questions: bool = False
    questions_per_chunk: int = Field(2, ge=1, le=3)
    # Контекстное обогащение (contextual retrieval): LLM дописывает к чанку
    # 1–2 предложения о том, из какого документа и раздела он и о чём, —
    # и вектор считается по обогащённому тексту. Лечит «вырванность» чанка
    # из контекста («он», «эта функция» начинают находиться по смыслу).
    # Если включено вместе с generate_questions — контекст и вопросы
    # генерируются ОДНИМ LLM-вызовом на чанк.
    enrich_chunks: bool = False
    # Детектор противоречий: при индексации новые чанки сверяются
    # с ближайшими существующими из ДРУГИХ документов; подозрительные пары
    # проверяет LLM, конфликты подсвечиваются в результатах индексации.
    detect_conflicts: bool = False
    # Сводка коллекции: после индексации LLM обновляет обзорный чанк
    # «[Сводка] <коллекция>» — широкие вопросы находят его, а не случайный кусок.
    generate_summaries: bool = False


class RetrievalSettings(BaseModel):
    """Параметры поиска."""

    mode: Literal["vector", "bm25", "hybrid"] = "hybrid"
    top_k: int = Field(5, ge=1, le=20)
    score_threshold: float | None = Field(None, description="Отсечка по score (только vector)")
    rrf_k: int = Field(60, ge=1, description="Константа k в Reciprocal Rank Fusion")
    use_mmr: bool = False
    mmr_lambda: float = Field(0.5, ge=0.0, le=1.0)
    mmr_candidates: int = Field(20, ge=1, le=100, description="Сколько кандидатов брать для MMR")
    use_reranker: bool = False
    # Лёгкий многоязычный кросс-энкодер (~0.5 ГБ, быстрый на CPU).
    # Точнее, но тяжелее: BAAI/bge-reranker-v2-m3 (~2.3 ГБ, секунды на запрос)
    reranker_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    rerank_candidates: int = Field(20, ge=1, le=100, description="Сколько кандидатов реранкуем")


class ChatSettings(BaseModel):
    """Поведение чата."""

    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    context_budget_chars: int = Field(
        8000, ge=500, le=100000, description="Бюджет контекста для фрагментов, символов"
    )
    history_max_messages: int = Field(10, ge=0, le=50)
    # Семантический кэш: повторный (по смыслу) вопрос отвечается мгновенно
    # из сохранённого ответа. Кэш очищается при любом изменении индекса.
    use_semantic_cache: bool = False
    cache_threshold: float = Field(
        0.97, ge=0.5, le=1.0,
        description="Порог близости вопросов для попадания в кэш",
    )


class OCRSettings(BaseModel):
    """Распознавание текста на сканах и изображениях."""

    engine: Literal["easyocr", "rapidocr"] = "easyocr"
    languages: list[str] = ["ru", "en"]


class AppConfig(BaseModel):
    """Все редактируемые настройки одним объектом.

    Именно этот объект сохраняется в storage/settings.json
    и экспортируется/импортируется как «профиль настроек».
    """

    llm: LLMSettings = LLMSettings()
    embeddings: EmbeddingsSettings = EmbeddingsSettings()
    chunking: ChunkingSettings = ChunkingSettings()
    retrieval: RetrievalSettings = RetrievalSettings()
    chat: ChatSettings = ChatSettings()
    ocr: OCRSettings = OCRSettings()


# ──────────────────────────────────────────────────────────────────────
# Секреты и пути (только из окружения / .env)
# ──────────────────────────────────────────────────────────────────────


class Secrets(BaseSettings):
    """API-ключи. Читаются из переменных окружения и файла .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    openai_api_key: str = ""
    deepseek_api_key: str = ""
    openrouter_api_key: str = ""
    kimi_api_key: str = ""
    custom_llm_api_key: str = ""
    embeddings_api_key: str = ""

    # Переопределение адресов локальных провайдеров
    # (в Docker: OLLAMA_BASE_URL=http://ollama:11434/v1)
    ollama_base_url: str = ""
    lmstudio_base_url: str = ""


class AppPaths(BaseSettings):
    """Пути к каталогам данных. Настраиваются через окружение."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    storage_dir: Path = Path("storage")
    documents_dir: Path = Path("documents")
    config_dir: Path = Path("config")
    # Каталог eval-наборов (*.yaml / *.csv). По умолчанию - пример Serenity;
    # для своего проекта укажите EVAL_DIR=/путь/к/своим/наборам
    eval_dir: Path = Path("eval")
    # Реестр генераторов (_registry.yml) и их промпты (*.md)
    generators_dir: Path = Path("generators")
    # Таблица цен моделей для подсчёта стоимости запросов
    prices_file: Path = Path("config/prices.yaml")

    def ensure_dirs(self) -> None:
        """Создать каталоги данных, если их ещё нет."""
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.documents_dir.mkdir(parents=True, exist_ok=True)


# ──────────────────────────────────────────────────────────────────────
# Пресеты LLM-провайдеров
# ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LLMPreset:
    """Готовые параметры подключения для известного провайдера."""

    title: str
    base_url: str | None       # None = пользователь задаёт сам (custom)
    secret_field: str | None   # имя поля в Secrets с API-ключом
    default_model: str
    needs_key: bool


LLM_PRESETS: dict[str, LLMPreset] = {
    "openai": LLMPreset(
        title="OpenAI",
        base_url="https://api.openai.com/v1",
        secret_field="openai_api_key",
        default_model="gpt-4o-mini",
        needs_key=True,
    ),
    "deepseek": LLMPreset(
        title="DeepSeek",
        base_url="https://api.deepseek.com/v1",
        secret_field="deepseek_api_key",
        default_model="deepseek-chat",
        needs_key=True,
    ),
    "openrouter": LLMPreset(
        title="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        secret_field="openrouter_api_key",
        default_model="deepseek/deepseek-chat",
        needs_key=True,
    ),
    "kimi": LLMPreset(
        title="Kimi (Moonshot AI)",
        # Международный endpoint; для platform.moonshot.cn задайте
        # base_url https://api.moonshot.cn/v1 вручную в Настройках → LLM
        base_url="https://api.moonshot.ai/v1",
        secret_field="kimi_api_key",
        default_model="kimi-latest",
        needs_key=True,
    ),
    "ollama": LLMPreset(
        title="Ollama (локально, без ключа)",
        base_url="http://localhost:11434/v1",
        secret_field=None,
        default_model="qwen2.5:7b-instruct",
        needs_key=False,
    ),
    "lmstudio": LLMPreset(
        title="LM Studio (локально, без ключа)",
        base_url="http://localhost:1234/v1",
        secret_field=None,
        default_model="local-model",
        needs_key=False,
    ),
    "custom": LLMPreset(
        title="Custom / корпоративный прокси",
        base_url=None,
        secret_field="custom_llm_api_key",
        default_model="",
        needs_key=False,  # ключ опционален: у корпоративных прокси бывает по-разному
    ),
    "fake": LLMPreset(
        title="Fake (для тестов)",
        base_url=None,
        secret_field=None,
        default_model="fake",
        needs_key=False,
    ),
}


def resolve_llm_connection(config: LLMSettings, secrets: Secrets) -> tuple[str, str]:
    """Вернуть (base_url, api_key) для текущих настроек LLM.

    Порядок: явный base_url из настроек → переопределение из окружения
    (для ollama/lmstudio в Docker) → адрес из пресета.
    """
    preset = LLM_PRESETS[config.provider]

    base_url = config.base_url or ""
    if not base_url and config.provider == "ollama" and secrets.ollama_base_url:
        base_url = secrets.ollama_base_url
    if not base_url and config.provider == "lmstudio" and secrets.lmstudio_base_url:
        base_url = secrets.lmstudio_base_url
    if not base_url:
        base_url = preset.base_url or ""

    api_key = ""
    if preset.secret_field:
        api_key = getattr(secrets, preset.secret_field, "")

    return base_url, api_key


# ──────────────────────────────────────────────────────────────────────
# Загрузка/сохранение конфигурации и «отпечаток» индекса
# ──────────────────────────────────────────────────────────────────────


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Рекурсивно наложить override на base (не изменяя аргументы)."""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def env_overrides(environ: dict[str, str] | None = None) -> dict[str, Any]:
    """Стартовый выбор LLM и эмбеддингов из окружения (.env).

    LLM_PROVIDER / LLM_MODEL / LLM_BASE_URL выбирают провайдера без захода
    в UI - удобно для docker compose и CI. EMBEDDINGS_PROVIDER /
    EMBEDDINGS_MODEL - то же для эмбеддингов (fake - для тестов без сети).
    """
    env = os.environ if environ is None else environ
    llm: dict[str, Any] = {}
    provider = env.get("LLM_PROVIDER", "").strip().lower()
    if provider:
        if provider not in LLM_PRESETS:
            raise ValueError(
                f"LLM_PROVIDER={provider}: неизвестный провайдер. "
                f"Допустимо: {', '.join(LLM_PRESETS)}"
            )
        llm["provider"] = provider
        llm["model"] = LLM_PRESETS[provider].default_model
    if env.get("LLM_MODEL", "").strip():
        llm["model"] = env["LLM_MODEL"].strip()
    if env.get("LLM_BASE_URL", "").strip():
        llm["base_url"] = env["LLM_BASE_URL"].strip()
    embeddings: dict[str, Any] = {}
    if env.get("EMBEDDINGS_PROVIDER", "").strip():
        embeddings["provider"] = env["EMBEDDINGS_PROVIDER"].strip().lower()
    if env.get("EMBEDDINGS_MODEL", "").strip():
        embeddings["model"] = env["EMBEDDINGS_MODEL"].strip()
    result: dict[str, Any] = {}
    if llm:
        result["llm"] = llm
    if embeddings:
        result["embeddings"] = embeddings
    return result


def load_config(config_dir: Path, storage_dir: Path) -> AppConfig:
    """Собрать конфигурацию: дефолты из репозитория + окружение + правки из UI."""
    data: dict[str, Any] = {}

    default_path = config_dir / "settings.default.json"
    if default_path.exists():
        data = json.loads(default_path.read_text(encoding="utf-8"))
    data = deep_merge(data, env_overrides())

    user_path = storage_dir / "settings.json"
    if user_path.exists():
        data = deep_merge(data, json.loads(user_path.read_text(encoding="utf-8")))

    return AppConfig.model_validate(data)


def save_user_config(config: AppConfig, storage_dir: Path) -> None:
    """Сохранить настройки пользователя в storage/settings.json."""
    user_path = storage_dir / "settings.json"
    user_path.write_text(
        json.dumps(config.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def index_fingerprint(config: AppConfig) -> str:
    """«Отпечаток» параметров, от которых зависит индекс.

    Если отпечаток текущих настроек не совпадает с тем, что записан
    при последней индексации, — индекс устарел, и UI показывает баннер
    «Требуется переиндексация».
    """
    payload = {
        "chunk_size": config.chunking.chunk_size,
        "chunk_overlap": config.chunking.chunk_overlap,
        "generate_questions": config.chunking.generate_questions,
        "enrich_chunks": config.chunking.enrich_chunks,
        "embedding_provider": config.embeddings.provider,
        "embedding_model": config.embeddings.active_model,
    }
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
