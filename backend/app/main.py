from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .agents import ActionAgent, SupervisorAgent, usage_estimate
from .config import get_settings
from .db import Database
from .evaluation import EvaluationAgent, drift_report
from .observability import get_spans, setup_logging, tracer
from .rag import KnowledgeBase, parse_document
from .security import require_role

setup_logging()
settings = get_settings()
db = Database(settings)
kb = KnowledgeBase(settings)

app = FastAPI(
    title="Enterprise Multi MCP Agent Router",
    version="1.0.0",
    description=(
        "Multi-agent assistant with RAG, MCP tools, human approval, "
        "evaluation and observability. Local mode uses a deterministic "
        "extractive provider that is not an LLM."
    ),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None


class EvaluationRunRequest(BaseModel):
    config_name: str = Field(default="local-extractive-default", max_length=120)


class HumanReviewRequest(BaseModel):
    evaluation_id: str
    reviewer: str = Field(min_length=1, max_length=120)
    score: float = Field(ge=0, le=5)
    comment: str = Field(default="", max_length=2000)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "provider": settings.provider_label,
        "model": settings.model_label,
        "local_mode_note": (
            "Local extractive provider, not an LLM"
            if settings.model_provider != "bedrock"
            else "AWS Bedrock through Strands Agents"
        ),
        "indexed_chunks": kb.count(),
    }


async def _run_chat(payload: ChatRequest, role: str) -> dict[str, Any]:
    started = time.perf_counter()
    conversation_id = payload.conversation_id
    if not conversation_id or not db.conversation_exists(conversation_id):
        conversation_id = db.create_conversation(payload.message)
    db.add_message(conversation_id, "user", payload.message)
    supervisor = SupervisorAgent(db, kb, role=role, settings=settings)
    with tracer.start_as_current_span("api.chat") as span:
        span.set_attribute("conversation.id", conversation_id)
        try:
            result = await asyncio.wait_for(
                supervisor.handle(payload.message, conversation_id),
                timeout=settings.request_timeout_seconds,
            )
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504, detail="Chat request timed out"
            ) from exc
    db.add_message(conversation_id, "assistant", result.answer)
    latency_ms = (time.perf_counter() - started) * 1000
    db.log_request(
        result.topic,
        len(payload.message),
        result.retrieval_score,
        latency_ms,
        True,
    )
    db.audit(
        role,
        "chat.completed",
        {"conversation_id": conversation_id, "topic": result.topic},
    )
    return {
        "conversation_id": conversation_id,
        "answer": result.answer,
        "citations": result.citations,
        "timeline": [event.as_dict() for event in result.timeline],
        "provider": settings.provider_label,
        "model": settings.model_label,
        "usage": usage_estimate(settings, payload.message, result.answer, latency_ms),
        "approval": result.approval,
    }


@app.post("/api/chat")
async def chat(
    payload: ChatRequest, role: str = Depends(require_role("viewer"))
) -> dict[str, Any]:
    return await _run_chat(payload, role)


@app.post("/api/chat/stream")
async def chat_stream(
    payload: ChatRequest, role: str = Depends(require_role("viewer"))
) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        try:
            response = await _run_chat(payload, role)
        except HTTPException as exc:
            yield f"event: error\ndata: {json.dumps({'detail': exc.detail})}\n\n"
            return
        for event in response["timeline"]:
            yield f"event: timeline\ndata: {json.dumps(event)}\n\n"
        for word in response["answer"].split(" "):
            yield f"event: token\ndata: {json.dumps({'token': word + ' '})}\n\n"
            await asyncio.sleep(0.01)
        yield f"event: done\ndata: {json.dumps(response)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


@app.get("/api/conversations")
async def conversations(
    role: str = Depends(require_role("viewer")),
) -> list[dict[str, Any]]:
    return db.list_conversations()


