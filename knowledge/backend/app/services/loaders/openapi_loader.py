"""Лоадер OpenAPI/Swagger-спецификаций.

Правило: 1 endpoint = 1 чанк. Каждый endpoint превращается в компактную
текстовую карточку: метод, путь, описание, параметры и сжатые схемы
запроса/ответа. Такой чанк отлично находится и по пути («/cart»),
и по смыслу («добавить товар в корзину»).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from backend.app.services.loaders.base import Block, ParsedDocument
from backend.app.services.loaders.text_loader import read_text_safely

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


def load_spec(path: Path) -> dict[str, Any]:
    """Прочитать спецификацию из json или yaml."""
    text = read_text_safely(path)
    if path.suffix.lower() == ".json":
        return json.loads(text)
    return yaml.safe_load(text)


def looks_like_openapi(data: Any) -> bool:
    """Проверка «это OpenAPI/Swagger?» — для автоопределения типа файла."""
    return isinstance(data, dict) and ("openapi" in data or "swagger" in data)


def _resolve_ref(spec: dict[str, Any], ref: str) -> Any:
    """Разыменовать локальную ссылку вида '#/components/schemas/Cart'."""
    node: Any = spec
    for part in ref.lstrip("#/").split("/"):
        if not isinstance(node, dict) or part not in node:
            return {}
        node = node[part]
    return node


def _compact_schema(spec: dict[str, Any], schema: Any, depth: int = 0) -> str:
    """Сжать JSON-схему до читаемой строки вида {name: string, price: number}.

    Раскрываем вложенность только на один уровень — чанк должен оставаться
    компактным, а не тащить в себя всё дерево типов.
    """
    if not isinstance(schema, dict):
        return ""
    if "$ref" in schema:
        if depth >= 1:
            return schema["$ref"].split("/")[-1]  # только имя типа
        schema = _resolve_ref(spec, schema["$ref"])
    if schema.get("type") == "array":
        inner = _compact_schema(spec, schema.get("items", {}), depth)
        return f"[{inner}]"
    properties = schema.get("properties")
    if properties:
        fields = ", ".join(
            f"{name}: {_compact_schema(spec, prop, depth + 1) or prop.get('type', 'any')}"
            for name, prop in properties.items()
        )
        return "{" + fields + "}"
    return str(schema.get("type", ""))


def _describe_endpoint(
    spec: dict[str, Any], method: str, endpoint_path: str, operation: dict[str, Any]
) -> str:
    """Собрать текстовую карточку одного endpoint."""
    lines = [f"{method.upper()} {endpoint_path}"]

    summary = operation.get("summary") or operation.get("description") or ""
    if summary:
        lines.append(summary.strip())

    parameters = operation.get("parameters", [])
    if parameters:
        parts = []
        for param in parameters:
            if "$ref" in param:
                param = _resolve_ref(spec, param["$ref"])
            location = param.get("in", "")
            required = ", обязательный" if param.get("required") else ""
            param_type = (param.get("schema") or {}).get("type", "")
            parts.append(f"{param.get('name')} ({location}, {param_type}{required})")
        lines.append("Параметры: " + "; ".join(parts))

    request_body = operation.get("requestBody", {})
    for content_type in ("application/json",):
        schema = (
            request_body.get("content", {}).get(content_type, {}).get("schema")
        )
        if schema:
            lines.append(f"Тело запроса: {_compact_schema(spec, schema)}")

    responses = operation.get("responses", {})
    for status, response in responses.items():
        if "$ref" in response:
            response = _resolve_ref(spec, response["$ref"])
        description = response.get("description", "")
        schema = (
            response.get("content", {}).get("application/json", {}).get("schema")
        )
        schema_text = f" {_compact_schema(spec, schema)}" if schema else ""
        lines.append(f"Ответ {status}: {description}{schema_text}")

    return "\n".join(lines)


class OpenAPILoader:
    """OpenAPI/Swagger → атомарные чанки по одному на endpoint."""

    def load(self, path: Path) -> ParsedDocument:
        spec = load_spec(path)
        api_title = spec.get("info", {}).get("title", "")

        blocks: list[Block] = []
        for endpoint_path, methods in spec.get("paths", {}).items():
            if not isinstance(methods, dict):
                continue
            for method, operation in methods.items():
                if method.lower() not in HTTP_METHODS or not isinstance(operation, dict):
                    continue
                text = _describe_endpoint(spec, method, endpoint_path, operation)
                blocks.append(
                    Block(
                        text=text,
                        path=endpoint_path,
                        is_atomic=True,  # endpoint не режем на части
                        metadata={"method": method.upper(), "api_title": api_title},
                    )
                )
        return ParsedDocument(blocks=blocks)
