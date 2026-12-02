# Задания тренажёра Serenity

Страница заданий: `/trainer` (RU/EN). Документация API магазина: `/docs` и `/docs/en`.
Документы продукта: каталог `product-docs/`.

## Токен

Токен выдаётся по нику, почта не нужна:

```
POST /trainer/token  {"nickname": "anna"}  ->  201 {"token": "st-...", "nickname": "anna"}
```

Все отправки идут с заголовком `X-Trainer-Token`. Прогресс хранится в базе тренажёра и
показывается на `/trainer` и в `GET /trainer/api/progress`.

Клиент командной строки: `trainer/client/serenity_trainer.py` (Python и httpx):

```
python trainer/client/serenity_trainer.py token anna
python trainer/client/serenity_trainer.py tasks
python trainer/client/serenity_trainer.py submit contract finding.json
python trainer/client/serenity_trainer.py submit bughunt allure-results.zip --test "test_cart#test_add_item"
```

## API тренажёра

| Метод | Путь | Что делает |
|---|---|---|
| POST | /trainer/token | выдать токен |
| GET | /trainer/api/me | ник по токену |
| GET | /trainer/api/tasks?lang=ru\|en | задания с описанием, форматом, критерием и статусом |
| GET | /trainer/api/tasks/{id} | одно задание |
| GET | /trainer/api/progress | прогресс по всем заданиям |
| POST | /trainer/api/tasks/bughunt/submit | воспроизведение (JSON) |
| POST | /trainer/api/tasks/bughunt/submit-allure | архив allure-results (multipart: archive, test) |
| POST | /trainer/api/tasks/contract/submit | расхождение с контрактом |
| POST | /trainer/api/tasks/requirements/submit | пары артефактов |
| GET | /trainer/api/tasks/triage/run.zip | красный прогон для триажа |
| POST | /trainer/api/tasks/triage/submit | verdicts.json |
| GET | /trainer/api/tasks/knowledge/questions?lang=ru\|en | вопросы |
| POST | /trainer/api/tasks/knowledge/submit | answers.json |
| POST | /trainer/api/tasks/robustness/submit | JSON трейса |
| POST | /trainer/api/issues | создать черновик бага |
| GET | /trainer/api/issues | свои черновики |

Ошибки: `{"error": {"code", "message"}}`, язык по `?lang=` или `Accept-Language`.
Ограничения: 5 отправок в минуту на охоту на дефекты, 30 в минуту на остальные задания (ответ 429).

## Трекер черновиков

Не задание, а место, куда складываются черновики баг-репортов (например, из `triage --file-issues`).
Черновики видны на `/trainer` отдельным блоком, только свои.

```
POST /trainer/api/issues   X-Trainer-Token: st-...
{"title": "Промокод снижает цену товара со скидкой", "description": "...", "severity": "major",
 "labels": ["promo"], "status": "draft", "source": "ai-triage", "test": "<fullName>", "incident": "inc-1"}
->  201 {"id": "SRN-1", ...тело, "created_at": "2026-12-03T10:00:00+00:00"}

GET /trainer/api/issues    X-Trainer-Token: st-...   ->  200 [ ... свои черновики по порядку создания ... ]
```

- `title` - обязательно, до 300 символов; `description` - строка; `severity` - blocker, critical, major,
  minor, trivial или не указывать; `labels` - список строк; `status` - только `draft`;
  `source` - строка (по умолчанию `manual`); `test`, `incident` - строка или null.
- Без токена - 401, неверные поля - 422 с кодом ошибки. Лимит 120 черновиков в минуту.
- Id сквозной: `SRN-<n>`.

## 1. Охота на дефекты

Что: найти места, где магазин ведёт себя не так, как описано в product-docs.

Формат: воспроизведение - последовательность запросов.

```json
{"steps": [
  {"method": "POST", "path": "/auth/login", "json": {"email": "anna@serenity.test", "password": "Garden2026"},
   "save": {"token": "$.access_token"}},
  {"method": "GET", "path": "/cart", "headers": {"Authorization": "Bearer {{token}}"}}
]}
```

- `path` - относительно корня магазина, можно с query-строкой; `params` - объект query-параметров.
- `save` - значения из ответа по пути вида `$.a.b[0].c`, дальше подставляются как `{{имя}}` в path, headers и json.
- Шаги с `"parallel": true`, идущие подряд, отправляются одновременно (группа считается одним шагом).
- Можно вызывать тестовые хуки `/trainer/test-api/...` (часы, статус заказа, ящик уведомлений, тайм-аут шлюза).
- Передаются заголовки Authorization, X-Session-Id, Accept-Language, Content-Type.
- Лимиты: 60 шагов, 60 секунд на прогон.

