# knowledge

База знаний по документам проекта: индексация (OpenAPI, Jira, Confluence, PDF, docx,
markdown, код), гибридный поиск, ответы ассистента со ссылками на источники, трейс
каждого запроса с токенами и стоимостью, eval-наборы, генераторы артефактов. Доступ:
REST API, Streamlit UI, CLI `knowledge` и MCP-сервер для агентов.

Общий обзор, quickstart и скриншоты - в [README репозитория](../README.md#knowledge).
Здесь - справочник.

- [Состав](#состав)
- [Запуск](#запуск)
- [CLI](#cli)
- [MCP-сервер](#mcp-сервер)
- [Генераторы](#генераторы)
- [Eval](#eval)
- [Трейсы, токены и стоимость](#трейсы-токены-и-стоимость)
- [OpenTelemetry](#opentelemetry)
- [Конфигурация](#конфигурация)
- [REST API](#rest-api)
- [Конвейер](#конвейер)
- [Разработка](#разработка)

## Состав

```
knowledge/
├── backend/app/          FastAPI: api/ (роутеры), services/ (логика), models/, core/
│   └── services/loaders/ OpenAPI, Jira CSV, Confluence HTML, PDF, docx/pptx, текст, код
├── frontend/             Streamlit: документы, ответ ассистента, поиск, генераторы, eval,
│                         трейсы, настройки LLM
├── knowledge_cli/        CLI `knowledge` и MCP-сервер `knowledge-mcp` (только httpx + mcp)
├── generators/           реестр _registry.yml и промпты генераторов (*.md)
├── eval/                 eval-наборы: serenity.yaml (пример), template.yaml
├── config/               settings.default.json, prices.yaml (цены моделей)
├── docker/               backend.Dockerfile, ui.Dockerfile
└── tests/                pytest на FakeLLM и FakeEmbedder: без сети и ключей
```

Зависимости разбиты на extras:

| extra | что добавляет | где нужно |
|---|---|---|
| (база) | httpx, pyyaml, mcp | CLI и MCP-сервер на хосте |
| `server` | FastAPI, Chroma, BM25, OpenAI-клиент, PyMuPDF | backend |
| `ui` | Streamlit | интерфейс |
| `ml` | sentence-transformers + torch CPU | локальные эмбеддинги и reranker |
| `ocr` | Docling, EasyOCR, RapidOCR | сканы, изображения, сложные docx/pptx/xlsx |
| `otel` | opentelemetry-sdk, OTLP/HTTP | экспорт трейсов |

Образ backend по умолчанию собирается с `ml` (1.84 ГБ; исходный образ с OCR и CUDA-torch
весил 6.65 ГБ). OCR - аргументом сборки:

```bash
KNOWLEDGE_EXTRAS="ml ocr" docker compose build knowledge     # PowerShell: $env:KNOWLEDGE_EXTRAS="ml ocr"
```

Без OCR: PDF с текстовым слоем читается как обычно, страницы-сканы пропускаются
с предупреждением, docx и pptx читаются встроенным XML-лоадером, изображения и xlsx
дают ошибку с подсказкой.

## Запуск

В составе workbench (из корня): `make up` или `make up-local` - backend на
`:8000`, UI на `:8501`. При первом старте пустая база заполняется каталогом
`DOCS_DIR` (по умолчанию `product-docs/`) в коллекцию `serenity`; первая индексация
скачивает модель эмбеддингов `BAAI/bge-m3` (~2 ГБ, кэшируется в томе `hf-cache`).

Без Docker:

```bash
cd knowledge
uv sync --extra server --extra ui --extra ml
uv run uvicorn backend.app.main:app --port 8000          # терминал 1
uv run streamlit run frontend/app.py --server.port 8501  # терминал 2
```

## CLI

CLI ходит в API по `KNOWLEDGE_URL` (по умолчанию `http://localhost:8000`), ставится
с базовыми зависимостями: `cd knowledge && uv run knowledge ...` (или `make kb-*` из корня).

| Команда | Что делает |
|---|---|
| `knowledge status` | backend, LLM, эмбеддинги, объём индекса по коллекциям |
| `knowledge ingest <путь> [--collection c] [--force] [--no-index]` | загрузить файл или каталог (рекурсивно, имена - пути относительно каталога) и проиндексировать |
| `knowledge search "<запрос>" [--top-k 5] [--mode hybrid\|vector\|bm25] [--collection c] [--json]` | поиск чанков: score, путь документа, chunk_id |
| `knowledge ask "<вопрос>" [--collection c] [--no-rag] [--json]` | ответ ассистента с источниками, trace_id, токены, стоимость |
| `knowledge ask --batch questions.json --out answers.json` | пакет вопросов `[{id, question}]` (или URL с таким JSON) -> `[{id, answer, refused, trace_id}]` |
| `knowledge eval [набор\|файл.yaml] [--out report.md] [--json]` | прогон eval-набора: метрики, токены, стоимость; без аргумента - список наборов |
| `knowledge trace list` | последние трейсы |
| `knowledge trace show <id> [--prompt]` | этапы, чанки, токены, ответ (и итоговый промпт) |
| `knowledge trace export <id> --format json [--out trace.json]` | полный трейс: `id`, `question`, `chunks[]` (`chunk_id`, `filename`, `source_path`, `path`, `issue_key`, `text`, `score`), `final_prompt`, `answer`, `usage` |
| `knowledge generate list` | генераторы и их поля |
| `knowledge generate <id> --set поле=значение --set поле=@файл [--use-docs] [--collection c] [--out f.md]` | запуск генератора |

`refused` в ответах - `true`, если ответ равен фразе отказа `Ответ в документах не найден`.

Пример: вопросы тренажёра напрямую по URL

```bash
uv run knowledge ask --batch "http://localhost:8080/trainer/api/tasks/knowledge/questions?lang=ru" --out answers.json
```

## MCP-сервер

Инструменты (только чтение): `search_docs(query, top_k=5, collection=None, mode="hybrid")`,
`get_chunk(chunk_id)`, `list_collections()`. Сервер - официальный Python SDK MCP 2.3
(имя `workbench-knowledge`, версия пакета), транспорты stdio и Streamable HTTP; работает
поверх REST API, поэтому backend должен быть запущен. Версия протокола согласуется
с клиентом: с Claude Code, Cursor и MCP Inspector (рукопожатие `initialize`) -
2025-11-25, с клиентами спецификации 2026-07-28 (`server/discover`) - 2026-07-28.

### Claude Code

stdio (сервер запускает сам Claude Code):

```bash
claude mcp add --transport stdio workbench-knowledge --env KNOWLEDGE_URL=http://localhost:8000 \
  -- uv run --directory /абсолютный/путь/к/knowledge knowledge-mcp
```

HTTP (профиль `full`: контейнер `knowledge-mcp` на `:8765`):

```bash
claude mcp add --transport http workbench-knowledge http://localhost:8765/mcp
```

Или файлом `.mcp.json` в корне вашего проекта (`--scope project` пишет его сам):

```json
{
  "mcpServers": {
    "workbench-knowledge": {
      "command": "uv",
      "args": ["run", "--directory", "/абсолютный/путь/к/knowledge", "knowledge-mcp"],
      "env": {"KNOWLEDGE_URL": "http://localhost:8000"}
    }
  }
}
```

Проверка: `claude mcp list`, в сессии - `/mcp`.

### Cursor

`.cursor/mcp.json` в проекте (или `~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "workbench-knowledge": {
      "command": "uv",
      "args": ["run", "--directory", "/абсолютный/путь/к/knowledge", "knowledge-mcp"],
      "env": {"KNOWLEDGE_URL": "http://localhost:8000"}
    }
  }
}
```

Для HTTP-варианта: `{"mcpServers": {"workbench-knowledge": {"url": "http://localhost:8765/mcp"}}}`.

Проверка без агента - MCP Inspector:

```bash
# из корня репозитория; -e передаёт адрес backend процессу сервера
npx @modelcontextprotocol/inspector --cli -e KNOWLEDGE_URL=http://localhost:8000 \
  uv run --directory knowledge knowledge-mcp \
  --method tools/call --tool-name search_docs --tool-arg query="минимальная сумма заказа"
```

## Генераторы

Реестр `generators/_registry.yml` + markdown-промпты. Файлы перечитываются при каждом
запуске; в Docker каталог смонтирован с хоста, правка применяется без пересборки.
Каталог можно подменить: `GENERATORS_DIR`.

| id | Что делает | Поля (* - обязательные) |
|---|---|---|
| `test_cases` | тест-кейсы по требованию | requirement*, format, depth |
| `test_data` | валидные / невалидные / граничные данные | spec*, count |
| `checklist` | чек-лист проверок по фиче | feature* |
| `bug_report` | структурирует сырой баг | raw* |
| `doc_review` | анализ документации коллекции: противоречия, полнота, однозначность, тестируемость, терминология, стыковка с остальным продуктом | collection*, checks |

Формат записи реестра и промпта:

```yaml
- id: my_generator
  title: "Мой генератор"
  description: "..."
  prompt_file: my_generator.md     # секции --- SYSTEM --- / --- USER ---
  temperature: 0.3                 # необязательно
  use_docs: true                   # разрешить "Использовать документы продукта"
  docs_query_field: requirement    # по какому полю искать фрагменты
  inputs:
    - {name: requirement, label: "Требование", type: textarea, required: true}
    - {name: depth, label: "Глубина", type: select, options: ["кратко", "подробно"], default: "кратко"}
```

В промпте `{{name}}` подставляет значение поля, `<!-- ... -->` модели не отправляется.
С опцией "Использовать документы продукта" (`--use-docs`, `"use_docs": true` в API)
перед генерацией выполняется поиск по базе знаний, найденные фрагменты добавляются
к промпту, ссылки `[n]` в результате превращаются в источники, запуск пишется в трейс
(`kind: generate`). Все генераторы используют тот же LLM-клиент и провайдера, что ассистент.

## Eval

Набор - YAML (`cases: [{id, question, expected_keywords, reference_answer, must_refuse}]`)
или CSV с теми же колонками. Наборы берутся из `EVAL_DIR` (в compose - `EVAL_DIR_HOST`,
по умолчанию `knowledge/eval`), файл можно передать напрямую: `knowledge eval my.yaml`.

| Метрика | Как считается |
|---|---|
| retrieval hit rate | доля вопросов, где хотя бы одно ключевое слово есть в найденных чанках |
| keyword coverage | доля ключевых слов в ответе |
| refusal accuracy | доля `must_refuse`-вопросов, где ответ - ровно фраза отказа |
| passed rate | hit и coverage >= 0.5, или верный отказ |
| latency | время ответа |
| tokens / cost | токены prompt и completion, стоимость по таблице цен - по вопросу и за прогон |

Каждая строка отчёта хранит `trace_id`; отчёт выгружается в markdown (`--out`, кнопка в UI),
два прогона сравниваются на странице "Eval".

## Трейсы, токены и стоимость

Каждый вопрос, поиск, генерация и анализ документации пишет трейс: этапы с таймингами,
переписанный вопрос, найденные чанки с путём документа, итоговый промпт целиком, ответ,
usage. Хранятся последние 1000 (SQLite), `GET /api/traces/{id}`, страница "Трейсы",
`knowledge trace`.

`usage` дополняется провайдером, моделью и стоимостью по `config/prices.yaml`
(USD за 1 млн токенов; шаблоны `*`; локальные провайдеры - 0; модели нет в таблице -
`cost_usd: null`). Файл таблицы - `PRICES_FILE`.

## OpenTelemetry

Выключено по умолчанию; никаких данных наружу без явного включения.

```bash
KNOWLEDGE_EXTRAS="ml otel" docker compose build knowledge
# .env
OTEL_ENABLED=1
OTEL_EXPORTER_OTLP_ENDPOINT=http://host.docker.internal:4318   # ваш коллектор (Jaeger, Tempo, Langfuse, Phoenix)
OTEL_SERVICE_NAME=workbench-knowledge
OTEL_CAPTURE_CONTENT=0      # 1 - добавить промпты, ответы и текст запроса
```

Соглашения - OpenTelemetry GenAI semantic conventions (репозиторий
`open-telemetry/semantic-conventions-genai`, v0.1.0, статус Development):

| Span | kind | Атрибуты |
|---|---|---|
| `ask` / `search` / `generate` / `analysis` (корень) | INTERNAL | `knowledge.trace_id`, `gen_ai.conversation.id` |
| `retrieval` | INTERNAL | `gen_ai.operation.name=retrieval`, `gen_ai.retrieval.top_k`; с content: `gen_ai.retrieval.query.text`, `gen_ai.retrieval.documents` |
| `chat {model}` | CLIENT | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.request.temperature`, `gen_ai.request.max_tokens`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `knowledge.cost_usd`; с content: `gen_ai.input.messages`, `gen_ai.output.messages` |
| прочие этапы (сборка контекста, переписывание вопроса) | INTERNAL | `knowledge.stage` |

## Конфигурация

Настройки складываются из слоёв: `config/settings.default.json` -> переменные
окружения LLM/эмбеддингов -> правки из UI (`storage/settings.json`, приоритетнее всего).
Ключи - только в окружении, в файлы настроек и API не попадают.

| Переменная | По умолчанию | |
|---|---|---|
| `LLM_PROVIDER` | ollama | любой провайдер из реестра `config/providers.toml`: yandex, gigachat, cloudru, proxyapi, deepseek, openai, anthropic, ollama и др. (`make providers` в корне) |
| `LLM_MODEL`, `LLM_BASE_URL` | из реестра | |
| `LLM_REASONING_EFFORT` | - | none/low/medium/high для рассуждающих моделей |
| `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`, `KIMI_API_KEY`, `CUSTOM_LLM_API_KEY` | - | ключи |
| `OLLAMA_BASE_URL`, `LMSTUDIO_BASE_URL` | localhost | адреса локальных серверов (compose задаёт сам) |
| `EMBEDDINGS_PROVIDER`, `EMBEDDINGS_MODEL`, `EMBEDDINGS_API_KEY` | local, BAAI/bge-m3 | эмбеддинги (`api` - OpenAI-совместимый endpoint) |
| `STORAGE_DIR`, `DOCUMENTS_DIR`, `CONFIG_DIR` | storage, documents, config | |
| `EVAL_DIR`, `GENERATORS_DIR`, `PRICES_FILE` | eval, generators, config/prices.yaml | |
| `KNOWLEDGE_AUTOLOAD_DIR`, `KNOWLEDGE_AUTOLOAD_COLLECTION` | -, serenity | автозагрузка каталога в пустую базу |
| `API_AUTH_TOKEN` | - | Bearer-токен на все `/api/*`, кроме health |
| `CORS_ORIGINS` | localhost:8501 | |
| `OTEL_*` | выключено | см. выше |
| `KNOWLEDGE_URL` | http://localhost:8000 | адрес API для CLI и MCP |

Остальное (chunk_size, overlap, режим поиска, top_k, MMR, reranker, doc2query,
контекстное обогащение, детектор противоречий, сводка коллекции, семантический кэш,
системный промпт) - на странице "Настройки LLM" или `PUT /api/settings`.

## REST API

Swagger: `http://localhost:8000/docs`. Ошибки - `{"error": "...", "hint": "..."}`.

| Метод | Путь | |
|---|---|---|
| GET | `/api/health` | статус, модели, свежесть индекса |
| POST/GET/DELETE | `/api/documents` | загрузка (multipart, zip), список, удаление |
| GET/POST/DELETE | `/api/collections` | коллекции |
| POST, GET | `/api/index`, `/api/index/{task_id}` | фоновая индексация и прогресс |
| POST | `/api/search` | поиск: mode, top_k, threshold, filters, MMR, reranker |
| GET | `/api/chunks/{chunk_id}` | чанк целиком |
| POST | `/api/ask` | ответ: SSE или JSON (`stream: false`), citations, usage, refused |
| GET | `/api/traces`, `/api/traces/{id}` | трейсы (`/api/trace/{id}` - старый путь) |
| GET, POST | `/api/generators`, `/api/generators/{id}/run` | генераторы: SSE или JSON |
| GET, POST | `/api/eval/datasets`, `/api/eval/run`, `/api/eval/reports[/{id}[/export]]` | eval |
| GET/PUT | `/api/settings` + export/import | настройки |
| GET/DELETE | `/api/history` | история диалогов |
| POST | `/api/danger/reset-index`, `/api/danger/wipe-all` | очистка |

## Конвейер

```mermaid
flowchart LR
    F[Файл] --> R{LoaderRegistry}
    R -->|OpenAPI| A1[1 endpoint = 1 чанк]
    R -->|Jira CSV| A2[1 задача = 1 чанк]
    R -->|Confluence HTML| A3[заголовки, без навигации]
    R -->|PDF, docx, md, код| A4[текст по страницам / строкам]
    A1 & A2 & A3 & A4 --> C[ChunkService]
    C --> DB[(SQLite: тексты)]
    C --> E[эмбеддинги] --> V[(Chroma: вектора)]
    DB --> B[BM25 в памяти]
```

```mermaid
flowchart LR
    Q[Вопрос] --> RW[переписывание по истории]
    RW --> S[vector + BM25 -> RRF -> MMR -> reranker]
    S --> P[промпт: инструкция + фрагменты n + вопрос]
    P --> L[LLM] --> A[ответ со ссылками n]
    S & P & L --> T[(трейс: этапы, чанки, промпт, токены, стоимость)]
```

Опции индексации и поиска: doc2query (вопросы к чанку), контекстное обогащение чанков,
детектор противоречий при индексации, сводка коллекции, семантический кэш ответов,
reranker (cross-encoder). Подробности по слоям и хранилищам - [docs/architecture.md](docs/architecture.md),
типовые проблемы - [docs/troubleshooting.md](docs/troubleshooting.md).

## Разработка

```bash
cd knowledge
uv sync --extra server --extra ui --extra otel --group dev    # без ML-стека
uv run pytest -q          # FakeLLM + FakeEmbedder, без сети
uv run ruff check .
```
