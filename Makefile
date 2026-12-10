# QA.GURU AI Workbench. Запуск из корня репозитория; `make help` - список команд.
# Windows без make: эквиваленты команд в README.md (раздел "Команды").
SHELL := /bin/bash
COMPOSE ?= docker compose
UV ?= uv
PYTHON ?= python3

-include .env
SHOP_PORT ?= 8080
KNOWLEDGE_PORT ?= 8000
SHOP_URL ?= http://localhost:$(SHOP_PORT)
KNOWLEDGE_URL ?= http://localhost:$(KNOWLEDGE_PORT)
OLLAMA_MODEL ?= $(if $(filter ollama,$(LLM_PROVIDER)),$(or $(LLM_MODEL),qwen2.5:7b-instruct),qwen2.5:7b-instruct)
REPORTS ?= reports
ALLURE_RESULTS ?= $(REPORTS)/allure-results
DOCS ?= product-docs
COLLECTION ?= serenity
export KNOWLEDGE_URL

.PHONY: help up up-local up-full down ps logs doctor llm-check providers pull-model test test-polygon report \
        triage triage-compare lint-allure kb-status kb-ingest kb-eval kb-eval-gate kb-ask mcp \
        test-tools lint

help:
	@echo "Окружение"
	@echo "  make up            тренажёр + knowledge с облачной LLM из .env (профиль core)"
	@echo "  make up-local      то же + Ollama в контейнере (профиль local-llm), модель OLLAMA_MODEL"
	@echo "  make up-full       всё, включая эталонный магазин и MCP по HTTP (профиль full)"
	@echo "  make down          остановить (данные в томах сохраняются)"
	@echo "  make doctor        проверить Docker, порты, диск, провайдера LLM"
	@echo "  make llm-check     проверить модель из .env: ответ, JSON-режим, стриминг, токены"
	@echo "                     (LIST=1 - список моделей, ALL=1 - все провайдеры с ключами)"
	@echo "  make providers     все провайдеры: оплата рублями, бесплатный старт, переменные .env"
	@echo "  make pull-model    скачать модель в Ollama (OLLAMA_MODEL=$(OLLAMA_MODEL))"
	@echo "Тесты и отчёты"
	@echo "  make test          эталонные тесты tests/ против $(SHOP_URL) -> $(ALLURE_RESULTS)"
	@echo "  make test-polygon  полигон намеренно красных тестов -> $(REPORTS)/polygon-results"
	@echo "  make report        Allure-отчёт по $(ALLURE_RESULTS) (нужен allure CLI)"
	@echo "  make lint-allure   линтер оформления Allure по $(ALLURE_RESULTS) и исходникам tests/"
	@echo "  make triage        ИИ-триаж $(ALLURE_RESULTS) -> triage/output/"
	@echo "  make triage-compare OLD=... NEW=...   новые / починилось / повторяются"
	@echo "knowledge"
	@echo "  make kb-status     состояние backend, LLM и индекса"
	@echo "  make kb-ingest     загрузить DOCS=$(DOCS) в коллекцию COLLECTION=$(COLLECTION)"
	@echo "  make kb-eval       eval-набор serenity (SET=...)"
	@echo "  make kb-eval-gate BASE=... NEW=... MAX_DROP=0.05   сравнить два отчёта, упасть при просадке"
	@echo "  make kb-ask Q=\"...\" вопрос ассистенту"
	@echo "  make mcp           MCP-сервер по stdio (для отладки; агенты запускают его сами)"
	@echo "Разработка"
	@echo "  make test-tools    тесты knowledge и triage на фейках (без сети и ключей)"
	@echo "  make lint          ruff по knowledge и triage"

# ── окружение ────────────────────────────────────────────────────────

up:
	$(COMPOSE) --profile core up -d --build --wait
	@echo "Магазин и задания: $(SHOP_URL)/trainer   knowledge UI: http://localhost:$${KNOWLEDGE_UI_PORT:-8501}"

up-local:
	@if [ "$(LLM_PROVIDER)" != "ollama" ]; then \
	  echo "ВНИМАНИЕ: в .env LLM_PROVIDER=$(or $(LLM_PROVIDER),<не задан>)."; \
	  echo "  knowledge в контейнере сейчас поднимется на Ollama ($(OLLAMA_MODEL)), но triage, doctor"; \
	  echo "  и следующий 'make up' возьмут провайдера из .env. Для постоянного офлайн-режима"; \
	  echo "  поставьте в .env: LLM_PROVIDER=ollama и LLM_MODEL=$(OLLAMA_MODEL) (блок Ollama в .env.example)."; \
	fi
	LLM_PROVIDER=ollama LLM_MODEL=$(OLLAMA_MODEL) $(COMPOSE) --profile local-llm up -d --build --wait
	@$(COMPOSE) exec ollama ollama list | grep -q "$(OLLAMA_MODEL)" || $(MAKE) pull-model
	@echo "Магазин и задания: $(SHOP_URL)/trainer   knowledge UI: http://localhost:$${KNOWLEDGE_UI_PORT:-8501}"

