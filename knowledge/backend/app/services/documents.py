"""DocumentService — реестр загруженных файлов.

Отвечает за:
- сохранение загруженных файлов в каталог documents/;
- дедупликацию по sha256: тот же файл повторно — обновление, а не дубль;
- распаковку zip-архивов (папку с документами или репозиторий кода
  пользователь пакует в zip — каждый файл внутри становится отдельным документом);
- удаление документа вместе с его чанками и векторами.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from loguru import logger

from backend.app.core.constants import (
    CODE_EXTENSIONS,
    DEFAULT_COLLECTION,
    IGNORED_DIRS,
    SUPPORTED_EXTENSIONS,
)
from backend.app.core.errors import AppError, NotFoundError
from backend.app.core.settings import AppPaths
from backend.app.models.db import Database
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.vector_store import VectorStore

# Ограничения загрузки — защита от случайного исчерпания памяти и диска
MAX_UPLOAD_FILE_BYTES = 100 * 1024 * 1024   # один загружаемый файл
MAX_ZIP_MEMBER_BYTES = 20 * 1024 * 1024     # один файл внутри архива
MAX_ZIP_TOTAL_BYTES = 500 * 1024 * 1024     # архив в распакованном виде
MAX_ZIP_MEMBERS = 2000                      # число файлов в архиве


class DocumentService:
    """Управление документами: загрузка, список, удаление."""

    def __init__(
        self,
        db: Database,
        vector_store: VectorStore,
        paths: AppPaths,
        registry: LoaderRegistry,
        on_index_change=None,  # колбэк «индекс изменился» (перестроить BM25)
    ):
        self.db = db
        self.vector_store = vector_store
        self.paths = paths
        self.registry = registry
        self.on_index_change = on_index_change

    def _notify_index_change(self) -> None:
        if self.on_index_change is not None:
            self.on_index_change()

    # ── загрузка ─────────────────────────────────────────────────────

    def save_uploads(
        self,
        files: list[tuple[str, bytes]],
        collection: str = DEFAULT_COLLECTION,
        force_ocr: bool = False,
    ) -> dict[str, Any]:
        """Сохранить пачку файлов. Zip-архивы распаковываются на месте.

        Ошибка одного файла не роняет весь батч: она попадает
        в список errors, остальные файлы сохраняются.
        """
        self.db.ensure_collection(collection)
        saved: list[dict[str, Any]] = []
        updated: list[str] = []
        errors: list[dict[str, str]] = []

        for filename, content in files:
            try:
                if filename.lower().endswith(".zip"):
                    inner_files = self._expand_zip(content)
                    if not inner_files:
                        raise AppError(
                            f"В архиве «{filename}» не нашлось поддерживаемых файлов.",
                            hint="Проверьте, что внутри есть документы или код "
                                 "с поддерживаемыми расширениями.",
                        )
                    for inner_name, inner_content in inner_files:
                        doc, was_updated = self._save_single(
                            inner_name, inner_content, collection, force_ocr, from_zip=True
                        )
                        if was_updated:
                            updated.append(inner_name)
                        elif doc:
                            saved.append(doc)
                else:
                    doc, was_updated = self._save_single(
                        filename, content, collection, force_ocr
                    )
                    if was_updated:
                        updated.append(filename)
                    elif doc:
                        saved.append(doc)
            except AppError as exc:
                errors.append({"filename": filename, "error": exc.message})
            except Exception as exc:  # неожиданное — тоже не роняем батч
                logger.exception("Ошибка при сохранении {}", filename)
                errors.append({"filename": filename, "error": str(exc)})

        return {"documents": saved, "updated": updated, "errors": errors}

    def _save_single(
        self,
        filename: str,
        content: bytes,
        collection: str,
        force_ocr: bool,
        from_zip: bool = False,
    ) -> tuple[dict[str, Any] | None, bool]:
        """Сохранить один файл. Возвращает (документ, был_ли_это_повтор)."""
        extension = Path(filename).suffix.lstrip(".").lower()
        allowed = SUPPORTED_EXTENSIONS | CODE_EXTENSIONS
        if extension not in allowed:
            raise AppError(
                f"Формат «.{extension}» не поддерживается.",
                hint="Поддерживаются: " + ", ".join(sorted(SUPPORTED_EXTENSIONS)),
            )
        if len(content) > MAX_UPLOAD_FILE_BYTES:
            raise AppError(
                f"Файл «{filename}» слишком большой "
                f"({len(content) // (1024 * 1024)} МБ).",
                hint=f"Лимит — {MAX_UPLOAD_FILE_BYTES // (1024 * 1024)} МБ на файл. "
                     "Большие документы разбейте на части.",
            )

        sha256 = hashlib.sha256(content).hexdigest()

        # Дедупликация: точно такой же файл уже есть — ничего не делаем.
        # Но если файл на диске пропал (удалили вручную) — восстанавливаем
        # его из загружаемого содержимого и просим переиндексацию.
        existing_same_content = self.db.find_document_by_sha256(sha256, collection)
        if existing_same_content is not None:
            stored = Path(existing_same_content["stored_path"])
            if not stored.exists():
                stored.parent.mkdir(parents=True, exist_ok=True)
                stored.write_bytes(content)
                self.db.update_document(
                    existing_same_content["id"], status="uploaded", error=None
                )
                logger.info("Файл восстановлен на диске: {}", stored.name)
                return self.db.get_document(existing_same_content["id"]), True
            return existing_same_content, True

        # Тот же файл, но содержимое изменилось — обновляем документ,
        # старые чанки и вектора удаляем (переиндексация пересоздаст их)
        existing_same_name = self.db.find_document_by_filename(filename, collection)
        if existing_same_name is not None:
            doc_id = existing_same_name["id"]
            self.vector_store.delete_by_doc(doc_id)
            stored_path = self._write_file(doc_id, filename, content)
            self.db.replace_chunks(doc_id, [])
            self.db.update_document(
                doc_id,
                sha256=sha256,
                size_bytes=len(content),
                status="uploaded",
                error=None,
                indexed_at=None,
                index_fingerprint=None,
                stored_path=str(stored_path),
                force_ocr=int(force_ocr),
            )
            return self.db.get_document(doc_id), True

        # Новый документ
        doc_id = uuid.uuid4().hex
        stored_path = self._write_file(doc_id, filename, content)
        source_type = self.registry.detect_source_type(filename, content, from_zip=from_zip)
        self.db.insert_document(
            {
                "id": doc_id,
                "filename": filename,
                "filetype": extension,
                "source_type": source_type,
                "collection": collection,
                "sha256": sha256,
                "size_bytes": len(content),
                "status": "uploaded",
                "stored_path": str(stored_path),
                "force_ocr": force_ocr,
            }
        )
        return self.db.get_document(doc_id), False

    def _write_file(self, doc_id: str, filename: str, content: bytes) -> Path:
        """Сохранить файл на диск под уникальным именем."""
        # Путь из zip может содержать слэши — заменяем на безопасное имя
        safe_name = re.sub(r"[^\w.\-]+", "__", filename)
        path = self.paths.documents_dir / f"{doc_id}__{safe_name}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def _expand_zip(self, zip_bytes: bytes) -> list[tuple[str, bytes]]:
        """Распаковать zip: вернуть [(относительный_путь, содержимое)].

        Игнорируются служебные каталоги (.git, node_modules, ...) и файлы
        с неподдерживаемыми расширениями.
        """
        result: list[tuple[str, bytes]] = []
        allowed = SUPPORTED_EXTENSIONS | CODE_EXTENSIONS
        total_bytes = 0
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                parts = PurePosixPath(info.filename).parts
                if any(part in IGNORED_DIRS for part in parts):
                    continue
                extension = PurePosixPath(info.filename).suffix.lstrip(".").lower()
                if extension not in allowed or extension == "zip":
                    continue
                if info.file_size > MAX_ZIP_MEMBER_BYTES:
                    logger.warning("Пропущен слишком большой файл из zip: {}", info.filename)
                    continue
                if len(result) >= MAX_ZIP_MEMBERS:
                    raise AppError(
                        f"В архиве больше {MAX_ZIP_MEMBERS} подходящих файлов.",
                        hint="Разбейте архив на части или уберите лишние каталоги.",
                    )
                total_bytes += info.file_size
                if total_bytes > MAX_ZIP_TOTAL_BYTES:
                    raise AppError(
                        "Архив слишком большой в распакованном виде "
                        f"(лимит {MAX_ZIP_TOTAL_BYTES // (1024 * 1024)} МБ).",
                        hint="Разбейте архив на части.",
                    )
                result.append((info.filename, archive.read(info)))
        return result

    # ── список и удаление ────────────────────────────────────────────

    def list_documents(self, collection: str | None = None) -> list[dict[str, Any]]:
        docs = self.db.list_documents(collection)
        chunk_counts = self.db.chunk_counts_by_doc()
        for doc in docs:
            doc["chunk_count"] = chunk_counts.get(doc["id"], 0)
        return docs

    def delete_document(self, doc_id: str) -> None:
        """Удалить документ: файл на диске, чанки в SQLite, вектора в Chroma."""
        doc = self.db.get_document(doc_id)
        if doc is None:
            raise NotFoundError(
                "Документ не найден.",
                hint="Возможно, он уже удалён — обновите список документов.",
            )
        self.vector_store.delete_by_doc(doc_id)
        self.db.delete_document(doc_id)
        stored = Path(doc["stored_path"])
        if stored.exists():
            stored.unlink()
        self._notify_index_change()
