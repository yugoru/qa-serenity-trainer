#!/usr/bin/env bash
# Скачать модель в Ollama: в контейнер (профиль local-llm), иначе - в нативный Ollama.
#   bash tools/pull-model.sh [модель]        по умолчанию qwen2.5:7b-instruct
set -euo pipefail

MODEL="${1:-qwen2.5:7b-instruct}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/docker-compose.yml" --profile local-llm)

if command -v docker >/dev/null 2>&1 && [ -n "$("${COMPOSE[@]}" ps -q ollama 2>/dev/null)" ]; then
  echo "-> ollama pull $MODEL (контейнер ollama)"
  "${COMPOSE[@]}" exec ollama ollama pull "$MODEL"
  "${COMPOSE[@]}" exec ollama ollama list
elif command -v ollama >/dev/null 2>&1; then
  echo "-> ollama pull $MODEL (нативный Ollama)"
  ollama pull "$MODEL"
  ollama list
else
  echo "Ollama не найден: ни контейнера (make up-local), ни команды ollama на хосте." >&2
  echo "Установка нативно: https://ollama.com/download" >&2
  exit 1
fi
echo "Готово. В .env: LLM_PROVIDER=ollama и LLM_MODEL=$MODEL"
