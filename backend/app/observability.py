from __future__ import annotations

import json
import logging
import sys
import threading
from collections import deque
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        return json.dumps(payload)


def setup_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("assistant")
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    root.propagate = False


class InMemorySpanExporter(SpanExporter):
    def __init__(self, max_spans: int = 500) -> None:
        self._spans: deque[dict[str, Any]] = deque(maxlen=max_spans)
        self._lock = threading.Lock()

    def export(self, spans: Any) -> SpanExportResult:
        with self._lock:
            for span in spans:
                self._spans.append(self._serialise(span))
        return SpanExportResult.SUCCESS

    @staticmethod
    def _serialise(span: ReadableSpan) -> dict[str, Any]:
        duration_ms = None
        if span.start_time and span.end_time:
            duration_ms = round((span.end_time - span.start_time) / 1_000_000, 3)
        return {
            "name": span.name,
            "trace_id": format(span.context.trace_id, "032x") if span.context else None,
            "span_id": format(span.context.span_id, "016x") if span.context else None,
            "parent_span_id": (
                format(span.parent.span_id, "016x") if span.parent else None
            ),
            "status": span.status.status_code.name if span.status else "UNSET",
            "duration_ms": duration_ms,
            "attributes": dict(span.attributes or {}),
        }

    def spans(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(reversed(self._spans))

    def shutdown(self) -> None:
        return None


_exporter = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(_exporter))
trace.set_tracer_provider(_provider)
tracer = trace.get_tracer("enterprise-multi-mcp-agent-router")


def get_spans() -> list[dict[str, Any]]:
    return _exporter.spans()
