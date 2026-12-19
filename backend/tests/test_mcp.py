import asyncio

import pytest

from app.db import Database
from app.mcp_client import call_mcp_tool, list_mcp_tools


def test_mcp_tools_listed_over_stdio() -> None:
    tools = asyncio.run(list_mcp_tools("operator"))
    assert set(tools) == {
        "search_knowledge_base",
        "retrieve_document",
        "query_enterprise_data",
        "get_customer_information",
        "create_approved_request",
    }


def test_mcp_search_and_query_over_stdio() -> None:
    async def run() -> None:
        search = await call_mcp_tool(
            "search_knowledge_base",
            {"query": "critical incident first response", "top_k": 2},
            role="viewer",
        )
        assert search["results"]
        assert search["results"][0]["source"] == "support_sla.md"
        data = await call_mcp_tool(
            "query_enterprise_data",
            {"entity": "support_requests", "filters": {"status": "open"}},
            role="viewer",
        )
        assert data["demonstration_data"] is True
        assert all(row["status"] == "open" for row in data["rows"])

    asyncio.run(run())


def test_mcp_write_requires_approval_and_operator_role() -> None:
    async def run() -> None:
        # No approval record: must be refused.
        with pytest.raises(RuntimeError):
            await call_mcp_tool(
                "create_approved_request",
                {
                    "approval_id": "appr_missing",
                    "customer_id": "CUST-1001",
                    "title": "Should not be created",
                },
                role="operator",
            )
        # Viewer role: must be refused even with a real approval.
        db = Database()
        approval = db.create_approval(
            "create_support_request",
            "operator",
            {"customer_id": "CUST-1001", "title": "Viewer attempt", "priority": "low"},
            idempotency_key="test-viewer-attempt",
        )
        db.decide_approval(approval["id"], "approved")
        with pytest.raises(RuntimeError):
            await call_mcp_tool(
                "create_approved_request",
                {
                    "approval_id": approval["id"],
                    "customer_id": "CUST-1001",
                    "title": "Viewer attempt",
                    "priority": "low",
                },
                role="viewer",
            )

    asyncio.run(run())


def test_mcp_invalid_entity_rejected() -> None:
    async def run() -> None:
        with pytest.raises(RuntimeError):
            await call_mcp_tool(
                "query_enterprise_data",
                {"entity": "users; DROP TABLE customers"},
                role="viewer",
            )

    asyncio.run(run())
