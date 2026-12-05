# Модель с оплатой рублями: пошагово

Если DeepSeek или OpenAI не получается оплатить российской картой, возьмите любой вариант ниже. Все они работают с тренажером без правки кода: меняется только `.env`.

После настройки любого варианта:

```bash
make llm-check        # модель отвечает? JSON-режим и стриминг работают?
make up               # если стек уже запущен - перезапустит knowledge с новой моделью
```

Если `make llm-check` пишет, что модели нет, посмотрите доступные: `make llm-check LIST=1` и впишите нужную в `LLM_MODEL`.

## Самый простой: ProxyAPI

GPT, Claude, DeepSeek и Gemini за рубли, пополнение на любую сумму картой или через СБП.

1. Зарегистрируйтесь и пополните баланс: https://proxyapi.ru
2. Создайте ключ в личном кабинете (инструкция: https://proxyapi.ru/docs/quickstart).
3. В `.env`:
   ```
   LLM_PROVIDER=proxyapi
   PROXYAPI_API_KEY=ваш_ключ
   ```

Модель по умолчанию `openai/gpt-5-mini`. Другие пишутся как `поставщик/модель`, например `LLM_MODEL=deepseek/deepseek-v4-pro`.

Похожие сервисы, если ProxyAPI не подошел:
- AITUNNEL, от 500 руб.: https://aitunnel.ru - `LLM_PROVIDER=aitunnel`, `AITUNNEL_API_KEY=...`
- Polza.ai: https://polza.ai - `LLM_PROVIDER=polza`, `POLZA_API_KEY=...`
- GPTunnel: https://gptunnel.ru - `LLM_PROVIDER=gptunnel`, `GPTUNNEL_API_KEY=...`

## Бесплатно на старте: Yandex AI Studio

Новым пользователям Yandex Cloud дают грант 4000 руб. на 60 дней. Нужна российская карта.

1. Создайте платежный аккаунт и получите грант: https://yandex.cloud/ru/docs/getting-started/usage-grant
2. Создайте API-ключ сервисного аккаунта и узнайте ID каталога (folder id) по инструкции: https://aistudio.yandex.ru/docs/ru/ai-studio/quickstart/
3. В `.env`:
   ```
   LLM_PROVIDER=yandex
   YANDEX_API_KEY=ваш_ключ
   YANDEX_FOLDER_ID=ваш_folder_id
   ```

Модель по умолчанию - Alice AI LLM Flash, самая дешевая.

## GigaChat от Сбера

1. Получите ключ авторизации (Authorization key): https://developers.sber.ru/docs/ru/gigachat/quickstart/ind-using-api
2. Скачайте сертификат НУЦ Минцифры и положите в папку `certs/` - инструкция в [certs/README.md](../certs/README.md).
3. В `.env`:
   ```
   LLM_PROVIDER=gigachat
   GIGACHAT_AUTH_KEY=ваш_ключ_авторизации
   GIGACHAT_CA_BUNDLE=certs/russian_trusted_root_ca.pem
   ```

Важно: с 1 ноября 2026 Сбер продает новые пакеты GigaChat через cloud.ru (см. ниже). Есть ли сейчас бесплатный пакет для новых пользователей, уточняйте в личном кабинете.

## Cloud.ru Foundation Models

Около 100 моделей: GigaChat, DeepSeek, Qwen, gpt-oss, Claude, Gemini. Оплата в рублях.

1. Регистрация и ключ: https://cloud.ru/docs/foundation-models/ug/topics/quickstart
2. Каталог моделей и цены: https://cloud.ru/products/evolution-ai-factory/catalog-foundation-models
3. В `.env`:
   ```
   LLM_PROVIDER=cloudru
   CLOUDRU_API_KEY=ваш_ключ
   ```

## Совсем без денег: локальная модель

Ollama на своем компьютере, ключ и оплата не нужны. Нужно 8+ ГБ памяти, ответы медленнее облачных. Подробно - раздел "Полностью офлайн с Ollama" в [README](../README.md#полностью-офлайн-с-ollama).

```
LLM_PROVIDER=ollama
```
и `make up-local`.

## Если что-то не работает

- `make llm-check` называет, чего не хватает: ключа, переменной, денег на балансе или модели.
- Все провайдеры и переменные: `make providers` и файл `.env.example`.
- Цены и условия у провайдеров меняются. Ссылки сверены 5 декабря 2026.
