"""Кэш вердиктов по отпечатку падения.

Повторное падение (тот же тест, тот же класс исключения, та же
нормализованная ошибка) не отправляется в модель второй раз: вердикт
берётся из кэша. Ключ включает модель, хэш промпта и режим обогащения -
смена любого из них даёт новый вызов модели.

Файл - TRIAGE_CACHE (по умолчанию triage/.triage-cache/verdicts.json).
Сбросить - удалить файл или запустить с --no-cache.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from analyzer.schema import Verdict


def cache_key(fingerprint: str, model: str, prompt: str, enriched: bool) -> str:
    prompt_hash = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:10]
    return f"{fingerprint}|{model}|{prompt_hash}|{'enrich' if enriched else 'raw'}"


class VerdictCache:
    def __init__(self, path: Path, enabled: bool = True):
        self.path = path
        self.enabled = enabled
        self.hits = 0
        self._data: dict[str, dict] = {}
        if enabled and path.is_file():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self._data = {}

    def get(self, key: str) -> Verdict | None:
        if not self.enabled or key not in self._data:
            return None
        try:
            verdict = Verdict.model_validate(self._data[key]["verdict"])
        except Exception:
            return None
        self.hits += 1
        return verdict

    def put(self, key: str, verdict: Verdict) -> None:
        if not self.enabled:
            return
        self._data[key] = {
            "verdict": verdict.model_dump(mode="json"),
            "cached_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    def save(self) -> None:
        if not self.enabled:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=1),
                             encoding="utf-8")
