"""PriceTable - стоимость запроса к LLM по таблице цен из конфига.

Таблица лежит в config/prices.yaml (путь меняется переменной PRICES_FILE):
цена в долларах за 1 млн токенов для input (промпт) и output (ответ).
Модель, которой нет в таблице, получает стоимость None - "цена неизвестна",
а не ноль: так ошибка в таблице не выглядит как бесплатный запрос.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from loguru import logger


@dataclass
class PriceTable:
    currency: str = "USD"
    providers: dict[str, float] = field(default_factory=dict)
    models: dict[str, dict[str, float]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> PriceTable:
        if not path.exists():
            logger.warning("Таблица цен {} не найдена - стоимость не считается", path)
            return cls()
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            logger.warning("Таблица цен {} не читается: {}", path, exc)
            return cls()
        return cls(
            currency=str(data.get("currency", "USD")),
            providers={str(k): float(v) for k, v in (data.get("providers") or {}).items()},
            models={
                str(name): {
                    "input": float(price.get("input", 0)),
                    "output": float(price.get("output", 0)),
                }
                for name, price in (data.get("models") or {}).items()
            },
        )

    def price_for(self, provider: str, model: str) -> dict[str, float] | None:
        """Цена за 1 млн токенов {"input", "output"} или None, если неизвестна."""
        if provider in self.providers:
            flat = self.providers[provider]
            return {"input": flat, "output": flat}
        if model in self.models:
            return self.models[model]
        for pattern, price in self.models.items():
            if "*" in pattern and fnmatch.fnmatchcase(model, pattern):
                return price
        return None

    def cost(
        self, provider: str, model: str, prompt_tokens: int, completion_tokens: int
    ) -> float | None:
        price = self.price_for(provider, model)
        if price is None:
            return None
        value = (prompt_tokens * price["input"] + completion_tokens * price["output"]) / 1e6
        return round(value, 6)

    def annotate(self, usage: dict[str, Any], provider: str, model: str) -> dict[str, Any]:
        """Дописать в usage провайдера, модель и стоимость (если её ещё нет)."""
        if not usage or "cost_usd" in usage:
            return usage
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        return {
            **usage,
            "total_tokens": prompt + completion,
            "provider": provider,
            "model": model,
            "cost_usd": self.cost(provider, model, prompt, completion),
            "currency": self.currency,
        }
