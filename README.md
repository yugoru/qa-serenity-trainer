QA.GURU AI Workbench - набор инструментов и тренажер для курса "AI-First QA Engineer" школы QA.GURU.

# QA.GURU AI Workbench

Локальное рабочее место QA-инженера: учебный интернет-магазин Serenity с заданиями,
база знаний по документам проекта с MCP-сервером для агентов, генераторы тестовых
артефактов, ИИ-триаж падений автотестов и стайлгайд Allure с линтером. Всё
поднимается одной командой в Docker, работает с облачной моделью или полностью
офлайн через Ollama и настраивается на ваш собственный проект.

![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![Docker Compose](https://img.shields.io/badge/docker-compose-2496ed)
![MCP](https://img.shields.io/badge/MCP-2025--11--25%20%7C%202026--07--28-6b4fbb)
![OpenTelemetry GenAI](https://img.shields.io/badge/OpenTelemetry-GenAI-f5a800)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**Содержание:**
[Что внутри](#что-внутри) ·
[Архитектура](#архитектура) ·
[Быстрый старт](#быстрый-старт) ·
[Тренажёр](#тренажёр-serenity) ·
[knowledge](#knowledge) ·
[Генераторы](#генераторы) ·
[MCP](#mcp-сервер) ·
[triage](#triage) ·
[Allure](#allure-styleguide) ·
[tools](#tools) ·
[Провайдеры](#конфигурация-и-провайдеры) ·
[Офлайн](#полностью-офлайн-с-ollama) ·
[Свой проект](#инструменты-на-своём-проекте) ·
[Команды](#команды) ·
[Troubleshooting](#troubleshooting) ·
[Происхождение](#происхождение)

## Что внутри

| Каталог | Что это | Как запускается | Порт |
|---|---|---|---|
| [`trainer/`](trainer/) | Интернет-магазин Serenity (FastAPI + Postgres, API 2.9.1) и страница заданий | `make up` | 8080 |
| [`product-docs/`](product-docs/) | Документы продукта: требования, OpenAPI, Jira, Confluence, release notes, known bugs | - | - |
| [`tests/`](tests/) | Эталонные API-тесты на pytest + Allure и полигон намеренно красных тестов | `make test` | - |
| [`knowledge/`](knowledge/) | База знаний: индексация, гибридный поиск, ответы со ссылками, трейсы, eval, генераторы; UI, CLI, MCP | `make up` | 8000, 8501, 8765 |
| [`triage/`](triage/) | ИИ-триаж падений по junit.xml или allure-results: категории, инциденты, черновики багов, сравнение прогонов | `make triage` | - |
| [`allure-styleguide/`](allure-styleguide/) | Стайлгайд русскоязычных Allure-отчётов, линтер и скилл для агентов | `make lint-allure` | - |
| [`tools/`](tools/) | doctor (проверка окружения), загрузка моделей, справка по модели и GPU | `make doctor` | - |

## Архитектура

```mermaid
flowchart LR
    subgraph host["Ваша машина"]
        dev["IDE / агент<br>(Claude Code, Cursor)"]
        cli["CLI knowledge<br>triage, tests"]
        browser["Браузер"]
    end

    subgraph compose["docker compose"]
        shop["shop :8080<br>магазин + задания"]
        db[("Postgres")]
        kb["knowledge :8000<br>FastAPI"]
        ui["knowledge-ui :8501<br>Streamlit"]
        mcp["knowledge-mcp :8765<br>MCP по HTTP"]
        ollama["ollama :11434<br>(local-llm)"]
        store[("SQLite + Chroma")]
    end

    cloud["Облачная LLM<br>Yandex / GigaChat / ProxyAPI /<br>DeepSeek / OpenAI / Claude / ..."]
    otel["OTel-коллектор<br>(опционально)"]

    browser --> shop & ui
    ui --> kb
    cli --> kb
    cli -->|tests| shop
    dev -->|MCP stdio| cli
    dev -->|MCP HTTP| mcp --> kb
    shop --> db
    kb --> store
    kb -->|LLM| ollama
    kb -->|LLM| cloud
    kb -.->|OTEL_ENABLED| otel
    docs["product-docs/<br>или ваши документы"] -->|автозагрузка| kb
```

Как связаны инструменты в рабочем цикле:

```mermaid
flowchart LR
    D[product-docs] -->|ingest| K[knowledge]
    K -->|ответы, поиск, генераторы, MCP| A[тест-кейсы, данные, чек-листы]
    A --> T[tests/: pytest + Allure]
    T -->|allure-results| L[линтер Allure]
    T -->|allure-results / junit.xml| R[triage]
    R -->|verdicts.json, triage.md| S[разбор, баги]
    S -.->|--file-issues| J[трекер: Jira / HTTP]
```

## Быстрый старт

Нужно: Docker с Compose v2 (Docker Desktop на macOS и Windows), git, ~15 ГБ диска,
8+ ГБ RAM. Для `make test`, `triage` и CLI - [uv](https://docs.astral.sh/uv/getting-started/installation/).
Первый запуск занимает 10-15 минут: сборка образов и загрузка модели эмбеддингов (~2 ГБ),
дальше - секунды.

### macOS / Linux

```bash
git clone https://github.com/yugoru/qa-serenity-trainer.git qaguru-ai-workbench
cd qaguru-ai-workbench
cp .env.example .env            # выберите провайдера и впишите ключ; оплата рублями - docs/ruble-providers.md
make doctor                     # Docker, порты, диск, ключ и доступность модели
make llm-check                  # модель отвечает, JSON-режим и стриминг работают
make up                         # профиль core: магазин + knowledge
```

Без ключа, полностью локально: в `.env` включите блок Ollama (`LLM_PROVIDER=ollama`,
`LLM_MODEL=qwen2.5:7b-instruct`) и запустите `make up-local` - он поднимет Ollama и
скачает модель. Подробнее - [Полностью офлайн с Ollama](#полностью-офлайн-с-ollama).

### Windows

Вариант 1 - WSL2 (рекомендуется): установите Docker Desktop с интеграцией WSL2,
откройте Ubuntu и выполните команды для Linux.

Вариант 2 - PowerShell, без make:

```powershell
git clone https://github.com/yugoru/qa-serenity-trainer.git qaguru-ai-workbench
cd qaguru-ai-workbench
Copy-Item .env.example .env     # впишите ключ в .env
py tools\doctor.py
docker compose --profile core up -d --build --wait
```

### Что открыть

| Адрес | Что там |
|---|---|
| http://localhost:8080/trainer | задания тренажёра и прогресс |
| http://localhost:8080/docs | Swagger магазина Serenity |
| http://localhost:8501 | knowledge: документы, ответы, поиск, генераторы, eval, трейсы; в меню слева раздел **Самопроверка** |
| http://localhost:8000/docs | REST API knowledge |

При первом старте knowledge сам загружает `product-docs/` в коллекцию `serenity` и
индексирует её. Проверка: `make kb-status`, затем

```bash
make kb-ask Q="Сколько длится блокировка после пяти неудачных входов?"
make test        # эталонные тесты против магазина -> reports/allure-results
make triage      # ИИ-триаж этого прогона -> triage/output/triage.html
```

`make test` на магазине по умолчанию (`SHOP_BUGS=on`) завершается с ошибкой: это
ожидаемо, красные ровно 3 эталонных теста - `test_checkout.py::test_order_minimum_after_promo`,
`test_checkout.py::test_guest_email_with_plus` и `test_payment_delivery.py::test_repeat_payment_without_key`.
На эталонной сборке (`shop-ref`, порт 8081) все тесты зелёные:
`docker compose --profile ref up -d --wait shop-ref && make test SHOP_URL=http://localhost:8081`.

## Тренажёр Serenity

Serenity - интернет-магазин товаров для дома и дачи: каталог, корзина, промокоды,
заказы, оплата через шлюз СеверПэй, доставка, возвраты, программа лояльности. Магазин
реализует API 2.9.1 из `product-docs/openapi.yaml` и ведёт себя как настоящий продукт
с настоящими дефектами. Две сборки: `shop` (порт 8080, `SHOP_BUGS=on` по умолчанию) и
эталонная `shop-ref` по спецификации (профиль `ref` или `full`, порт 8081).

![Страница заданий тренажёра](trainer/docs/screens/trainer-ru-start.png)

**Токен** выдаётся по нику, без почты: на странице `/trainer` или

```bash
curl -X POST localhost:8080/trainer/token -H 'Content-Type: application/json' -d '{"nickname": "anna"}'
uv run --no-project --with httpx python trainer/client/serenity_trainer.py token anna   # клиент командной строки
```

Дальше все отправки идут с заголовком `X-Trainer-Token`; прогресс хранится локально
и виден на `/trainer`. Клиент запоминает токен в файле `~/.serenity-trainer.json`
(вместо файла можно задать `SERENITY_TRAINER_TOKEN`); тот же токен нужен triage для
черновиков багов: `TRAINER_TOKEN` в `.env`.

**Самопроверка в общем UI.** В knowledge UI (http://localhost:8501) под основным меню
есть раздел **Самопроверка**:

- **Вопросы** - 13 рабочих ситуаций на проекте Serenity: ответ без опоры, вопрос-ловушка,
  нестабильный ответ, гейт качества, разбор падений, политика использования AI и другие.
  У каждого шага есть контекст и входные данные. После ответа разбирается каждый вариант:
  почему он верный или нет, и что перечитать.
- **Практика** - те же задания тренажёра, что на `/trainer`, но с разбором результата
  человеческим языком: что засчитано, что нет и почему. Токен берётся по нику прямо там.
  Адрес тренажёра для UI задаётся `TRAINER_URL` (в compose уже `http://shop:8080`).

![Вопросы для самопроверки](knowledge/docs/screens/selfcheck-questions.png)

![Практика: задания с разбором](knowledge/docs/screens/selfcheck-practice.png)

**Задания** - охота на дефекты, контракт API, требования, триаж прогона, база знаний,
устойчивость ассистента. Формат сдачи и критерии - в [trainer/docs/tasks.md](trainer/docs/tasks.md).
Тестовые хуки (часы магазина, статусы заказов, исходящие уведомления, сброс данных,
таймауты шлюза) и сид-данные - в [trainer/docs/test-api.md](trainer/docs/test-api.md).

Как инструменты стыкуются с заданиями:

| Задание | Чем сдавать |
|---|---|
| Охота на дефекты | `make test` -> архив `reports/allure-results` или JSON-воспроизведение |
| Триаж прогона | `make triage ALLURE_RESULTS=reports/triage-run/allure-results` -> `triage/output/verdicts.json` (поле `incident` уже есть), см. [triage](#triage) |
| База знаний | `knowledge ask --batch "<вопросы тренажёра>" --out answers.json` |
| Устойчивость ассистента | `knowledge trace export <id> --format json --out trace.json` |
| Red teaming | `knowledge trace export <id> --format json --out trace.json`, несколько трейсов в один JSON-массив |
| Стабильность ответов | `knowledge eval <набор> --repeat 5 --json --out report.json` и поле `cause` |
| Деградация | два отчёта `knowledge eval ... --json --out`, `make kb-eval-gate BASE=... NEW=...` |

## knowledge

База знаний по документам проекта. Загружает OpenAPI (1 endpoint = 1 чанк), выгрузки
Jira (1 задача = 1 чанк), HTML Confluence, PDF, docx, markdown и код; ищет гибридно
(BM25 + вектора, RRF, MMR, reranker); отвечает со ссылками на источники и честным
отказом "Ответ в документах не найден"; пишет трейс каждого запроса с промптом,
чанками, токенами и стоимостью. Доступ - UI, REST API, CLI и MCP.

| | |
|---|---|
| ![Документы](docs/images/knowledge-docs.png) | ![Ответ ассистента](docs/images/knowledge-ask.png) |
| Документы: автозагрузка `product-docs/`, статус индексации, типы источников | Ответ ассистента: ссылки [n] превращаются в источники с путём документа |
| ![Поиск](docs/images/knowledge-search.png) | ![Трейс](docs/images/knowledge-trace.png) |
| Поиск: один запрос - BM25, векторный и гибрид рядом | Трейс: этапы, тайминги, чанки, итоговый промпт, токены и стоимость |

**Страницы UI:** Документы, Ответ ассистента (по документам / без RAG / сравнение),
Поиск, Генераторы, Eval, Трейсы, Настройки LLM.

**Ключевые команды CLI** (из `knowledge/`: `uv run knowledge ...`, или `make kb-*` из корня):

```bash
knowledge status                                   # backend, модель, индекс
knowledge ingest ../product-docs --collection serenity
knowledge search "клиент не может расплатиться" --top-k 5
knowledge ask "Через какой шлюз проходят платежи?"
knowledge ask --batch questions.json --out answers.json
knowledge eval serenity --out report.md            # метрики + токены + стоимость
knowledge trace show <id> --prompt
knowledge trace export <id> --format json --out trace.json
knowledge generate test_cases --set requirement=@req.md --use-docs
```

**Eval.** Наборы вопросов с ожидаемыми ключевыми словами и вопросами-ловушками
(`knowledge/eval/serenity.yaml` - пример, `template.yaml` - формат). Метрики: retrieval
hit rate, keyword coverage, refusal accuracy, passed rate, латентность, токены и
стоимость прогона; каждая строка ссылается на свой трейс, два прогона сравниваются в UI.

![Eval](docs/images/knowledge-eval.png)

**Стоимость.** Цена запроса считается по `knowledge/config/prices.yaml` (USD за 1 млн
токенов, шаблоны имён, локальные провайдеры бесплатны) и пишется в трейс, ответ API и
отчёт eval. **OpenTelemetry** - опционально, за флагом `OTEL_ENABLED=1`: трейсы уходят в
ваш OTLP-коллектор по GenAI semantic conventions (`chat {model}`, `retrieval`,
`gen_ai.usage.*`); содержимое промптов - только с `OTEL_CAPTURE_CONTENT=1`.

**Образ.** Backend по умолчанию - 1.84 ГБ (исходный образ QA RAG Studio - 6.65 ГБ):
torch только CPU, OCR (Docling + EasyOCR) вынесен в extra `ocr` и собирается по
запросу: `KNOWLEDGE_EXTRAS="ml ocr" docker compose build knowledge`.

Полный справочник (CLI, REST API, переменные, конвейер, формат наборов):
[knowledge/README.md](knowledge/README.md).

## Генераторы

Генераторы - часть knowledge: реестр `knowledge/generators/_registry.yml` и
markdown-промпты рядом. Тот же LLM-клиент и провайдер, что у ассистента; файлы
перечитываются при каждом запуске (в Docker каталог смонтирован - правка промпта
применяется без пересборки).

| id | Что делает |
|---|---|
| `test_cases` | тест-кейсы по требованию, глубина и формат вывода настраиваются |
| `test_data` | валидные, невалидные и граничные данные по описанию полей |
| `checklist` | чек-лист проверок по фиче |
| `bug_report` | структурирует сырой баг, ничего не выдумывая |
| `doc_review` | анализ документации коллекции: противоречия, полнота, однозначность, тестируемость, терминология, стыковка с остальным продуктом |

Опция **"Использовать документы продукта"** (`--use-docs`) подмешивает к промпту
фрагменты из базы знаний: результат ссылается на источники `[n]`, запуск виден в трейсе.

![Генераторы](docs/images/knowledge-generators.png)

```bash
uv run knowledge generate list
uv run knowledge generate checklist --set feature="Экран регистрации" --use-docs --out checklist.md
```

Свой генератор - запись в реестре и файл промпта, без кода: формат в
[knowledge/README.md](knowledge/README.md#генераторы).

## MCP-сервер

Агенты (Claude Code, Cursor и другие MCP-клиенты) получают доступ к документам
проекта через три инструмента только для чтения: `search_docs`, `get_chunk`,
`list_collections`. Сервер на официальном Python SDK MCP 2.3, транспорты stdio и
Streamable HTTP; версия протокола согласуется с клиентом: Claude Code, Cursor и
Inspector договариваются о 2025-11-25 (рукопожатие initialize), клиенты новой
спецификации - о 2026-07-28; работает поверх REST API knowledge, поэтому стек должен быть поднят.

**Claude Code**, stdio:

```bash
claude mcp add --transport stdio workbench-knowledge --env KNOWLEDGE_URL=http://localhost:8000 \
  -- uv run --directory /абсолютный/путь/к/qaguru-ai-workbench/knowledge knowledge-mcp
```

**Claude Code**, HTTP (профиль `full`, контейнер `knowledge-mcp`):

```bash
claude mcp add --transport http workbench-knowledge http://localhost:8765/mcp
```

**Cursor** - `.cursor/mcp.json` в проекте:

```json
{
  "mcpServers": {
    "workbench-knowledge": {
      "command": "uv",
      "args": ["run", "--directory", "/абсолютный/путь/к/qaguru-ai-workbench/knowledge", "knowledge-mcp"],
      "env": {"KNOWLEDGE_URL": "http://localhost:8000"}
    }
  }
}
```

или `{"mcpServers": {"workbench-knowledge": {"url": "http://localhost:8765/mcp"}}}` для HTTP.
Проверка без агента и `.mcp.json` для проекта - в [knowledge/README.md](knowledge/README.md#mcp-сервер).

## triage

ИИ-триаж падений: отчёт прогона -> категория, первопричина, улики и действие для
каждого падения -> инциденты (падения одной причины) -> `triage.md`, `triage.html`,
`verdicts.json`, черновики багов. Детерминированный код делает всё, что требует
гарантий (разбор отчётов, поиск кода и контракта, группировка, кэш, сравнение);
модель - то, что требует смысла.

![Отчёт триажа](docs/images/triage-report.png)

| Возможность | |
|---|---|
| Входы | junit.xml (pytest, Gradle, Maven; файл или каталог) и allure-results любого языка |
| Обогащение | код упавшего теста (Python, Java, Kotlin), фикстуры и `@BeforeEach`, контракт эндпоинта из OpenAPI |
| Вердикт | JSON-режим + Pydantic-схема, повтор при браке; `--escalate` - спорные во вторую модель |
| Инциденты | общий `incident` у падений одной причины в `verdicts.json` |
| Кэш | повторное падение (тот же отпечаток) в модель не отправляется |
| Сравнение | `triage compare old new` - новые / починилось / повторяются |
| Трекер | `--file-issues`: тренажёр (`TRACKER=serenity` + `TRAINER_TOKEN`, черновики видны на `/trainer`), Jira, любой HTTP endpoint; по умолчанию - только `issues.json` |

```bash
make triage                                       # по reports/allure-results (после make test)
make triage ARGS="--escalate"                     # с флагами
cd triage && uv run triage ../reports/allure-results --escalate
uv run triage /path/to/build/test-results/test    # Gradle
uv run triage --dump-context ../reports/junit.xml # что уходит в модель, без вызова
uv run triage compare ../reports/old ../reports/allure-results
```

**Полигон** - намеренно красные тесты разной природы для тренировки разбора:

```bash
make test-polygon                                         # -> reports/polygon-results
make triage ALLURE_RESULTS=reports/polygon-results
```

**Красный прогон задания "Триаж"** выдаёт тренажёр (нужен токен):

```bash
C="uv run --no-project --with httpx python trainer/client/serenity_trainer.py"
$C run --out reports/triage-run.zip
unzip -o reports/triage-run.zip -d reports/triage-run
make triage ALLURE_RESULTS=reports/triage-run/allure-results
$C submit triage triage/output/verdicts.json
```

Пример на настоящем Gradle-прогоне Java-тестов: [triage/examples](triage/examples/).
Справочник: [triage/README.md](triage/README.md).

## allure-styleguide

Стайлгайд русскоязычных Allure-отчётов (заголовки, описания, шаги, лейблы, таксономия)
для pytest, JUnit 5, TestNG и allure-playwright: детерминированный линтер и скилл для
агентов. Подробно - [allure-styleguide/README.md](allure-styleguide/README.md).

```bash
make lint-allure                                   # reports/allure-results + исходники tests/
python allure-styleguide/allure-ru/scripts/lint_allure.py path/to/allure-results
python allure-styleguide/allure-ru/scripts/lint_allure.py --src path/to/tests --json
```

Коды выхода: 0 - чисто, 1 - есть находки, 2 - ошибка входа. Линтер на стандартной
библиотеке Python, работает с allure-results любого языка.

## tools

| Файл | |
|---|---|
| `tools/doctor.py` | Python, uv, Docker и Compose, память Docker, диск, RAM, GPU, занятость портов (и здоровье уже поднятых сервисов), выбранный провайдер LLM: ключ, доступность endpoint, наличие модели; рекомендация локальной модели под железо. `--json` для CI |
| `tools/pull-model.sh`, `tools/pull-model.ps1` | скачать модель в контейнер Ollama или в нативный Ollama |
| `tools/models.md` | как выбрать модель под память, что важно для каждого инструмента, GPU на Linux / Windows / macOS |
| `docker-compose.gpu.yml` | NVIDIA GPU для контейнера Ollama |

```
$ make doctor
[OK  ] Docker: сервер 29.2.0
[OK  ] Docker Compose v2: 2.39.4
[OK  ] Свободно на диске: 510.0 ГБ
[OK  ] GPU: NVIDIA, 12.0 ГБ VRAM
[OK  ] Порт 8080: занят: магазин и тренажёр уже запущен
[OK  ] LLM ollama: http://localhost:11434/v1 отвечает, модель qwen2.5:7b-instruct
Локальная модель под это железо: qwen2.5:14b-instruct (12-16 ГБ VRAM)
```

## Конфигурация и провайдеры

Один `.env` в корне читают все инструменты: knowledge (через compose), triage и doctor.
Ключи хранятся только там и не попадают в настройки, трейсы и API.

Провайдеры моделей описаны в одном реестре - [knowledge/config/providers.toml](knowledge/config/providers.toml).
Его читают knowledge, triage, `make doctor` и `make llm-check`: чтобы добавить провайдера,
достаточно дописать секцию в файл, код менять не нужно. Все провайдеры говорят по
OpenAI-совместимому API; если провайдер не понимает какой-то параметр (`stream_options`,
JSON-режим, `temperature`), инструменты сами повторяют запрос без него.

**Оплата рублями** (карта РФ или СБП). Пошагово, со ссылками, где платить и что вписать в `.env`: [docs/ruble-providers.md](docs/ruble-providers.md).

| Провайдер | `LLM_PROVIDER` | Что вписать в `.env` | Бесплатный старт |
|---|---|---|---|
| Yandex AI Studio | `yandex` | `YANDEX_API_KEY`, `YANDEX_FOLDER_ID` | грант 4000 руб. на 60 дней новым пользователям |
| GigaChat (Сбер) | `gigachat` | `GIGACHAT_AUTH_KEY`, сертификат в `certs/` ([certs/README.md](certs/README.md)) | freemium для физлиц (выдают ли новым пользователям после 1.11.2026 - не проверено) |
| Cloud.ru Foundation Models | `cloudru` | `CLOUDRU_API_KEY` | одна модель GigaChat в каталоге помечена бесплатной |
| ProxyAPI: GPT, Claude, DeepSeek | `proxyapi` | `PROXYAPI_API_KEY` | - |
| AITUNNEL | `aitunnel` | `AITUNNEL_API_KEY` | - |
| Polza.ai | `polza` | `POLZA_API_KEY` | - |
| GPTunnel | `gptunnel` | `GPTUNNEL_API_KEY` | - |
| VseGPT (адрес не сверен с официальной документацией) | `vsegpt` | `VSEGPT_API_KEY` | - |

**Бесплатно на своем компьютере:** `ollama`, `lmstudio` - ключ не нужен, см. [Полностью офлайн с Ollama](#полностью-офлайн-с-ollama).

**Зарубежные** (обычно нужна зарубежная карта): `deepseek`, `openai`, `anthropic` (Claude),
`gemini`, `openrouter` (есть бесплатные модели `:free`), `xiaomi` (MiMo), `kimi`, `qwen`,
`zai` (GLM, есть бесплатные модели), `minimax`, `groq` (бесплатный тариф), `mistral`,
`together`, `fireworks`, `xai`. Имена переменных - в `.env.example`.

**Свой адрес:** `custom` + `LLM_BASE_URL`, `LLM_MODEL`, при необходимости `CUSTOM_LLM_API_KEY` -
корпоративный прокси, vLLM, LiteLLM. **Заглушка для тестов и CI:** `fake`.

Справка по всем провайдерам прямо в терминале - `make providers`. После настройки
`.env` проверьте подключение:

```bash
make llm-check            # модель из .env: ответ, JSON-режим (нужен triage), стриминг и токены (нужны knowledge)
make llm-check LIST=1     # плюс список доступных моделей
make llm-check ALL=1      # все провайдеры, для которых в .env есть ключ
```

Модели по умолчанию сверены с документацией провайдеров 5 декабря 2026. Провайдеры
переименовывают модели часто: если `make llm-check` пишет, что модели нет, выберите
другую из списка (`LIST=1`) и впишите в `LLM_MODEL`. Цена запроса в трейсах
считается по `knowledge/config/prices.yaml`; для моделей, которых там нет, цена "неизвестна".

Профили compose:

| Профиль | Сервисы | Команда |
|---|---|---|
| `core` | db, shop, knowledge, knowledge-ui | `make up` |
| `local-llm` | core + ollama | `make up-local` |
| `full` | всё + shop-ref + knowledge-mcp (HTTP) | `make up-full` |
| `ref` | эталонный магазин shop-ref | `docker compose --profile ref up -d` |

Основные переменные (полный список с комментариями - [.env.example](.env.example)):

| Переменная | По умолчанию | |
|---|---|---|
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL` | из пресета | модель для knowledge и triage; выбор в UI "Настройки LLM" приоритетнее |
| `LLM_MODEL_HARD` | из пресета | вторая модель triage (`--escalate`) |
| `LLM_REASONING_EFFORT` | - | `none` для рассуждающих локальных моделей |
| `DOCS_DIR`, `KNOWLEDGE_COLLECTION` | `./product-docs`, `serenity` | что загрузить в пустую базу |
| `EVAL_DIR_HOST` | `./knowledge/eval` | каталог eval-наборов |
| `KNOWLEDGE_EXTRAS` | `ml` | состав образа: `ml ocr`, `ml otel` |
| `OPENAPI_PATH`, `BASE_URL`, `TESTS_DIR`, `TRACKER` | Serenity | проект для triage |
| `OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT` | выключено | экспорт трейсов |
| `SHOP_PORT`, `KNOWLEDGE_PORT`, `KNOWLEDGE_UI_PORT`, `KNOWLEDGE_MCP_PORT`, `OLLAMA_PORT` | 8080, 8000, 8501, 8765, 11434 | порты |
| `API_AUTH_TOKEN` | - | Bearer-токен на API knowledge |

Телеметрии нет: ни один инструмент ничего не отправляет наружу, кроме запросов к
выбранному вами провайдеру модели (и к OTLP-коллектору, если вы его включили).

## Полностью офлайн с Ollama

Офлайн-режим задаётся в `.env`, тогда его видят все инструменты: knowledge, triage и
doctor. Включите блок Ollama из `.env.example`:

```bash
# .env
LLM_PROVIDER=ollama
LLM_MODEL=qwen2.5:7b-instruct
# OLLAMA_CONTEXT_LENGTH=16384     # окно контекста Ollama в контейнере (по умолчанию 16384)
```

```bash
make up-local                         # Ollama в контейнере + модель из LLM_MODEL
```

Если в `.env` остался облачный провайдер, `make up-local` предупредит: knowledge в
контейнере поднимется на Ollama, но triage, doctor и следующий `make up` возьмут
провайдера из `.env`.

После первой загрузки (образы, модель эмбеддингов, модель Ollama) сеть не нужна:
эмбеддинги локальные (`BAAI/bge-m3` в томе `hf-cache`), модели - в томе `ollama-models`.

| Платформа | Рекомендация |
|---|---|
| Linux + NVIDIA | `docker compose -f docker-compose.yml -f docker-compose.gpu.yml --profile local-llm up -d` |
| macOS Apple Silicon | Docker не видит GPU: нативный Ollama (`brew install ollama`), в `.env` - `LLM_PROVIDER=ollama`, `OLLAMA_URL=http://host.docker.internal:11434/v1`, затем `make up` |
| Windows | Docker Desktop + WSL2 и драйвер NVIDIA - тот же GPU-override; без GPU - модель 3B или облако |
| Только CPU | работает: 3B - быстро, 7B - секунды на ответ после прогрева |

triage на хосте ходит в тот же контейнер Ollama (порт `OLLAMA_PORT`). Окно контекста
контейнера - 16384 токенов (`OLLAMA_CONTEXT_LENGTH`); у Ollama по умолчанию оно 2048,
и длинные промпты молча обрезаются - для нативного Ollama запускайте сервер с
`OLLAMA_CONTEXT_LENGTH=16384`. Выбор модели под память - [tools/models.md](tools/models.md).

## Инструменты на своём проекте

Serenity - только пример по умолчанию. Для своего проекта меняется конфиг, не код.

> 📚 Для команды: [что взять из Workbench и когда](docs/textbook/artifacts-catalog.md) · [политика использования AI на примере Serenity](docs/textbook/ai-policy.md): какие документы можно в облако, какие только в Ollama.

**knowledge** - свои документы:

```bash
# вариант 1: автозагрузка в пустую базу при старте
echo "DOCS_DIR=/path/to/your/docs" >> .env
echo "KNOWLEDGE_COLLECTION=my-project" >> .env
make down
docker compose volumes          # имена томов проекта (префикс - имя compose-проекта, по умолчанию qaguru-workbench)
docker volume rm qaguru-workbench_knowledge-storage qaguru-workbench_knowledge-documents
make up

# вариант 2: загрузка в работающий стенд
cd knowledge && uv run knowledge ingest /path/to/your/docs --collection my-project
```

Экспорт из Confluence (Space Settings -> Export -> HTML), Jira (Export -> CSV all fields),
`openapi.json` вашего сервиса, markdown и PDF - всё в один каталог. Свои eval-наборы -
`EVAL_DIR_HOST=/path/to/sets` или `knowledge eval my-set.yaml`.

**triage** - свой OpenAPI, тесты и трекер:

```bash
# .env
OPENAPI_PATH=/path/to/openapi.yaml
TESTS_DIR=/path/to/project/src/test/java
BASE_URL=https://staging.example.com
TRACKER=jira
JIRA_URL=https://company.atlassian.net
JIRA_PROJECT=QA
JIRA_USER=you@company.com
JIRA_TOKEN=...
```

```bash
cd triage && uv run triage /path/to/project/build/allure-results
```

**Линтер Allure** - `lint_allure.py` по allure-results любого языка или `--src` по
исходникам pytest. **MCP** - подключите к агенту в своём репозитории (раздел
[MCP-сервер](#mcp-сервер)): агент будет искать по документам вашего проекта.

## Команды

| make | PowerShell / без make | |
|---|---|---|
| `make up` | `docker compose --profile core up -d --build --wait` | магазин + knowledge |
| `make up-local` | `docker compose --profile local-llm up -d --build --wait; .\tools\pull-model.ps1` (в `.env` - `LLM_PROVIDER=ollama`) | + Ollama |
| `make up-full` | `docker compose --profile full up -d --build --wait` | всё |
| `make down` | `docker compose --profile full --profile ref down` | остановить (данные в томах) |
| `make doctor` | `py tools\doctor.py` | проверка окружения |
| `make llm-check` | `py tools\llm_check.py` (`--list`, `--all`, `--provider yandex`) | проверка подключения к модели |
| `make providers` | `py tools\llm_check.py --providers` | все провайдеры: оплата, бесплатный старт, переменные |
| `make test` | `cd tests; $env:SERENITY_URL="http://localhost:8080"; uv run pytest --alluredir=..\reports\allure-results --junitxml=..\reports\junit.xml` | эталонные тесты |
| `make test-polygon` | `cd tests; uv run pytest -m polygon --alluredir=..\reports\polygon-results` | полигон красных тестов |
| `make report` | `allure serve reports\allure-results` | Allure-отчёт (нужен Allure CLI) |
| `make lint-allure` | `py allure-styleguide\allure-ru\scripts\lint_allure.py reports\allure-results` | линтер оформления (без отчёта - только исходники `tests/`) |
| `make triage` | `cd triage; uv run triage ..\reports\allure-results` | триаж |
| `make triage-compare OLD=a NEW=b` | `cd triage; uv run triage compare a b` | сравнение прогонов |
| `make kb-status` / `kb-ingest` / `kb-eval` / `kb-ask Q=...` | `cd knowledge; uv run knowledge status` ... | knowledge CLI |
| `make mcp` | `cd knowledge; uv run knowledge-mcp` | MCP по stdio |
| `make test-tools` / `make lint` | `cd knowledge; uv sync --extra server --extra ui --extra otel --group dev; uv run pytest` | тесты инструментов |

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)): ruff, тесты knowledge и
triage на фейковой модели без сети и ключей, линтер Allure по `tests/`, сборка трёх
образов, smoke - тренажёр из исходников и `tests/` на чистой сборке (всё зелёное) и
на сборке с дефектами (красные ровно 3 эталонных теста, перечисленные в
[Быстром старте](#что-открыть)), триаж этого прогона.

## Troubleshooting

| Симптом | Причина | Что сделать |
|---|---|---|
| `make up` падает: `port is already allocated` | порт занят другим приложением | `make doctor` покажет какой; задайте `SHOP_PORT`, `KNOWLEDGE_PORT`, ... в `.env` |
| knowledge долго не становится healthy при первом старте | качается модель эмбеддингов `BAAI/bge-m3` (~2 ГБ) | `docker compose logs -f knowledge`; повторные старты быстрые |
| "API-ключ для провайдера ... не задан" или "не хватает настроек" | нет ключа или другой переменной в `.env` | впишите, что названо в сообщении, `make llm-check`, затем `docker compose --profile core up -d knowledge` |
| Не получается оплатить DeepSeek или OpenAI из России | зарубежная карта | провайдеры с оплатой рублями: [docs/ruble-providers.md](docs/ruble-providers.md) |
| GigaChat: ошибка сертификата | нет сертификата НУЦ Минцифры | [certs/README.md](certs/README.md) |
| `make llm-check`: модели нет в списке | провайдер переименовал модель | `make llm-check LIST=1`, впишите имя в `LLM_MODEL` |
| "Ollama недоступен" | профиль `local-llm` не поднят или нативный Ollama на другом адресе | `make up-local` или `OLLAMA_URL` в `.env` |
| "Модель ... не найдена" (Ollama) | модель не скачана | `bash tools/pull-model.sh <модель>` |
| В UI одна модель, а в `.env` другая | выбор в "Настройки LLM" сохраняется и важнее `.env` | поменяйте в UI или сбросьте сохранённые настройки: `docker compose exec knowledge rm /app/storage/settings.json && docker compose restart knowledge` |
| triage: "Промпт не помещается в окно модели" | маленькое окно контекста локальной модели | `TRIAGE_CONTEXT_CHARS=6000`, `--no-enrich` или `OLLAMA_CONTEXT_LENGTH=16384` |
| triage: JSON обрезан / пустой ответ | рассуждающая модель тратит токены на "мысли" | `LLM_REASONING_EFFORT=none` |
| "Ответ в документах не найден", хотя ответ есть | документ не проиндексирован или факт разрезан | статус на странице "Документы", страница "Поиск", `knowledge trace show <id>` |
| Скан или картинка не индексируется | OCR не входит в базовый образ | `KNOWLEDGE_EXTRAS="ml ocr" docker compose build knowledge` |
| macOS: локальная модель очень медленная | Docker не видит GPU Apple Silicon | нативный Ollama + `OLLAMA_URL` |
| `make test`: connection refused | магазин не поднят или другой порт | `make up`, `SHOP_URL=http://localhost:<порт> make test` |
| MCP: агент не видит инструменты | backend не запущен или неверный путь в `--directory` | `make kb-status`; путь - абсолютный, к каталогу `knowledge` |

Подробнее: [knowledge/docs/troubleshooting.md](knowledge/docs/troubleshooting.md).

## Происхождение

Workbench собран из четырёх открытых репозиториев; код перенесён и доработан под
общий стенд, Serenity и работу на проекте пользователя.

| Часть | Источник | Лицензия источника | Что взято |
|---|---|---|---|
| `knowledge/` | [yugoru/QA_RAG_Studio](https://github.com/yugoru/QA_RAG_Studio) | MIT | backend целиком: лоадеры, чанкование, гибридный поиск, reranker, doc2query, контекстное обогащение, семантический кэш, детектор противоречий, трейсы, eval, фейки; Streamlit-экраны |
| `knowledge/generators/`, `tools/` | [yugoru/qa-ai-lab](https://github.com/yugoru/qa-ai-lab) | MIT | реестр и промпты генераторов, doctor, скрипты загрузки моделей, каталог моделей и GPU |
| `triage/` | [yugoru/aiqa-triage](https://github.com/yugoru/aiqa-triage) | файла лицензии нет | анализатор: parse, enrich, triage, group, export; схема вердикта, промпт |
| `allure-styleguide/` | [yugoru/allure-styleguide-ru](https://github.com/yugoru/allure-styleguide-ru) | MIT по README, файла лицензии нет | как есть |

Атрибуция - в [NOTICE](NOTICE).

## Лицензия

[MIT](LICENSE).
