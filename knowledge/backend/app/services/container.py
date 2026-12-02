"""ServiceContainer — сборка всех сервисов приложения.

Единственное место, где сервисы создаются и связываются между собой.
Никаких глобальных синглтонов: контейнер создаётся в lifespan FastAPI
(main.py) и кладётся в app.state; тесты собирают свой контейнер
с временными каталогами и фейками.

Если вы изучаете проект — этот файл показывает всю карту зависимостей.
"""

from __future__ import annotations

from backend.app.core.settings import AppPaths, Secrets
from backend.app.models.db import Database
from backend.app.services.chat import ChatService
from backend.app.services.chunking import ChunkService
from backend.app.services.documents import DocumentService
from backend.app.services.embeddings import EmbeddingService
from backend.app.services.eval import EvalService
from backend.app.services.fakes import FakeLLM
from backend.app.services.generators import GeneratorService
from backend.app.services.history import HistoryService
from backend.app.services.ingestion import IngestionService
from backend.app.services.lexical import LexicalIndex
from backend.app.services.llm import LLMService
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.otel import build_exporter
from backend.app.services.pricing import PriceTable
from backend.app.services.rerank import RerankService
from backend.app.services.search import SearchService
from backend.app.services.semantic_cache import SemanticCache
from backend.app.services.settings_service import SettingsService
from backend.app.services.stats import StatsService
from backend.app.services.trace import TraceService
from backend.app.services.vector_store import VectorStore


class _IndexChangeNotifier:
    """Рассылает «индекс изменился» всем, кому это важно."""

    def __init__(self, *targets):
        self.targets = targets

    def mark_dirty(self) -> None:
        for target in self.targets:
            target.mark_dirty()


class ServiceContainer:
    def __init__(self, paths: AppPaths | None = None, secrets: Secrets | None = None):
        self.paths = paths or AppPaths()
        self.paths.ensure_dirs()
        self.secrets = secrets or Secrets()

        # ── хранилища ────────────────────────────────────────────────
        self.db = Database(self.paths.storage_dir / "app.db")
        self.vector_store = VectorStore(self.paths.storage_dir / "chroma")

        # Если приложение перезапустили посреди индексации — вернуть
        # зависшие документы в понятное состояние
        stuck = self.db.reset_stuck_documents()
        if stuck:
            from loguru import logger
            logger.warning("Сброшено документов, зависших в индексации: {}", stuck)

        # ── настройки ────────────────────────────────────────────────
        self.settings = SettingsService(self.paths, self.secrets, self.db)

        # ── кэши тяжёлых объектов (модели пересоздаются при смене настроек) ──
        self._embedder_cache: dict[str, EmbeddingService] = {}
        self._llm_cache: dict[str, LLMService | FakeLLM] = {}
        self._reranker_cache: dict[str, RerankService] = {}

        # ── конвейер ─────────────────────────────────────────────────
        self.registry = LoaderRegistry()
        self.chunker = ChunkService()
        self.lexical = LexicalIndex(self.db)
        self.semantic_cache = SemanticCache(self.paths.storage_dir / "qa_cache")
        # При любом изменении индекса: перестроить BM25 и сбросить кэш ответов
        index_change = _IndexChangeNotifier(self.lexical, self.semantic_cache)
        self.documents = DocumentService(
            self.db, self.vector_store, self.paths, self.registry,
            on_index_change=index_change.mark_dirty,
        )
        self.ingestion = IngestionService(
            db=self.db,
            vector_store=self.vector_store,
            chunker=self.chunker,
            registry=self.registry,
            get_config=lambda: self.settings.config,
            get_embedder=self.get_embedder,
            lexical=index_change,
            get_llm=self.get_llm,  # для doc2query
        )
        self.search = SearchService(
            db=self.db,
            vector_store=self.vector_store,
            lexical=self.lexical,
            get_config=lambda: self.settings.config,
            get_embedder=self.get_embedder,
            get_reranker=self.get_reranker,
        )
        self.prices = PriceTable.load(self.paths.prices_file)
        self.traces = TraceService(
            self.db,
            get_config=lambda: self.settings.config,
            prices=self.prices,
            exporter=build_exporter(),  # None, если OTEL_ENABLED не включён
        )
        self.history = HistoryService(self.db)
        self.chat = ChatService(
            search=self.search,
            trace_service=self.traces,
            history=self.history,
            get_llm=self.get_llm,
            get_config=lambda: self.settings.config,
            cache=self.semantic_cache,
            get_embedder=self.get_embedder,
        )
        self.stats = StatsService(self.db, self.paths, self.traces)
        self.eval = EvalService(
            chat=self.chat,
            search=self.search,
            db=self.db,
            get_config=lambda: self.settings.config,
            datasets_dir=self.paths.eval_dir,
        )
        self.generators = GeneratorService(
            generators_dir=self.paths.generators_dir,
            chat=self.chat,
            search=self.search,
            traces=self.traces,
            get_llm=self.get_llm,
            get_config=lambda: self.settings.config,
        )

    # ── фабрики с кэшем: настройки могли поменяться в рантайме ───────

    def get_embedder(self) -> EmbeddingService:
        config = self.settings.config.embeddings
        cache_key = f"{config.provider}:{config.active_model}:{config.api_base_url}"
        if cache_key not in self._embedder_cache:
            self._embedder_cache[cache_key] = EmbeddingService(
                config, api_key=self.secrets.embeddings_api_key
            )
        return self._embedder_cache[cache_key]

    def get_llm(self) -> LLMService | FakeLLM:
        config = self.settings.config.llm
        if config.provider == "fake":
            cache_key = "fake"
            if cache_key not in self._llm_cache:
                self._llm_cache[cache_key] = FakeLLM()
            return self._llm_cache[cache_key]
        cache_key = (
            f"{config.provider}:{config.base_url}:{config.model}:"
            f"{config.temperature}:{config.max_tokens}:{config.timeout_seconds}"
        )
        if cache_key not in self._llm_cache:
            self._llm_cache[cache_key] = LLMService(config, self.secrets)
        return self._llm_cache[cache_key]

    def get_reranker(self) -> RerankService:
        model_name = self.settings.config.retrieval.reranker_model
        if model_name not in self._reranker_cache:
            self._reranker_cache[model_name] = RerankService(model_name)
        return self._reranker_cache[model_name]

    def close(self) -> None:
        self.db.close()
