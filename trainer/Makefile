# Serenity trainer. Run from this directory.
SHELL := /bin/bash
UV ?= uv
COMPOSE ?= docker compose
SHOP_URL ?= http://localhost:$(or $(SHOP_PORT),8080)
REF_URL ?= http://localhost:$(or $(SHOP_REF_PORT),8081)
SECRET_DIR ?= ../../serenity-private/secret
PYTEST = $(UV) run --frozen pytest -p no:cacheprovider

.PHONY: help up up-ref down logs ps test test-bugs

help:
	@echo "make up         build and start the shop at $(SHOP_URL) (SHOP_BUGS=on|off, default on)"
	@echo "make up-ref     also start the reference shop (spec behaviour) at $(REF_URL)"
	@echo "make test       contract tests (OpenAPI 2.9.1) against the reference shop"
	@echo "make test-bugs  private per-case tests from SECRET_DIR: must pass on ref, fail on shop"
	@echo "make down       stop containers and drop the database volume"

up:
	$(COMPOSE) up -d --build --wait shop
	@echo "Serenity is up: $(SHOP_URL)"

up-ref:
	$(COMPOSE) --profile ref up -d --build --wait shop shop-ref

down:
	$(COMPOSE) --profile ref down --volumes --remove-orphans

logs:
	$(COMPOSE) --profile ref logs -f --tail=100

ps:
	$(COMPOSE) --profile ref ps

test: up-ref
	SERENITY_BASE_URL=$(REF_URL) $(PYTEST) tests/contract

test-bugs: up-ref
	@test -d "$(SECRET_DIR)/tests" || { echo "Private tests not found in $(SECRET_DIR) (set SECRET_DIR=...)"; exit 2; }
	@echo "== reference shop $(REF_URL): every test must pass"
	SERENITY_BASE_URL=$(REF_URL) $(PYTEST) "$(SECRET_DIR)/tests"
	@echo "== shop $(SHOP_URL): every test must fail"
	@out=$$(SERENITY_BASE_URL=$(SHOP_URL) $(PYTEST) "$(SECRET_DIR)/tests" 2>&1); echo "$$out" | tail -n 30; \
	  if echo "$$out" | grep -qE '[0-9]+ passed'; then echo "FAIL: some cases are not reproduced on $(SHOP_URL)"; exit 1; fi; \
	  echo "OK: all cases reproduced on $(SHOP_URL)"