up-full:
	$(COMPOSE) --profile full up -d --build --wait

down:
	$(COMPOSE) --profile full --profile ref down --remove-orphans

ps:
	$(COMPOSE) --profile full ps

logs:
	$(COMPOSE) --profile full logs -f --tail=100

doctor:
	$(PYTHON) tools/doctor.py

# Только stdlib, нужен Python 3.11+; на старом Python: uv run python tools/llm_check.py
llm-check:
	$(PYTHON) tools/llm_check.py $(if $(LIST),--list) $(if $(ALL),--all) $(if $(PROVIDER),--provider $(PROVIDER))

providers:
	$(PYTHON) tools/llm_check.py --providers

pull-model:
	bash tools/pull-model.sh $(OLLAMA_MODEL)

# ── тесты и отчёты ───────────────────────────────────────────────────

test:
	rm -rf $(ALLURE_RESULTS)
	cd tests && SERENITY_URL=$(SHOP_URL) $(UV) run --frozen pytest \
	  --alluredir=../$(ALLURE_RESULTS) --junitxml=../$(REPORTS)/junit.xml

test-polygon:
	rm -rf $(REPORTS)/polygon-results
	cd tests && SERENITY_URL=$(SHOP_URL) $(UV) run --frozen pytest -m polygon \
	  --alluredir=../$(REPORTS)/polygon-results || true

report:
	@command -v allure >/dev/null || { echo "Нужен Allure CLI: https://allurereport.org/docs/install/"; exit 2; }
	allure serve $(ALLURE_RESULTS)

lint-allure:
	@if [ -d "$(ALLURE_RESULTS)" ]; then \
	  $(PYTHON) allure-styleguide/allure-ru/scripts/lint_allure.py $(ALLURE_RESULTS) || exit $$?; \
	else \
	  echo "$(ALLURE_RESULTS) нет - проверяю только исходники tests/ (отчёт появится после make test)"; \
	fi
	$(PYTHON) allure-styleguide/allure-ru/scripts/lint_allure.py --src tests

triage:
	cd triage && $(UV) run --frozen triage ../$(ALLURE_RESULTS) $(ARGS)

triage-compare:
	@test -n "$(OLD)" -a -n "$(NEW)" || { echo "Использование: make triage-compare OLD=путь NEW=путь"; exit 2; }
	cd triage && $(UV) run --frozen triage compare $(abspath $(OLD)) $(abspath $(NEW))

# ── knowledge (CLI ходит в API по KNOWLEDGE_URL) ─────────────────────

KNOWLEDGE_CLI = cd knowledge && $(UV) run --frozen knowledge

kb-status:
	$(KNOWLEDGE_CLI) status

kb-ingest:
	$(KNOWLEDGE_CLI) ingest $(abspath $(DOCS)) --collection $(COLLECTION)

kb-eval:
	$(KNOWLEDGE_CLI) eval $(or $(SET),serenity)

kb-eval-gate:
	@test -n "$(BASE)" -a -n "$(NEW)" || { echo "Использование: make kb-eval-gate BASE=report-до.json NEW=report-после.json [MAX_DROP=0.05]"; exit 2; }
	$(KNOWLEDGE_CLI) eval compare $(abspath $(BASE)) $(abspath $(NEW)) --max-drop $(or $(MAX_DROP),0.05)

kb-ask:
	@test -n "$(Q)" || { echo 'Использование: make kb-ask Q="вопрос"'; exit 2; }
	$(KNOWLEDGE_CLI) ask "$(Q)"

mcp:
	cd knowledge && $(UV) run --frozen knowledge-mcp

# ── разработка ───────────────────────────────────────────────────────

test-tools:
	cd knowledge && $(UV) sync --frozen --extra server --extra ui --extra otel --group dev && $(UV) run --frozen pytest -q
	cd triage && $(UV) run --frozen pytest -q

lint:
	cd knowledge && $(UV) run --frozen ruff check .
	cd triage && $(UV) run --frozen ruff check .
