"""Build a reproduction from allure-results: the "Запрос"/"Ответ" attachments of one test."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any
from urllib.parse import urlsplit

from .replay import ReplayError

MAX_ARCHIVE = 20 * 1024 * 1024
MAX_MEMBER = 5 * 1024 * 1024
REQUEST_ATTACHMENT = "Запрос"
RESPONSE_ATTACHMENT = "Ответ"


def _read_archive(data: bytes) -> dict[str, bytes]:
    if len(data) > MAX_ARCHIVE:
        raise ReplayError("archive_too_large")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ReplayError("archive_invalid") from None
    files: dict[str, bytes] = {}
    total = 0
    for info in zf.infolist():
        if info.is_dir() or info.file_size > MAX_MEMBER:
            continue
        total += info.file_size
        if total > MAX_ARCHIVE * 3:
            raise ReplayError("archive_too_large")
        files[info.filename.rsplit("/", 1)[-1]] = zf.read(info)
    return files


def _walk(node: dict[str, Any]):
    for att in node.get("attachments") or []:
        yield att
    for step in node.get("steps") or []:
        if isinstance(step, dict):
            yield from _walk(step)


def _load_json(files: dict[str, bytes], suffix: str) -> list[dict[str, Any]]:
    out = []
    for name, raw in files.items():
        if not name.endswith(suffix):
            continue
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(data, dict):
            out.append(data)
    return out


def _fixture_nodes(files: dict[str, bytes], result: dict[str, Any]) -> list[dict[str, Any]]:
    """Fixture set-up steps of the test ("befores" of containers that include it), in start order."""
    uuid = result.get("uuid")
    befores = []
    for container in _load_json(files, "-container.json"):
        if uuid in (container.get("children") or []):
            befores.extend(b for b in container.get("befores") or [] if isinstance(b, dict))
    return sorted(befores, key=lambda b: b.get("start") or 0)


def list_tests(files: dict[str, bytes]) -> list[dict[str, Any]]:
    results = []
    for name, raw in files.items():
        if not name.endswith("-result.json"):
            continue
        try:
            results.append(json.loads(raw.decode("utf-8-sig")))
        except (ValueError, UnicodeDecodeError):
            continue
    return results


def _path_of(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path or "/"
    if path.startswith("/instances/"):
        segs = path.split("/", 3)
        path = "/" + (segs[3] if len(segs) > 3 else "")
    return path


def reproduction_from_allure(data: bytes, full_name: str) -> dict[str, Any]:
    files = _read_archive(data)
    results = [r for r in list_tests(files) if r.get("fullName") == full_name or r.get("name") == full_name]
    if not results:
        raise ReplayError("test_not_found")
    result = max(results, key=lambda r: r.get("stop") or 0)
    steps: list[dict[str, Any]] = []
    pending: dict[str, Any] | None = None
    nodes = _fixture_nodes(files, result) + [result]
    for att in (a for node in nodes for a in _walk(node)):
        name, source = att.get("name"), att.get("source")
        if name not in (REQUEST_ATTACHMENT, RESPONSE_ATTACHMENT) or source not in files:
            continue
        try:
            body = json.loads(files[source].decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            continue
        if name == REQUEST_ATTACHMENT and isinstance(body, dict):
            pending = {
                "method": str(body.get("method", "GET")).upper(),
                "path": _path_of(str(body.get("url", "/"))),
                "headers": body.get("headers") or {},
                "json": body.get("json"),
                "params": body.get("params") or None,
            }
            query = urlsplit(str(body.get("url", ""))).query
            if query and not pending["params"]:
                pending["path"] += "?" + query
            steps.append(pending)
        elif name == RESPONSE_ATTACHMENT and pending is not None and isinstance(body, dict):
            pending["_recorded"] = body.get("json")
            pending = None
    if not steps:
        raise ReplayError("no_requests")
    return {"steps": steps}
