"""MCP server over stdio using the official MCP Python SDK (v2 MCPServer).

Run with: python -m app.mcp_server
Caller role arrives through MCP_CALLER_ROLE, set by the spawning client.
Demonstration enterprise data lives in SQLite; see sample_data.
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server.mcpserver import MCPServer

from .config import get_settings
from .db import Database
from .rag import KnowledgeBase

ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}
CALLER_ROLE = os.getenv("MCP_CALLER_ROLE", "viewer")

settings = get_settings()
db = Database(settings)
kb = KnowledgeBase(settings)

server = MCPServer(
    name="enterprise-multi-mcp-agent-router-tools",
    description=(
        "Knowledge search and demonstration enterprise data tools with "
        "role checks and human approval for writes."
    ),
)


def _require(minimum: str) -> None:
    if ROLE_RANK.get(CALLER_ROLE, 0) < ROLE_RANK[minimum]:
        raise PermissionError(
            f"Role {CALLER_ROLE} cannot perform this operation; {minimum} required"
        )


@server.tool(description="Search the indexed enterprise knowledge base semantically.")
def search_knowledge_base(query: str, top_k: int = 4) -> dict[str, Any]:
    _require("viewer")
    if not query.strip():
        raise ValueError("query must not be empty")
    kb.ensure_seeded()
    chunks = kb.search(query, top_k=max(1, min(top_k, 10)))
    return {
        "query": query,
        "results": [{**chunk.citation(), "text": chunk.text} for chunk in chunks],
    }


@server.tool(description="Retrieve all indexed chunks for one document.")
def retrieve_document(source: str) -> dict[str, Any]:
    _require("viewer")
    if "/" in source or "\\" in source or ".." in source:
        raise ValueError("source must be a document name, not a path")
    kb.ensure_seeded()
    chunks = kb.retrieve_document(source)
    if not chunks:
        raise ValueError(f"Document not found: {source}")
    return {
        "source": source,
        "chunks": [{"chunk_id": c.chunk_id, "text": c.text} for c in chunks],
    }


@server.tool(
    description=(
        "Query demonstration enterprise data. Entity is customers, orders, "
        "or support_requests. Filters are validated field matches."
    )
)
def query_enterprise_data(
    entity: str, filters: dict[str, Any] | None = None, limit: int = 20
) -> dict[str, Any]:
    _require("viewer")
    rows = db.query_enterprise(entity, filters or {}, limit=limit)
    return {"entity": entity, "rows": rows, "demonstration_data": True}


@server.tool(
    description="Get one demonstration customer with orders and support requests."
)
def get_customer_information(customer_id: str) -> dict[str, Any]:
    _require("viewer")
    if not customer_id.strip():
        raise ValueError("customer_id must not be empty")
    customer = db.get_customer(customer_id.strip())
    if customer is None:
        raise ValueError(f"Customer not found: {customer_id}")
    return {"customer": customer, "demonstration_data": True}


@server.tool(
    description=(
        "Create a support request. Requires operator role and an approval "
        "record that a human has approved. Idempotent per approval."
    )
)
def create_approved_request(
    approval_id: str, customer_id: str, title: str, priority: str = "medium"
) -> dict[str, Any]:
    _require("operator")
    if priority not in {"low", "medium", "high", "critical"}:
        raise ValueError("priority must be low, medium, high, or critical")
    if not title.strip():
        raise ValueError("title must not be empty")
    approval = db.get_approval(approval_id)
    if approval is None:
        raise PermissionError("Unknown approval; human approval is required")
    if approval["status"] != "approved":
        raise PermissionError(
            f"Approval {approval_id} is {approval['status']}, not approved"
        )
    if approval.get("executed"):
        return {
            "status": "already_executed",
            "result": approval.get("result"),
            "demonstration_data": True,
        }
    details = approval["details"]
    if details.get("customer_id") != customer_id:
        raise PermissionError("Customer does not match the approved request")
    created = db.create_support_request(customer_id, title.strip(), priority)
    result = {
        "status": "created",
        "support_request": created,
        "demonstration_data": True,
    }
    db.mark_approval_executed(approval_id, result)
    db.audit(
        CALLER_ROLE,
        "mcp.create_approved_request",
        {"approval_id": approval_id, "request_id": created["id"]},
    )
    return result


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
