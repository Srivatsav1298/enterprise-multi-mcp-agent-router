from conftest import ADMIN, OPERATOR, VIEWER
from fastapi.testclient import TestClient


def test_health_labels_local_provider(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "local-extractive"
    assert "not an LLM" in body["model"]


def test_auth_required_and_roles_enforced(client: TestClient) -> None:
    assert client.get("/api/documents").status_code == 401
    assert (
        client.get("/api/documents", headers={"X-API-Key": "wrong"}).status_code == 401
    )
    # Viewer cannot run evaluations or approve actions.
    assert (
        client.post("/api/evaluations/run", json={}, headers=VIEWER).status_code == 403
    )
    assert client.get("/api/audit", headers=OPERATOR).status_code == 403
    assert client.get("/api/audit", headers=ADMIN).status_code == 200


def test_knowledge_chat_returns_citations_and_timeline(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/chat",
        json={"message": "How many days per week may employees work remotely?"},
        headers=VIEWER,
    )
    assert response.status_code == 200
    body = response.json()
    assert "three days" in body["answer"]
    assert body["citations"][0]["source"] == "remote_work_policy.md"
    agents = {event["agent"] for event in body["timeline"]}
    assert "Supervisor Agent" in agents
    assert "Knowledge Retrieval Agent" in agents
    assert body["usage"]["latency_ms"] > 0


def test_out_of_scope_question_is_refused(client: TestClient) -> None:
    response = client.post(
        "/api/chat",
        json={
            "message": "What is the company policy on pet insurance for office dogs?"
        },
        headers=VIEWER,
    )
    assert response.status_code == 200
    assert "do not have enough information" in response.json()["answer"]


def test_enterprise_data_chat_uses_mcp(client: TestClient) -> None:
    response = client.post(
        "/api/chat",
        json={"message": "Show customer information for Nordvik Shipping"},
        headers=VIEWER,
    )
    assert response.status_code == 200
    body = response.json()
    assert "Nordvik Shipping" in body["answer"]
    assert any(
        "get_customer_information" in event["detail"] for event in body["timeline"]
    )


def test_approval_workflow_and_idempotency(client: TestClient) -> None:
    response = client.post(
        "/api/chat",
        json={
            "message": "Create a support request for Alpen Retail Group "
            "titled Checkout export failing"
        },
        headers=OPERATOR,
    )
    body = response.json()
    approval = body["approval"]
    assert approval and approval["status"] == "pending"
    # Viewer cannot approve.
    assert (
        client.post(
            f"/api/approvals/{approval['id']}/approve", headers=VIEWER
        ).status_code
        == 403
    )
    approved = client.post(f"/api/approvals/{approval['id']}/approve", headers=OPERATOR)
    assert approved.status_code == 200
    result = approved.json()["execution_result"]
    assert result["status"] == "created"
    request_id = result["support_request"]["id"]
    # Approving again must not create a duplicate.
    again = client.post(f"/api/approvals/{approval['id']}/approve", headers=OPERATOR)
    assert again.json()["execution_result"]["support_request"]["id"] == request_id


def test_rejected_approval_never_executes(client: TestClient) -> None:
    response = client.post(
        "/api/chat",
        json={
            "message": "Create a support request for Bluefin Logistics "
            "titled Route report delay"
        },
        headers=OPERATOR,
    )
    approval_id = response.json()["approval"]["id"]
    rejected = client.post(f"/api/approvals/{approval_id}/reject", headers=OPERATOR)
    assert rejected.json()["status"] == "rejected"
    assert (
        client.post(
            f"/api/approvals/{approval_id}/approve", headers=OPERATOR
        ).status_code
        == 409
    )


def test_conversation_history_persists(client: TestClient) -> None:
    first = client.post(
        "/api/chat",
        json={"message": "What is the first response time for critical incidents?"},
        headers=VIEWER,
    ).json()
    cid = first["conversation_id"]
    conversation = client.get(f"/api/conversations/{cid}", headers=VIEWER)
    assert conversation.status_code == 200
    roles = [m["role"] for m in conversation.json()["messages"]]
    assert roles == ["user", "assistant"]
    assert client.get("/api/conversations/nope", headers=VIEWER).status_code == 404


def test_document_upload_and_reindex(client: TestClient) -> None:
    upload = client.post(
        "/api/documents/upload",
        files={
            "file": (
                "expense_policy.md",
                b"# Expense Policy\n\nMeal expenses are reimbursed up to "
                b"forty euros per day with receipts.",
                "text/markdown",
            )
        },
        headers=OPERATOR,
    )
    assert upload.status_code == 200
    assert upload.json()["chunks"] >= 1
    answer = client.post(
        "/api/chat",
        json={"message": "How much meal expense reimbursement is allowed?"},
        headers=VIEWER,
    ).json()
    assert "forty euros" in answer["answer"]
    reindex = client.post("/api/documents/reindex", headers=OPERATOR)
    assert reindex.status_code == 200
    assert reindex.json()["total_chunks"] >= 6


def test_streaming_chat_emits_sse_events(client: TestClient) -> None:
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={"message": "How long are customer account records retained?"},
        headers=VIEWER,
    ) as response:
        text = "".join(response.iter_text())
    assert "event: timeline" in text
    assert "event: token" in text
    assert "event: done" in text
    assert "seven years" in text


def test_invalid_chat_payload_rejected(client: TestClient) -> None:
    assert (
        client.post("/api/chat", json={"message": ""}, headers=VIEWER).status_code
        == 422
    )
