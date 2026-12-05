"""Экспорт трейсов knowledge в OpenTelemetry (GenAI semantic conventions).

Выключено по умолчанию. Включается переменной OTEL_ENABLED=1 и требует
extra `otel` (opentelemetry-sdk + OTLP/HTTP-экспортер). Адрес коллектора -
стандартные переменные OTel: OTEL_EXPORTER_OTLP_ENDPOINT (по умолчанию
http://localhost:4318), OTEL_EXPORTER_OTLP_HEADERS, OTEL_SERVICE_NAME.

Соглашения - open-telemetry/semantic-conventions-genai (v0.1.0, статус
Development): у каждого запроса корневой span "{kind}" (INTERNAL), внутри
span на каждый этап конвейера; этап поиска - span "retrieval"
(gen_ai.operation.name=retrieval, gen_ai.retrieval.top_k), этап генерации -
span "chat {model}" (kind CLIENT) с gen_ai.provider.name,
gen_ai.request.model, gen_ai.usage.input_tokens / output_tokens.

Содержимое промптов и ответов по умолчанию НЕ отправляется (так требует
спецификация). OTEL_CAPTURE_CONTENT=1 добавляет gen_ai.input.messages,
gen_ai.output.messages и gen_ai.retrieval.query.text - помните, что там
фрагменты ваших документов.

Трейс сохраняется в SQLite как раньше; экспорт - дополнительная копия
в ваш коллектор (Jaeger, Tempo, Langfuse, Phoenix и т.п.). Никакой
телеметрии "домой" нет: без OTEL_ENABLED модуль ничего не делает.
"""

from __future__ import annotations

import os
from typing import Any

from loguru import logger

# Провайдеры приложения -> well-known значения gen_ai.provider.name
PROVIDER_NAMES = {
    "openai": "openai",
    "deepseek": "deepseek",
    "ollama": "ollama",
    "kimi": "moonshot_ai",
    "anthropic": "anthropic",
    "gemini": "gcp.gemini",
    "groq": "groq",
    "mistral": "mistral_ai",
    "xai": "x_ai",
    "qwen": "alibaba",
    "openrouter": "openrouter",
    "lmstudio": "lmstudio",
    "custom": "custom",
    "fake": "fake",
}

# Этапы трейса, которые соответствуют операциям GenAI
RETRIEVAL_STAGES = ("Поиск",)
GENERATION_STAGES = ("Генерация", "Ответ модели")


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


class OTelExporter:
    """Перекладывает сохранённый TraceBuilder в spans OpenTelemetry."""

    def __init__(self, tracer, capture_content: bool = False):
        self.tracer = tracer
        self.capture_content = capture_content

    def export(self, trace, config=None) -> None:
        from opentelemetry.trace import SpanKind, Status, StatusCode

        llm = config.llm if config is not None else None
        provider = PROVIDER_NAMES.get(llm.provider, llm.provider) if llm else "unknown"
        model = llm.model if llm else "unknown"
        start_ns = trace.started_unix_ns
        stages = trace.stages
        end_ns = start_ns + int(
            max([s.get("start_offset_ms", 0) + s["duration_ms"] for s in stages] or [0]) * 1e6
        )

        root = self.tracer.start_span(
            trace.kind, kind=SpanKind.INTERNAL, start_time=start_ns,
            attributes={
                "knowledge.trace_id": trace.id,
                "knowledge.kind": trace.kind,
                **({"gen_ai.conversation.id": trace.session_id} if trace.session_id else {}),
            },
        )
        from opentelemetry import trace as otel_trace

        ctx = otel_trace.set_span_in_context(root)
        for stage in stages:
            name = stage["name"]
            s_start = start_ns + int(stage.get("start_offset_ms", 0) * 1e6)
            s_end = s_start + int(stage["duration_ms"] * 1e6)
            attributes: dict[str, Any] = {"knowledge.stage": name}
            kind = SpanKind.INTERNAL
            span_name = name
            if name.startswith(RETRIEVAL_STAGES):
                span_name = "retrieval"
                attributes["gen_ai.operation.name"] = "retrieval"
                top_k = trace.params.get("top_k")
                if isinstance(top_k, int):
                    attributes["gen_ai.retrieval.top_k"] = top_k
                if self.capture_content:
                    if trace.question:
                        attributes["gen_ai.retrieval.query.text"] = trace.rewritten_query \
                            or trace.question
                    attributes["gen_ai.retrieval.documents"] = [
                        {"id": c.get("chunk_id", ""), "score": float(c.get("score") or 0)}
                        for c in trace.chunks
                    ]
            elif name.startswith(GENERATION_STAGES):
                kind = SpanKind.CLIENT
                span_name = f"chat {model}"
                usage = trace.usage or {}
                attributes.update({
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": provider,
                    "gen_ai.request.model": model,
                    "gen_ai.usage.input_tokens": int(usage.get("prompt_tokens") or 0),
                    "gen_ai.usage.output_tokens": int(usage.get("completion_tokens") or 0),
                })
                if llm is not None:
                    attributes["gen_ai.request.temperature"] = float(llm.temperature)
                    attributes["gen_ai.request.max_tokens"] = int(llm.max_tokens)
                if usage.get("cost_usd") is not None:
                    attributes["knowledge.cost_usd"] = float(usage["cost_usd"])
                if self.capture_content:
                    if trace.final_prompt:
                        attributes["gen_ai.input.messages"] = [
                            {"role": "user",
                             "parts": [{"type": "text", "content": trace.final_prompt}]}
                        ]
                    if trace.answer:
                        attributes["gen_ai.output.messages"] = [
                            {"role": "assistant",
                             "parts": [{"type": "text", "content": trace.answer}]}
                        ]
            span = self.tracer.start_span(
                span_name, context=ctx, kind=kind, start_time=s_start, attributes=attributes
            )
            span.end(end_time=s_end)
        if trace.answer is None and trace.kind in ("ask", "generate"):
            root.set_status(Status(StatusCode.ERROR))
        root.end(end_time=max(end_ns, start_ns + 1))


def build_exporter() -> OTelExporter | None:
    """Собрать экспортер, если OTEL_ENABLED включён и пакеты установлены."""
    if not _truthy(os.getenv("OTEL_ENABLED")):
        return None
    try:
        from opentelemetry import trace as otel_trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logger.warning(
            "OTEL_ENABLED=1, но пакеты OpenTelemetry не установлены: "
            "uv sync --extra otel (или KNOWLEDGE_EXTRAS с otel при сборке образа)"
        )
        return None
    resource = Resource.create(
        {"service.name": os.getenv("OTEL_SERVICE_NAME", "workbench-knowledge")}
    )
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    otel_trace.set_tracer_provider(provider)
    logger.info("Экспорт трейсов в OpenTelemetry включён")
    return OTelExporter(
        provider.get_tracer("workbench-knowledge"),
        capture_content=_truthy(os.getenv("OTEL_CAPTURE_CONTENT")),
    )