@app.get("/api/conversations/{conversation_id}")
async def conversation(
    conversation_id: str, role: str = Depends(require_role("viewer"))
) -> dict[str, Any]:
    result = db.get_conversation(conversation_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return result


@app.get("/api/documents")
async def documents(
    role: str = Depends(require_role("viewer")),
) -> list[dict[str, Any]]:
    kb.ensure_seeded()
    return kb.list_documents()


@app.post("/api/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    role: str = Depends(require_role("operator")),
) -> dict[str, Any]:
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds 10 MB limit")
    try:
        text = parse_document(file.filename or "upload.txt", content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    chunks = kb.ingest_text(file.filename or "upload.txt", text)
    db.audit(role, "document.uploaded", {"name": file.filename, "chunks": chunks})
    return {"name": file.filename, "chunks": chunks, "status": "indexed"}


@app.post("/api/documents/reindex")
async def reindex(
    role: str = Depends(require_role("operator")),
) -> dict[str, Any]:
    result = kb.reindex_sample_data()
    db.audit(role, "document.reindexed", result)
    return result


@app.get("/api/approvals")
async def approvals(
    role: str = Depends(require_role("viewer")),
) -> list[dict[str, Any]]:
    return db.list_approvals()


@app.post("/api/approvals/{approval_id}/approve")
async def approve(
    approval_id: str, role: str = Depends(require_role("operator"))
) -> dict[str, Any]:
    approval = db.get_approval(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    if approval["status"] == "rejected":
        raise HTTPException(status_code=409, detail="Approval already rejected")
    if approval["status"] == "pending":
        approval = db.decide_approval(approval_id, "approved") or approval
    db.audit(role, "approval.approved", {"approval_id": approval_id})
    agent = ActionAgent(db, role)
    try:
        result = await agent.execute_approved(approval)
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"Approved action failed: {exc}"
        ) from exc
    updated = db.get_approval(approval_id) or approval
    updated["execution_result"] = result
    return updated


@app.post("/api/approvals/{approval_id}/reject")
async def reject(
    approval_id: str, role: str = Depends(require_role("operator"))
) -> dict[str, Any]:
    approval = db.get_approval(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    if approval.get("executed"):
        raise HTTPException(status_code=409, detail="Action already executed")
    updated = db.decide_approval(approval_id, "rejected")
    db.audit(role, "approval.rejected", {"approval_id": approval_id})
    return updated or approval


@app.post("/api/evaluations/run")
async def run_evaluation(
    payload: EvaluationRunRequest | None = None,
    role: str = Depends(require_role("operator")),
) -> dict[str, Any]:
    config_name = payload.config_name if payload else "local-extractive-default"
    agent = EvaluationAgent(db, kb, settings)
    result = await agent.run(config_name)
    db.audit(role, "evaluation.run", {"evaluation_id": result["id"]})
    return result


@app.get("/api/evaluations")
async def evaluations(
    role: str = Depends(require_role("viewer")),
) -> list[dict[str, Any]]:
    return db.list_evaluations()


@app.get("/api/evaluations/{evaluation_id}")
async def evaluation(
    evaluation_id: str, role: str = Depends(require_role("viewer"))
) -> dict[str, Any]:
    result = db.get_evaluation(evaluation_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    return result


@app.post("/api/evaluations/human-review")
async def human_review(
    payload: HumanReviewRequest,
    role: str = Depends(require_role("operator")),
) -> dict[str, Any]:
    try:
        return db.add_human_review(
            payload.evaluation_id,
            payload.reviewer,
            payload.score,
            payload.comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/observability/summary")
async def observability_summary(
    request: Request, role: str = Depends(require_role("viewer"))
) -> dict[str, Any]:
    rows = db.request_stats()
    spans = get_spans()
    latencies = [r["latency_ms"] for r in rows]
    scores = [r["retrieval_score"] for r in rows if r["retrieval_score"] is not None]
    return {
        "requests": len(rows),
        "mean_latency_ms": (
            round(sum(latencies) / len(latencies), 2) if latencies else None
        ),
        "mean_retrieval_score": (
            round(sum(scores) / len(scores), 4) if scores else None
        ),
        "spans_recorded": len(spans),
        "span_names": sorted({s["name"] for s in spans}),
        "provider": settings.provider_label,
        "model": settings.model_label,
        "audit_events": len(db.list_audit(limit=1000)),
    }


@app.get("/api/observability/traces")
async def observability_traces(
    role: str = Depends(require_role("viewer")),
) -> list[dict[str, Any]]:
    return get_spans()


@app.get("/api/observability/drift")
async def observability_drift(
    role: str = Depends(require_role("viewer")),
) -> dict[str, Any]:
    return drift_report(db)


@app.get("/api/audit")
async def audit(
    role: str = Depends(require_role("admin")),
) -> list[dict[str, Any]]:
    return db.list_audit()
