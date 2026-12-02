# Serenity trainer. Run from this directory.
SHELL := /bin/bash
UV ?= uv
COMPOSE ?= docker compose
SHOP_URL ?= http://localhost:$(or $(SHOP_PORT),8080)
REF_URL ?= http://localhost:$(or $(SHOP_REF_PORT),8081)
PYTEST = $(UV) run --frozen pytest -p no:cacheprovider

.PHONY: help up up-ref down logs ps test

help:
	@echo "make up       build and start the shop and the trainer at $(SHOP_URL)/trainer (SHOP_BUGS=on|off, default on)"
	@echo "make up-ref   also start a second shop with SHOP_BUGS=off at $(REF_URL)"
	@echo "make test     smoke tests of the shop (both shops)"
	@echo "make down     stop containers and drop the database volume"

up:
	$(COMPOSE) up -d --build --wait shop
	@echo "Serenity is up: $(SHOP_URL)  trainer: $(SHOP_URL)/trainer  API docs: $(SHOP_URL)/docs"

up-ref:
	$(COMPOSE) --profile ref up -d --build --wait shop shop-ref

down:
	$(COMPOSE) --profile ref down --volumes --remove-orphans

logs:
	$(COMPOSE) --profile ref logs -f --tail=100

ps:
	$(COMPOSE) --profile ref ps

test: up-ref
	SERENITY_BASE_URL=$(SHOP_URL) $(PYTEST) tests
	SERENITY_BASE_URL=$(REF_URL) $(PYTEST) tests
