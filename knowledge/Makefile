# QA RAG Studio — команды для разработки и запуска
#
#   make up      — поднять всё в Docker (облачный LLM, ключ в .env)
#   make up-local— поднять всё в Docker + локальный Ollama (без ключей)
#   make dev     — запустить backend и frontend локально (без Docker)
#   make test    — прогнать тесты (модели не качаются, ключи не нужны)
#   make lint    — проверить стиль кода
#   make format  — отформатировать код
#   make clean   — удалить кэши

.PHONY: up up-local down dev dev-backend dev-frontend test lint format clean

up:
	docker compose up --build

up-local:
	docker compose --profile local-llm up --build

down:
	docker compose down

dev:
	@echo "Запустите в двух терминалах:"
	@echo "  make dev-backend"
	@echo "  make dev-frontend"

dev-backend:
	uv run uvicorn backend.app.main:app --reload --port 8000

dev-frontend:
	uv run streamlit run frontend/app.py --server.port 8501

test:
	uv run pytest -v

lint:
	uv run ruff check .

format:
	uv run ruff format .
	uv run ruff check --fix .

clean:
	rm -rf .pytest_cache .ruff_cache **/__pycache__
