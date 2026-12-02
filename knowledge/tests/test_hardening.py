"""Тесты защит по итогам аудита: лимиты, восстановление, токен, ретеншн."""

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend.app.core.settings import AppPaths, Secrets
from backend.app.main import create_app
from backend.app.models.db import Database
from backend.app.services import documents as documents_module
from backend.app.services.container import ServiceContainer
from tests.test_db import _make_doc

# ── восстановление после рестарта ────────────────────────────────────


def test_stuck_documents_reset(tmp_path):
    db = Database(tmp_path / "app.db")
    db.insert_document(_make_doc("d1", status="indexing"))
    db.insert_document(_make_doc("d2", status="parsing", filename="b.md", sha256="x"))
    db.insert_document(_make_doc("d3", status="indexed", filename="c.md", sha256="y"))

    reset_count = db.reset_stuck_documents()

    assert reset_count == 2
    assert db.get_document("d1")["status"] == "uploaded"
    assert "прервана перезапуском" in db.get_document("d1")["error"]
    assert db.get_document("d3")["status"] == "indexed"  # готовые не трогаем
    db.close()


# ── ретеншн трейсов ──────────────────────────────────────────────────


def test_prune_traces_keeps_last_n(tmp_path):
    db = Database(tmp_path / "app.db")
    for i in range(5):
        db.save_trace({"id": f"t{i}", "kind": "ask", "question": str(i)})
    db.prune_traces(keep_last=2)
    assert len(db.recent_traces(limit=100)) == 2
    db.delete_all_traces()
    assert db.recent_traces(limit=100) == []
    db.close()


# ── лимиты загрузки ──────────────────────────────────────────────────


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
    app = create_app(container)
    with TestClient(app) as test_client:
        yield test_client


def test_oversized_file_rejected_with_hint(client, monkeypatch):
    monkeypatch.setattr(documents_module, "MAX_UPLOAD_FILE_BYTES", 100)
    result = client.post(
        "/api/documents",
        files=[("files", ("big.md", b"x" * 200, "text/markdown"))],
    ).json()
    assert result["errors"]
    assert "слишком большой" in result["errors"][0]["error"]


def test_zip_member_count_limit(client, monkeypatch):
    monkeypatch.setattr(documents_module, "MAX_ZIP_MEMBERS", 2)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for i in range(4):
            archive.writestr(f"file{i}.md", "текст")
    result = client.post(
        "/api/documents",
        files=[("files", ("many.zip", buffer.getvalue(), "application/zip"))],
    ).json()
    assert result["errors"]
    assert "больше" in result["errors"][0]["error"]


# ── очистка трейсов через API ────────────────────────────────────────


def test_clear_traces_endpoint(client):
    client.post("/api/search", json={"query": "тест", "mode": "bm25"})
    assert client.get("/api/traces").json()
    client.delete("/api/traces")
    assert client.get("/api/traces").json() == []


# ── версия профиля настроек ──────────────────────────────────────────


def test_profile_export_has_version_and_roundtrips(client):
    profile = client.get("/api/settings/export").json()
    assert profile["profile_version"] == 1
    assert client.post("/api/settings/import", json=profile).status_code == 200


def test_profile_from_newer_version_rejected(client):
    profile = client.get("/api/settings/export").json()
    profile["profile_version"] = 99
    response = client.post("/api/settings/import", json=profile)
    assert response.status_code == 400
    assert "hint" in response.json()


# ── опциональный API-токен ───────────────────────────────────────────


def test_api_token_protects_endpoints(client, monkeypatch):
    monkeypatch.setenv("API_AUTH_TOKEN", "secret123")

    # health остаётся открытым (для healthcheck Docker)
    assert client.get("/api/health").status_code == 200
    # остальное — только с токеном
    assert client.get("/api/documents").status_code == 401
    assert client.get(
        "/api/documents", headers={"Authorization": "Bearer secret123"}
    ).status_code == 200
    assert client.get(
        "/api/documents", headers={"Authorization": "Bearer wrong"}
    ).status_code == 401


def test_unexpected_error_hides_details(client, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("секретная строка подключения")

    container = client.app.state.container
    monkeypatch.setattr(container.stats, "collect", boom)
    # Отдельный клиент, который не перебрасывает исключения сервера,
    # а отдаёт их через наш обработчик — как реальный uvicorn
    quiet_client = TestClient(client.app, raise_server_exceptions=False)
    response = quiet_client.get("/api/stats")
    assert response.status_code == 500
    body = response.json()
    assert "секретная" not in body["error"]  # сырой текст исключения скрыт
    assert "id:" in body["error"]            # но есть id для поиска в логах
