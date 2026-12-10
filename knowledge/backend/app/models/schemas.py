"""Pydantic-схемы REST API.

Это контракт между backend и frontend: каждый ответ API описан здесь.
Если вы изучаете проект — начните с этого файла: по схемам видно,
какие данные ходят по системе.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# ──────────────────────────────────────────────────────────────────────
# Общее
# ──────────────────────────────────────────────────────────────────────


class ErrorBody(BaseModel):
    """Единый формат любой ошибки API."""

    error: str
    hint: str = ""


class UsageInfo(BaseModel):
    """Расход токенов и стоимость запроса к LLM."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int | None = None
    estimated: bool = False  # True, если провайдер не вернул usage и это оценка
    provider: str | None = None
    model: str | None = None
    # Стоимость по таблице цен (config/prices.yaml); None - модели нет в таблице
    cost_usd: float | None = None
    currency: str | None = None


# ──────────────────────────────────────────────────────────────────────
# Health
# ──────────────────────────────────────────────────────────────────────


class LLMStatus(BaseModel):
    provider: str
    base_url: str
    model: str
    key_required: bool
    key_set: bool


class EmbeddingsStatus(BaseModel):
    provider: str
    model: str


class IndexStatus(BaseModel):
    documents: int
    chunks: int
    stale: bool
    stale_reason: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app_version: str
    llm: LLMStatus
    embeddings: EmbeddingsStatus
    index: IndexStatus


# ──────────────────────────────────────────────────────────────────────
# Документы и коллекции
# ──────────────────────────────────────────────────────────────────────


class DocumentOut(BaseModel):
    id: str
    filename: str
    filetype: str
    source_type: str
    collection: str
    status: str
    error: str | None = None
    size_bytes: int
    num_pages: int | None = None
    ocr_used: bool = False
    chunk_count: int = 0
    created_at: str
    indexed_at: str | None = None


class UploadResponse(BaseModel):
    """Результат загрузки: новые, обновлённые (тот же файл повторно) документы."""

    documents: list[DocumentOut]
    updated: list[str] = Field(default_factory=list, description="Имена перезагруженных файлов")
    errors: list[dict[str, str]] = Field(
        default_factory=list, description="Ошибки по файлам: {filename, error}"
    )


class CollectionOut(BaseModel):
    name: str
    documents: int
    chunks: int


class CreateCollectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)


# ──────────────────────────────────────────────────────────────────────
# Индексация
# ──────────────────────────────────────────────────────────────────────


class IndexRequest(BaseModel):
    doc_ids: list[str] | None = None  # None + all=True → всё
    all: bool = False
    force: bool = False  # полная переиндексация, без инкрементальности


class IndexTaskOut(BaseModel):
    task_id: str


class IndexFileProgress(BaseModel):
    doc_id: str
    filename: str
    status: str  # pending|parsing|ocr|chunking|embedding|done|error|skipped
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)


class IndexProgress(BaseModel):
    task_id: str
    status: Literal["pending", "running", "done", "error"]
    stage: str = ""
    percent: int = 0
    current_file: str | None = None
    files: list[IndexFileProgress] = Field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None


# ──────────────────────────────────────────────────────────────────────
# Поиск
# ──────────────────────────────────────────────────────────────────────


class SearchFilters(BaseModel):
    collection: str | None = None
    source_type: str | None = None
    doc_id: str | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    mode: Literal["vector", "bm25", "hybrid"] = "hybrid"
    top_k: int = Field(5, ge=1, le=20)
    threshold: float | None = None
    filters: SearchFilters = SearchFilters()
    use_mmr: bool = False
    mmr_lambda: float = Field(0.5, ge=0.0, le=1.0)
    use_reranker: bool = False


class ChunkHit(BaseModel):
    """Один найденный чанк со всем, что нужно показать пользователю."""

    chunk_id: str
    doc_id: str
    filename: str
    source_path: str | None = None  # путь документа относительно каталога загрузки
    collection: str
    source_type: str
    page: int | None = None
    heading_path: str | None = None
    issue_key: str | None = None
    path: str | None = None
    text: str
    score: float
    rank: int
    pre_rerank_rank: int | None = None  # позиция до реранка (для «до/после» в UI)


class SearchResponse(BaseModel):
    results: list[ChunkHit]
    trace_id: str
    timings_ms: dict[str, float] = Field(default_factory=dict)


# ──────────────────────────────────────────────────────────────────────
# Чат
# ──────────────────────────────────────────────────────────────────────


class AskRequest(BaseModel):
    question: str = Field(min_length=1)
    session_id: str = "default"
    stream: bool = True
    use_history: bool = False
    collection: str | None = None  # None = искать по всем коллекциям
    compare_no_rag: bool = False  # второй ответ той же модели без контекста
    no_rag: bool = False  # ответ ТОЛЬКО модели, без retrieval (запрос напрямую)
    overrides: dict[str, Any] | None = None  # точечные переопределения retrieval-настроек
    use_cache: bool | None = None  # семантический кэш; None = как в настройках


