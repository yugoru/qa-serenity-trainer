"""Тесты примеров данных: датасеты из examples/ реально работают в конвейере.

Прогоняем поэму и shop-датасет через полный путь загрузка → индексация →
eval на фейках. FakeEmbedder ищет по пересечению слов, поэтому здесь
проверяется ТОЛЬКО retrieval (нашлись ли нужные чанки) — качество
генерации и честность отказов проверяются на реальной LLM
(страница «Оценка» на живом стенде).
"""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.core.settings import AppPaths, Secrets
from backend.app.main import create_app
from backend.app.services.container import ServiceContainer

ROOT = Path(__file__).parent.parent


@pytest.fixture
def client(tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.default.json").write_text(
        json.dumps({"llm": {"provider": "fake"}, "embeddings": {"provider": "fake"}}),
        encoding="utf-8",
    )
    paths = AppPaths(
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        config_dir=config_dir,
    )
    container = ServiceContainer(paths=paths, secrets=Secrets(_env_file=None))
    # Встроенные наборы читаем из настоящего каталога eval/
    container.eval.datasets_dir = ROOT / "eval"
    app = create_app(container)
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, path: Path) -> None:
    response = client.post(
        "/api/documents",
        files=[("files", (path.name, path.read_bytes(), "application/octet-stream"))],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert not body["errors"], body["errors"]


def index_all(client: TestClient) -> None:
    task = client.post("/api/index", json={"all": True}).json()
    deadline = time.time() + 60
    while time.time() < deadline:
        progress = client.get(f"/api/index/{task['task_id']}").json()
        if progress["status"] in ("done", "error"):
            assert progress["status"] == "done", progress
            errors = [f for f in progress["files"] if f["status"] == "error"]
            assert not errors, errors
            return
        time.sleep(0.1)
    raise TimeoutError


PRODUCT_DOCS = ROOT.parent / "product-docs"


def test_serenity_dataset_retrieval(client):
    """Serenity: retrieval находит чанки с ответами по всем типам документов."""
    for path in sorted(PRODUCT_DOCS.rglob("*")):
        if path.is_file():
            upload(client, path)
    index_all(client)

    # Все типы источников распознались
    source_types = {d["source_type"] for d in client.get("/api/documents").json()}
    assert {"generic", "api", "jira", "confluence"} <= source_types

    report = client.post("/api/eval/run", json={"dataset": "serenity"}).json()
    hit_rate = report["summary"]["retrieval_hit_rate"]
    assert hit_rate >= 0.8, [
        r for r in report["rows"] if r["retrieval_hit"] is False
    ]
    # Сводка расхода: fake-провайдер бесплатный, токены посчитаны
    assert report["summary"]["total_prompt_tokens"] > 0
    assert report["summary"]["total_cost_usd"] == 0
    assert all(r["trace_id"] for r in report["rows"])


def test_eval_template_is_valid():
    """Шаблон набора разбирается тем же парсером, что и наборы в EVAL_DIR."""
    from backend.app.services.eval import parse_dataset

    for name in ("template.yaml", "serenity.yaml"):
        path = ROOT / "eval" / name
        cases = parse_dataset(path.read_text(encoding="utf-8"), path.name)
        assert cases and all(c["question"] for c in cases)