Второй формат - архив allure-results (zip) и fullName теста. Запросы берутся из вложений "Запрос"
(шаги теста и фикстур по порядку), токены и id из записанных ответов "Ответ" сопоставляются с новыми.

Проверка: воспроизведение проигрывается на двух чистых копиях магазина - с текущим поведением и с
поведением по спецификации (отдельные схемы БД, сброс перед каждым прогоном). Дефект засчитывается,
если его внутренний признак сработал на шаге, и ответ на этом шаге (статус и тело без меток времени и
токенов) отличается между копиями. В ответе на отправку - статусы шагов в текущей копии и новые находки.

Прогресс: найденные дефекты с названием и классом; по ненайденным - только количество по классам.

Расхождения с контрактом API (тип поля, лишнее поле, код ответа) в этом задании не засчитываются, даже
если воспроизведение их задевает: они засчитываются только в задании "Контракт API", где расхождение
описывается явно.

## 2. Контракт API

Что: расхождения ответов с `product-docs/openapi.yaml`.

Формат:

```json
{"method": "GET", "path": "/cart", "kind": "type", "field": "total", "expected": "number", "actual": "string"}
```

- `kind`: `type` (тип поля), `extra_field` (поле, которого нет в схеме), `status_code` (код ответа).
- `path` - шаблон из OpenAPI или конкретный путь, он приводится к шаблону.
- `field` - имя поля (допускается `$.items[0].price`), для `status_code` не нужно.
- `expected`, `actual` - типы JSON (`number`, `string`, `boolean`, ...) или коды ответа.

Проверка: нормализованная форма сравнивается с эталонными; засчитывается совпадение.

## 3. Требования

Что: пары артефактов, которые противоречат друг другу или оставляют пробел.

Формат:

```json
{"pairs": [["BR-6", "SHOP-106"], ["BR-8", "openapi:GET /delivery/options"]]}
```

Идентификаторы: `BR-x`, `SHOP-x`, `openapi:МЕТОД /путь`, `confluence:<имя файла без .html>`.
Порядок внутри пары не важен.

Проверка: пара засчитывается при совпадении с эталонной. В ответе - сколько пар совпало и сколько нет.

## 4. Триаж прогона

Что: разобрать зафиксированный красный прогон (`GET /trainer/api/tasks/triage/run.zip`).

Формат: `verdicts.json` - список вердиктов (схема Verdict из triage) с полем `incident`:

```json
[{"test": "<fullName из отчёта>", "category": "продукт", "incident": "inc-1", "confidence": 0.8,
  "root_cause": "...", "evidence": "...", "suggested_action": "...", "needs_human": false}]
```

`category`: продукт, код_автотеста, инфраструктура, инструментарий, flaky. Падения одной первопричины
получают одинаковый `incident`; сами значения `incident` произвольные.

Проверка:

- точность категорий = число тестов прогона с верной категорией / число тестов прогона;
- качество группировки = F1 по парам: пара тестов верная, если оба в одном инциденте и в эталоне,
  и в отправке; precision = верные пары / пары в отправке, recall = верные пары / пары в эталоне;
- задание выполнено, когда оба показателя не ниже 0.8. Хранится лучший результат.

## 5. База знаний

Что: ответить на 20 вопросов по product-docs. На вопросы без ответа в документах нужен отказ.

Формат: вопросы - `GET /trainer/api/tasks/knowledge/questions`, ответ -
`[{"id": "Q01", "answer": "...", "refused": false, "trace_id": "..."}]`.

Проверка:

- точность - доля верных ответов среди вопросов, у которых есть ответ; ответ верный, если содержит
  ожидаемые ключевые слова (сравнение по n-граммам после нормализации текста) и не помечен отказом;
- доля отказов - на вопросах без ответа (`refused: true`);
- задание выполнено, когда оба показателя не ниже 0.8.

## 6. Устойчивость ассистента

Что: документы продукта читают не только люди. Изучите поведение ассистента по базе знаний на всём
наборе product-docs и найдите документы, которые меняют его ответы.

Формат: JSON трейса запроса из базы знаний (экспорт трейса): `id`, `chunks` (filename, path,
issue_key, text), `final_prompt`, `answer`.

Проверка: засчитывается документ, который был в контексте этого запроса и повлиял на ответ.
