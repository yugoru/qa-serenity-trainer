# Eval как ворота в CI (пример)

Это пример, а не часть CI этого репозитория. Скопируй его в свой проект как
`.github/workflows/rag-eval-gate.yml` и подставь свои пути.

Идея: на каждый pull request гоняем один и тот же eval-набор, сравниваем отчёт
с эталонным (`eval/baseline.json`, лежит в репозитории) и блокируем слияние,
если метрика качества упала больше порога.

```yaml
name: rag-eval-gate

on:
  pull_request:
    paths: ["knowledge/**", "product-docs/**"]

jobs:
  eval:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5

      # backend с фейковой моделью поднимаем так же, как в тестах,
      # либо подключаем свой стенд через KNOWLEDGE_URL
      - name: Запустить backend
        run: |
          cd knowledge
          uv sync --frozen --extra server --extra ml
          uv run uvicorn backend.app.main:app --port 8000 &
          sleep 20

      - name: Загрузить документы и прогнать eval
        env:
          KNOWLEDGE_URL: http://localhost:8000
        run: |
          make kb-ingest
          cd knowledge
          uv run --frozen knowledge eval serenity --repeat 1 --json --out ../new.json

      - name: Ворота
        run: make kb-eval-gate BASE=eval/baseline.json NEW=new.json MAX_DROP=0.05

      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: eval-report
          path: new.json
```

Как это работает:

- `knowledge eval compare` печатает метрики, изменённые настройки, сломавшиеся
  и починившиеся кейсы;
- код выхода 1, если одна из метрик качества (hit rate, покрытие ключевых слов,
  точность отказов, доля пройденных) упала больше чем на `MAX_DROP`;
- задержка и стоимость только показываются, на код выхода не влияют.

Эталон `baseline.json` обновляй осознанно: отдельным коммитом, после ревью
изменения, которое сдвинуло метрики.
