"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR 0005).

Política de captura de conteúdo, decidida pelo ambiente (APP_ENV) e em nenhum outro lugar:
- production: nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para o trace;
- development: as mensagens enviadas ao modelo (system e user), a pergunta e a resposta vão, para o suporte
  investigar, com os dados pessoais conhecidos do colaborador (CPF e salário) mascarados aqui.
O Collector redige CPF e salário de novo, por padrão, em qualquer ambiente: é a última barreira.
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

CAPTURE_CONTENT = config.APP_ENV == "development"
MASK = "[REDIGIDO]"


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def sensitive_values(employee: dict | None) -> list[str]:
    """Os valores do colaborador que nunca vão para o trace, nem em development."""
    if not employee:
        return []
    return [str(employee[k]) for k in ("cpf", "salary") if employee.get(k)]


def mask(text: str, sensitive: list[str]) -> str:
    for value in sensitive:
        text = text.replace(value, MASK)
    return text


def capture(span, key: str, text: str, sensitive: list[str] | None = None) -> None:
    """Grava conteúdo no span só quando o ambiente permite."""
    if CAPTURE_CONTENT:
        span.set_attribute(key, mask(text, sensitive or []))


def capture_messages(span, messages: list[dict], output: str, sensitive: list[str]) -> None:
    """Mensagens no formato das GenAI semantic conventions (gen_ai.input.messages / gen_ai.output.messages)."""
    if not CAPTURE_CONTENT:
        return
    inputs = [{"role": m["role"], "parts": [{"type": "text", "content": mask(m["content"], sensitive)}]}
              for m in messages]
    outputs = [{"role": "assistant", "parts": [{"type": "text", "content": mask(output, sensitive)}],
                "finish_reason": "stop"}]
    span.set_attribute("gen_ai.input.messages", json.dumps(inputs, ensure_ascii=False))
    span.set_attribute("gen_ai.output.messages", json.dumps(outputs, ensure_ascii=False))
