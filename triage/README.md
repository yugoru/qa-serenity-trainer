# triage

ИИ-триаж падений автотестов: по отчёту прогона (junit.xml или allure-results любого
языка) каждому падению ставится диагноз - категория, первопричина, улики, действие;
падения одной причины склеиваются в инцидент; спорные помечаются для человека;
уверенные превращаются в черновики багов. Работает на любом проекте: спецификация,
исходники тестов и трекер задаются конфигом, Serenity - пример по умолчанию.

Общий обзор - в [README репозитория](../README.md#triage). Здесь - справочник.

## Конвейер

```mermaid
flowchart LR
    R[junit.xml / каталог junit /<br>allure-results] --> P[parse]
    P --> E[enrich:<br>код теста, setup,<br>контракт OpenAPI]
    E --> C{кэш по<br>отпечатку}
    C -->|есть| G
    C -->|нет| T[triage:<br>модель + JSON-схема<br>+ Pydantic]
    T --> G[group:<br>инциденты]
    G --> X[export:<br>verdicts.json, triage.md,<br>triage.html, issues.json]
    X -.->|--file-issues| K[трекер]
```

| Стадия | Кто | Что делает |
|---|---|---|
| parse | код | падения из JUnit (pytest, Gradle, Maven) или Allure; перезапуски Allure сворачиваются, "прошёл при другой попытке" сохраняется |
| enrich | код | код упавшего теста (Python, Java, Kotlin) из `TESTS_DIR`; код фикстуры (pytest) или `@BeforeEach`/`@BeforeAll` (JUnit/TestNG) из стека; описания эндпоинтов из `OPENAPI_PATH`, упомянутых в коде, трейсбеке и шагах Allure |
| triage | модель | вердикт строго по схеме `analyzer/schema.py`; JSON-режим + Pydantic-валидация, повтор при браке схемы, обрезке и пустом ответе; `--escalate` - спорные во вторую модель |
| group | код | инцидент = категория + нормализованная первая строка ошибки (числа, id, время убраны) |
| export | код | артефакты, черновики багов только для уверенных (>= 0.6) и не спорных |

Категории: `продукт`, `код_автотеста`, `инфраструктура`, `инструментарий`, `flaky`.

## Запуск

```bash
cd triage
uv run triage ../reports/allure-results          # отчёт make test
uv run triage path/to/build/test-results/test     # Gradle
uv run triage path/to/target/surefire-reports     # Maven
uv run triage report.xml                          # один junit.xml
```

Из корня: `make triage` (по `reports/allure-results`), `make triage ARGS="--escalate"`.
Windows PowerShell: `cd triage; uv run triage ..\reports\allure-results`.

| Флаг | |
|---|---|
| `--dump-context` | напечатать пакеты контекста и выйти, модель не вызывается |
| `--no-enrich` | без кода теста и контракта (только отчёт) |
| `--escalate` | спорные (needs_human или confidence < 0.6) переспросить моделью `LLM_MODEL_HARD` |
| `--file-issues` | завести черновики в трекер `TRACKER` |
| `--no-cache` | не брать вердикты из кэша |
| `--out DIR` | каталог артефактов (по умолчанию `triage/output`) |
| `--openapi PATH`, `--tests-dir DIR`, `--tracker T` | переопределить конфиг |
| `--provider P`, `--model M` | переопределить модель |

### Сравнение прогонов

```bash
uv run triage compare <прошлый прогон> <текущий прогон> [--out DIR]
```

Аргументы - отчёты (junit/allure) или `verdicts.json` прошлого триажа. Результат -
`compare.md` и `compare.json`: **новые падения**, **починилось**, **повторяются**.
Сравнение детерминированное, по отпечатку падения (тест + класс исключения +
нормализованная ошибка), модель не нужна. Если тест упал в обоих прогонах, но
по-другому - он в "новых" с пометкой "раньше падал с другой ошибкой". Сравнивайте
прогоны одного формата: имена тестов в JUnit и Allure различаются.

### Кэш вердиктов

Повторное падение с тем же отпечатком в модель не отправляется - вердикт берётся из
`.triage-cache/verdicts.json` (`TRIAGE_CACHE`). Ключ кэша включает модель, хэш
промпта и режим enrich: смена любого из них - новый вызов. Сброс - удалить файл
или `--no-cache`. В сводке видно, сколько вердиктов взято из кэша.

## Артефакты

| Файл | |
|---|---|
| `verdicts.json` | список вердиктов: поля `Verdict` (`test`, `category`, `confidence`, `root_cause`, `evidence`, `suggested_action`, `needs_human`, `draft_bug_title`) + `incident` (общий у падений одной причины) + `fingerprint` |
| `triage.md` | сводка по категориям и инцидентам |
| `triage.html` | то же, самодостаточная страница с фильтром по категориям |
| `issues.json` | черновики багов по инцидентам |

`test` - имя теста как в отчёте: для Allure - `fullName`, для JUnit - `classname.name`.
Пример на настоящем Gradle-прогоне: [examples/sample-output](examples/sample-output/triage.md)
(отчёты - [examples/reports](examples/reports), Java-проект - [examples/java-junit](examples/java-junit)).

## Конфигурация

Переменные окружения или `.env` (ищется от текущего каталога вверх, затем в корне
репозитория - тот же `.env`, что у knowledge). Относительные пути - от `triage/`.

| Переменная | По умолчанию | |
|---|---|---|
| `OPENAPI_PATH` | `../product-docs/openapi.yaml` | спецификация (yaml или json); нет файла - без контрактов |
| `BASE_URL` | `http://localhost:8080` | адрес системы под тестом |
| `TESTS_DIR` | `../tests` | исходники тестов; несколько - через `:` (Windows `;`) |
| `TRACKER` | `none` | `none` \| `serenity` \| `http` \| `jira` |
| `ISSUES_URL` | - | для `http` (для `serenity` - `${BASE_URL}/trainer/api/issues`) |
| `TRAINER_TOKEN` | - | для `serenity`: токен тренажёра (`POST /trainer/token`), уходит в `X-Trainer-Token`; черновики видны на `/trainer` |
| `JIRA_URL`, `JIRA_PROJECT`, `JIRA_USER`, `JIRA_TOKEN` | - | Jira REST API v2, задача типа Bug |
| `LLM_PROVIDER` | `deepseek` | любой провайдер из реестра `knowledge/config/providers.toml` (общий с knowledge; справка - `make providers`) |
| `LLM_MODEL`, `LLM_MODEL_HARD` | из реестра | модель и модель для `--escalate` |
| `LLM_BASE_URL`, `LLM_API_KEY` | из реестра | переопределение адреса и ключа |
| `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY` | - | ключи провайдеров |
| `TRIAGE_OLLAMA_URL` | - | адрес Ollama для triage, если `LLM_BASE_URL` в `.env` указывает на адрес для контейнеров |
| `LLM_MAX_TOKENS` | 1800 | лимит ответа на вердикт |
| `LLM_REASONING_EFFORT` | - | `none` для рассуждающих локальных моделей |
| `TRIAGE_CONTEXT_CHARS` | 12000 | бюджет пакета контекста; для локальных моделей с окном 4k - 6000 |
| `TRIAGE_OUT`, `TRIAGE_CACHE` | `output`, `.triage-cache/verdicts.json` | |
| `PRICES_FILE` | `../knowledge/config/prices.yaml` | таблица цен для сводки расхода |

`LLM_PROVIDER=fake` - детерминированная заглушка по простым правилам: проверка
конвейера без сети и ключей (CI, демо), не замена модели.

### Свой проект

```bash
# .env
OPENAPI_PATH=/path/to/your/openapi.json
TESTS_DIR=/path/to/your/project/src/test/java
BASE_URL=https://staging.example.com
TRACKER=jira
JIRA_URL=https://company.atlassian.net
JIRA_PROJECT=QA
JIRA_USER=you@company.com
JIRA_TOKEN=...
```

```bash
uv run triage /path/to/your/project/build/allure-results
```

## Файлы

| Файл | |
|---|---|
| `analyzer/cli.py` | командная строка, конвейер |
| `analyzer/config.py` | конфиг проекта; провайдеры - из общего реестра `knowledge/config/providers.toml` |
| `analyzer/parse.py` | JUnit и Allure |
| `analyzer/enrich.py` | код теста, setup, контракты, пакет контекста |
| `analyzer/llm.py` | клиент OpenAI-совместимого API с валидацией и повторами |
| `analyzer/prompt.md` | промпт триажа |
| `analyzer/schema.py` | схема вердикта |
| `analyzer/group.py` | отпечатки, инциденты, сравнение прогонов |
| `analyzer/cache.py` | кэш вердиктов |
| `analyzer/export.py` | md, html, issues, трекеры |
| `analyzer/fake.py` | заглушка модели |

## Тесты

```bash
uv run pytest -q      # на фейковой модели, без сети
uv run ruff check .
```

Фикстуры - настоящие отчёты Gradle и allure-junit5 по `examples/java-junit`
(пересобрать: `cd examples/java-junit && gradle test` при запущенном магазине) и
небольшие pytest-отчёты в `tests/fixtures`.
