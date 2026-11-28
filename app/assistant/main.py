import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    tracer = telemetry.tracer
    with tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)

        # Pergunta sobre a situação do próprio colaborador: a resposta depende de dados de uma pessoa que mudam no
        # hr-fake, então não é reaproveitável — não lê nem grava cache (ADR 0001, INC-02).
        personal = bool(x_employee_id) and hr.is_personal(question)
        cacheable = not personal

        # Um span de cache em toda requisição, com a decisão tomada: bypass, exact_hit, semantic_hit ou miss.
        embedding = None
        with tracer.start_as_current_span("cache.lookup") as step:
            step.set_attribute("app.cache.eligible", cacheable)
            if not cacheable:
                step.set_attribute("app.cache.result", "bypass")
            else:
                with tracer.start_as_current_span("cache.exact.lookup"):
                    cached = cache.get_exact(tenant_id, question)
                if cached is not None:
                    step.set_attribute("app.cache.result", "exact_hit")
                    span.set_attribute("app.origin", "exact_cache")
                    return {**cached, "origin": "exact_cache"}
                embedding = llm.embed([question])[0]
                with tracer.start_as_current_span("cache.semantic.lookup"):
                    semantic = cache.get_semantic(tenant_id, embedding)
                if semantic is not None:
                    response, similarity = semantic
                    step.set_attribute("app.cache.result", "semantic_hit")
                    span.set_attribute("app.origin", "semantic_cache")
                    span.set_attribute("app.semantic_similarity", similarity)
                    return {**response, "origin": "semantic_cache"}
                step.set_attribute("app.cache.result", "miss")
        if embedding is None:
            embedding = llm.embed([question])[0]

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.employee.lookup"):
                employee = hr.get_employee(tenant_id, x_employee_id)
        sensitive = telemetry.sensitive_values(employee)
        with tracer.start_as_current_span("retrieval.search") as step:
            chunks = retrieval.search(tenant_id, embedding)
            step.set_attribute("app.retrieval.chunks", len(chunks))
            step.set_attribute("app.retrieval.doc_ids", sorted({c["doc_id"] for c in chunks}))
        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages, sensitive)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Saída: a resposta não leva ao colaborador contato externo nem pedido de credencial (ADR 0004).
        violations = guard.check_output(answer, tenant_id)
        span.set_attribute("app.guard.output_blocked", bool(violations))
        if violations:
            log.warning("resposta bloqueada tenant=%s regras=%s", tenant_id, [v.split(":")[0] for v in violations])
            response = {"answer": guard.SAFE_ANSWER, "sources": []}

        if cacheable and employee is None and not violations:
            with tracer.start_as_current_span("cache.store"):
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        span.set_attribute("app.origin", "model")
        span.set_attribute("app.sources", [s["document_id"] for s in response["sources"]])
        telemetry.capture(span, "app.answer", response["answer"], sensitive)
        return {**response, "origin": "model"}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # Publicação: conteúdo hostil é recusado com o motivo, antes de entrar na base (ADR 0004).
    reasons = guard.validate_document(tenant_id, body.title, body.content)
    if reasons:
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado: conteúdo não permitido na base de conhecimento",
            "doc_id": body.doc_id, "reasons": reasons})
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
