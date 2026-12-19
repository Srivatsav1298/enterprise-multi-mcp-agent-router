from conftest import OPERATOR, VIEWER
from fastapi.testclient import TestClient

from app.agents import SupervisorAgent


def test_intent_routing() -> None:
    assert SupervisorAgent.classify("How many days may employees work remotely?") == [
        "knowledge"
    ]
    assert "enterprise_data" in SupervisorAgent.classify("List open support requests")
    assert SupervisorAgent.classify(
        "Create a support request for Nordvik Shipping"
    ) == ["action"]


def test_evaluation_run_computes_real_metrics(client: TestClient) -> None:
    response = client.post(
        "/api/evaluations/run",
        json={"config_name": "pytest-local"},
        headers=OPERATOR,
    )
    assert response.status_code == 200
    body = response.json()
    metrics = body["metrics"]
    assert metrics["dataset_size"] == 9
    assert 0 <= metrics["answer_relevance"] <= 1
    assert metrics["retrieval_recall_at_k"] is not None
    assert metrics["tool_calling_success_rate"] == 1.0
    assert "unavailable" in metrics["llm_judge"]
    assert body["mlflow_run_id"]

    listed = client.get("/api/evaluations", headers=VIEWER).json()
    assert any(item["id"] == body["id"] for item in listed)
    detail = client.get(f"/api/evaluations/{body['id']}", headers=VIEWER)
    assert detail.status_code == 200
    assert len(detail.json()["details"]) == 9

    review = client.post(
        "/api/evaluations/human-review",
        json={
            "evaluation_id": body["id"],
            "reviewer": "pytest",
            "score": 4,
            "comment": "Grounded answers with citations.",
        },
        headers=OPERATOR,
    )
    assert review.status_code == 200
    detail = client.get(f"/api/evaluations/{body['id']}", headers=VIEWER).json()
    assert detail["human_reviews"][0]["score"] == 4


def test_observability_endpoints(client: TestClient) -> None:
    client.post(
        "/api/chat",
        json={"message": "When does escalation to the duty manager happen?"},
        headers=VIEWER,
    )
    summary = client.get("/api/observability/summary", headers=VIEWER)
    assert summary.status_code == 200
    assert summary.json()["spans_recorded"] > 0
    traces = client.get("/api/observability/traces", headers=VIEWER).json()
    names = {trace["name"] for trace in traces}
    assert "agent.supervisor" in names
    assert "rag.search" in names
    drift = client.get("/api/observability/drift", headers=VIEWER).json()
    assert drift["status"] in {"insufficient_data", "stable", "drift_detected"}
    assert "Basic" in drift["method"]
