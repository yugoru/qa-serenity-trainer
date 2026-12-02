# Модель и GPU: короткая справка

Все инструменты говорят с моделью через OpenAI-совместимый API, поэтому
локальная модель (Ollama, LM Studio) и облако взаимозаменяемы: меняется
`LLM_PROVIDER` / `LLM_MODEL` в `.env`, код - нет. `make doctor` измеряет
RAM / VRAM / диск и предлагает модель под ваше железо.

## Сколько памяти нужно

Для квантизации Q4_K_M (её Ollama скачивает по умолчанию):

```
память ~ параметры_в_млрд x 0.6 ГБ + 10-20% на контекст
```

| Доступно (VRAM, без GPU - свободная RAM) | Разумный размер | Пример тега Ollama |
|---|---|---|
| 8 ГБ | до 3-4B | `qwen2.5:3b-instruct`, `llama3.2:3b` |
| 12 ГБ | до 7-8B | `qwen2.5:7b-instruct` (по умолчанию), `llama3.1:8b` |
| 16 ГБ | до 12-14B | `qwen2.5:14b-instruct`, `gemma3:12b` |
| 24 ГБ | до 27-32B | `qwen2.5:32b-instruct` |
| 48 ГБ+ | 70B | `llama3.3:70b` |

Теги в реестре меняются: перед загрузкой проверьте <https://ollama.com/library>.
Для русского языка стабильно хороши семейства Qwen и Gemma.

## Что важно для инструментов

| Инструмент | Требование к модели |
|---|---|
| knowledge: ответы по документам | следование инструкции "отвечай только по фрагментам"; 7B+ |
| knowledge: генераторы | длинный структурированный вывод; 7B+, лучше 14B |
| triage | JSON-режим (`response_format`); мелкие модели чаще ломают схему - анализатор переспрашивает, но качество вердиктов растёт с размером; `--escalate` отправляет спорные во вторую модель (`LLM_MODEL_HARD`) |

- **Рассуждающие модели** (gemma4, qwen3, deepseek-reasoner) тратят токены на
  "мысли" до ответа: JSON обрезается, ответы медленные. Для Ollama задайте
  `LLM_REASONING_EFFORT=none` в `.env` - параметр уходит в API как `reasoning_effort`.
- **Контекст.** Окно Ollama по умолчанию - 2048 токенов: промпт ассистента с
  фрагментами (до 8000 символов), генераторы с документами и пакет триажа
  (до 12000 символов) в него НЕ помещаются, и Ollama молча обрезает начало промпта.
  Контейнер `ollama` из compose запускается с `OLLAMA_CONTEXT_LENGTH=16384`
  (меняется в `.env`); нативному Ollama задайте то же при запуске:
  `OLLAMA_CONTEXT_LENGTH=16384 ollama serve`. Окно 16k для 7B-модели добавляет
  около 1 ГБ памяти; если её мало - уменьшите окно и `TRIAGE_CONTEXT_CHARS`.
- **Стоимость.** Для облака цена запроса считается по `knowledge/config/prices.yaml`;
  локальные провайдеры - 0.

## GPU

| Платформа | Как ускорить |
|---|---|
| Linux + NVIDIA | NVIDIA Container Toolkit, затем `docker compose -f docker-compose.yml -f docker-compose.gpu.yml --profile local-llm up -d`; проверка: `docker compose logs ollama \| grep -i gpu` |
| Windows + NVIDIA | Docker Desktop на WSL2 и свежий драйвер NVIDIA; тот же override `docker-compose.gpu.yml` |
| macOS Apple Silicon | Docker не видит Metal: ставьте Ollama нативно (`brew install ollama` или установщик), `ollama pull qwen2.5:7b-instruct`, в `.env` - `LLM_PROVIDER=ollama`; knowledge в Docker ходит на хост через `OLLAMA_URL=http://host.docker.internal:11434/v1` в `.env`, triage - на `localhost:11434` сам |
| AMD (Linux) | образ `ollama/ollama:<версия>-rocm` и проброс `/dev/kfd`, `/dev/dri`; поддерживаются не все карты |
| Без GPU | работает: 3B - быстро, 7B - десятки секунд на ответ; при нехватке RAM - облачный провайдер |

## Скачать модель

```bash
bash tools/pull-model.sh qwen2.5:7b-instruct      # macOS / Linux / WSL2
.\tools\pull-model.ps1 qwen2.5:7b-instruct        # Windows PowerShell
```

Скрипт качает в контейнер `ollama` (если поднят профиль `local-llm`), иначе - в
нативный Ollama. Модели лежат в томе `ollama-models` и переживают перезапуск.