class Citation(BaseModel):
    """Маппинг ссылки [n] из ответа на конкретный чанк."""

    number: int
    chunk_id: str
    doc_id: str
    filename: str
    page: int | None = None
    heading_path: str | None = None
    text: str
    score: float


class AskResponse(BaseModel):
    answer: str
    answer_no_rag: str | None = None
    citations: list[Citation]
    trace_id: str
    usage: UsageInfo
    cached: bool = False  # ответ взят из семантического кэша
    # Ответ - ровно фраза отказа ("Ответ в документах не найден")
    refused: bool = False


# ──────────────────────────────────────────────────────────────────────
# Трейсы
# ──────────────────────────────────────────────────────────────────────


class TraceStage(BaseModel):
    name: str
    duration_ms: float
    detail: dict[str, Any] = Field(default_factory=dict)


class TraceOut(BaseModel):
    id: str
    kind: str  # ask | search | compare
    question: str | None = None
    rewritten_query: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    stages: list[TraceStage] = Field(default_factory=list)
    chunks: list[ChunkHit] = Field(default_factory=list)
    final_prompt: str | None = None
    answer: str | None = None
    usage: UsageInfo | None = None
    session_id: str | None = None
    created_at: str


class TraceListItem(BaseModel):
    id: str
    kind: str
    question: str | None = None
    created_at: str
    total_ms: float = 0


# ──────────────────────────────────────────────────────────────────────
# История
# ──────────────────────────────────────────────────────────────────────


class HistoryMessage(BaseModel):
    id: str
    session_id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[Citation] = Field(default_factory=list)
    trace_id: str | None = None
    created_at: str


# ──────────────────────────────────────────────────────────────────────
# Оценка качества (eval)
# ──────────────────────────────────────────────────────────────────────


class EvalCase(BaseModel):
    """Один вопрос из датасета оценки."""

    id: str
    question: str
    expected_keywords: list[str] = Field(default_factory=list)
    reference_answer: str | None = None
    must_refuse: bool = False


class EvalRunRequest(BaseModel):
    dataset: str | None = None  # имя набора из каталога EVAL_DIR (по умолчанию eval/)
    cases: list[EvalCase] | None = None  # либо кейсы напрямую (загруженный файл)
    dataset_name: str | None = None  # имя для загруженного датасета
    collection: str | None = None
    repeat: int = Field(1, ge=1, le=50)  # сколько раз задать каждый вопрос


class EvalRunItem(BaseModel):
    """Один запуск вопроса внутри прогона с repeat > 1."""

    trace_id: str | None = None
    passed: bool = False
    answer: str = ""
    chunk_ids: list[str] = Field(default_factory=list)


class EvalRowResult(BaseModel):
    case_id: str
    question: str
    answer: str
    retrieval_hit: bool | None = None  # None для must_refuse-кейсов
    keyword_coverage: float | None = None
    refused_correctly: bool | None = None  # None для обычных кейсов
    latency_ms: float = 0
    passed: bool = False
    trace_id: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float | None = None
    # только при repeat > 1
    repeat: int | None = None
    pass_rate: float | None = None
    distinct_chunk_sets: int | None = None
    runs: list[EvalRunItem] | None = None


class EvalSummary(BaseModel):
    total: int
    retrieval_hit_rate: float | None = None
    keyword_coverage_avg: float | None = None
    refusal_accuracy: float | None = None
    passed_rate: float = 0
    avg_latency_ms: float = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_cost_usd: float | None = None
    avg_cost_usd: float | None = None
    cost_complete: bool = True


class EvalReport(BaseModel):
    run_id: str
    dataset_name: str
    created_at: str
    settings: dict[str, Any] = Field(default_factory=dict)
    summary: EvalSummary
    rows: list[EvalRowResult]


class EvalReportListItem(BaseModel):
    run_id: str
    dataset_name: str
    created_at: str
    summary: EvalSummary


# ──────────────────────────────────────────────────────────────────────
# Статистика
# ──────────────────────────────────────────────────────────────────────


class StatsResponse(BaseModel):
    documents: int
    pages: int
    chunks: int
    collections: int
    db_size_bytes: int
    questions_asked: int
    searches: int
    avg_search_ms: float | None = None
    avg_answer_ms: float | None = None
    recent_traces: list[TraceListItem] = Field(default_factory=list)


# ──────────────────────────────────────────────────────────────────────
# Настройки
# ──────────────────────────────────────────────────────────────────────


class LLMProviderPresetOut(BaseModel):
    """Описание пресета провайдера для UI."""

    id: str
    title: str
    base_url: str | None
    default_model: str
    needs_key: bool
    key_env_var: str | None = None
    key_set: bool = False


class SettingsOut(BaseModel):
    """Текущие настройки (без секретов) + сервисная информация для UI."""

    config: dict[str, Any]
    llm_presets: list[LLMProviderPresetOut]
    index_stale: bool
    index_stale_reason: str | None = None
    default_system_prompt: str


class SettingsUpdate(BaseModel):
    """Частичное обновление настроек: присылают только изменённые секции."""

    config: dict[str, Any]


class OllamaModelsResponse(BaseModel):
    models: list[str]
    error: str | None = None
    hint: str | None = None
