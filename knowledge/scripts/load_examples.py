"""Загрузка учебных примеров в работающий стенд одной командой.

Удобно преподавателю перед занятием и студенту после «Удалить всё»:

    uv run python scripts/load_examples.py           # поэма + shop
    uv run python scripts/load_examples.py --scan    # + скан-PDF (нужен OCR)

Backend должен быть запущен (docker compose up или make dev-backend).
Адрес берётся из BACKEND_URL (по умолчанию http://localhost:8000).
"""

import argparse
import os
import sys
import time
from pathlib import Path

import httpx

BASE_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
ROOT = Path(__file__).resolve().parent.parent


def upload(client: httpx.Client, path: Path, collection: str) -> None:
    response = client.post(
        "/api/documents",
        files=[("files", (path.name, path.read_bytes()))],
        data={"collection": collection},
    )
    response.raise_for_status()
    body = response.json()
    for error in body["errors"]:
        print(f"  ⚠️ {error['filename']}: {error['error']}")
    for doc in body["documents"]:
        print(f"  + {doc['filename']} → коллекция «{collection}»")
    for name in body["updated"]:
        print(f"  = {name} (уже был загружен)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Загрузка примеров в QA RAG Studio")
    parser.add_argument("--scan", action="store_true",
                        help="также загрузить скан-PDF поэмы (индексация через OCR)")
    parser.add_argument("--no-index", action="store_true",
                        help="только загрузить, без запуска индексации")
    args = parser.parse_args()

    client = httpx.Client(base_url=BASE_URL, timeout=120)
    try:
        client.get("/api/health").raise_for_status()
    except httpx.HTTPError:
        sys.exit(f"Backend недоступен по адресу {BASE_URL}. "
                 "Запустите `docker compose up` и повторите.")

    print("Загружаю поэму...")
    upload(client, ROOT / "examples" / "poem" / "poem.md", "poem")
    if args.scan:
        upload(client, ROOT / "examples" / "poem" / "scan" / "poem_scan.pdf", "poem")

    print("Загружаю документы магазина «Кувшинка»...")
    for path in sorted((ROOT / "examples" / "shop").rglob("*")):
        if path.is_file():
            upload(client, path, "shop")

    # Мета-демо: учебник как коллекция — выберите «учебник» в чате
    # и разговаривайте с ним («зачем нужен overlap?», «почему без LangChain?»)
    print("Загружаю учебник (коллекция «учебник» — с ним можно чатиться)...")
    for path in [
        ROOT / "docs" / "rag-textbook.md",
        ROOT / "README.md",
        ROOT / "docs" / "architecture.md",
        ROOT / "docs" / "troubleshooting.md",
    ]:
        upload(client, path, "учебник")

    if args.no_index:
        print("Готово (без индексации).")
        return

    print("Запускаю индексацию...")
    task_id = client.post("/api/index", json={"all": True}).json()["task_id"]
    while True:
        progress = client.get(f"/api/index/{task_id}").json()
        done = sum(1 for f in progress["files"]
                   if f["status"] in ("done", "skipped", "error"))
        print(f"\r  {progress['stage'] or 'подготовка'}: "
              f"{done}/{len(progress['files'])} файлов", end="", flush=True)
        if progress["status"] in ("done", "error"):
            print()
            break
        time.sleep(2)

    errors = [f for f in progress["files"] if f["status"] == "error"]
    for f in errors:
        print(f"  ⚠️ {f['filename']}: {f['error']}")
    print(f"Готово: {progress['status']}, ошибок: {len(errors)}. "
          f"Откройте http://localhost:8501 и задавайте вопросы.")


if __name__ == "__main__":
    main()
