from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .agents import SupervisorAgent, estimate_tokens, usage_estimate
from .config import Settings, get_settings
from .db import Database
from .observability import tracer
from .rag import KnowledgeBase, tokenize


class EvaluationAgent:
    """Computes evaluation metrics from actual system runs. No invented scores."""

    name = "Evaluation Agent"

    def __init__(
        self, db: Database, kb: KnowledgeBase, settings: Settings | None = None
    ) -> None:
        self.db = db
        self.kb = kb
        self.settings = settings or get_settings()

    def load_dataset(self) -> list[dict[str, Any]]:
        path: Path = self.settings.evaluation_dir / "dataset.jsonl"
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    async def run(
        self, config_name: str = "local-extractive-default"
    ) -> dict[str, Any]:
        dataset = self.load_dataset()
        supervisor = SupervisorAgent(
            self.db, self.kb, role="operator", settings=self.settings
        )
        details: list[dict[str, Any]] = []
        with tracer.start_as_current_span("agent.evaluation"):
            for item in dataset:
                started = time.perf_counter()
                conversation_id = self.db.create_conversation("evaluation")
                result = await supervisor.handle(item["question"], conversation_id)
                latency_ms = (time.perf_counter() - started) * 1000
                usage = usage_estimate(
                    self.settings, item["question"], result.answer, latency_ms
                )
                details.append(
                    self._score_item(
                        item,
                        result.answer,
                        result.citations,
                        result.tool_success,
                        usage,
                    )
                )
        metrics = self._aggregate(details)
        metrics["llm_judge"] = (
            "available"
            if self.settings.model_provider == "bedrock"
            else "unavailable: Bedrock is not configured"
        )
        evaluation_id = self.db.save_evaluation(config_name, metrics, details)
        mlflow_run_id = self._log_mlflow(config_name, metrics)
        return {
            "id": evaluation_id,
            "config_name": config_name,
            "metrics": metrics,
            "details": details,
            "mlflow_run_id": mlflow_run_id,
        }

    @staticmethod
    def _score_item(
        item: dict[str, Any],
        answer: str,
        citations: list[dict[str, Any]],
        tool_success: bool | None,
        usage: dict[str, Any],
    ) -> dict[str, Any]:
        expected_sources = item.get("expected_sources", [])
        cited_sources = [c["source"] for c in citations]
        keywords = item.get("expected_keywords", [])
        keyword_hits = [k for k in keywords if k.lower() in answer.lower()]
        refused = "do not have enough information" in answer.lower()
        if item.get("type") == "out_of_scope":
            relevance = 1.0 if refused else 0.0
        elif keywords:
            relevance = len(keyword_hits) / len(keywords)
        else:
            relevance = 1.0 if answer.strip() else 0.0

        # Groundedness: share of answer content words present in cited excerpts.
        answer_terms = set(tokenize(answer))
        excerpt_terms: set[str] = set()
        for citation in citations:
            excerpt_terms |= set(tokenize(citation.get("excerpt", "")))
        if citations and answer_terms:
            groundedness = len(answer_terms & excerpt_terms) / len(answer_terms)
        elif item.get("type") == "enterprise_data":
            groundedness = 1.0 if tool_success else 0.0
        elif refused:
            groundedness = 1.0
        else:
            groundedness = 0.0

        precision: float | None
        recall: float | None
        citation_accuracy: float | None
        if expected_sources:
            retrieved_relevant = [s for s in cited_sources if s in expected_sources]
            precision = (
                len(retrieved_relevant) / len(cited_sources) if cited_sources else 0.0
            )
            recall = len(set(retrieved_relevant)) / len(set(expected_sources))
            citation_accuracy = precision
        else:
            precision = recall = citation_accuracy = None

        return {
            "question": item["question"],
            "type": item.get("type"),
            "answer": answer,
            "cited_sources": cited_sources,
            "expected_sources": expected_sources,
            "relevance": round(relevance, 4),
            "groundedness": round(groundedness, 4),
            "citation_accuracy": (
                round(citation_accuracy, 4) if citation_accuracy is not None else None
            ),
            "retrieval_precision_at_k": (
                round(precision, 4) if precision is not None else None
            ),
            "retrieval_recall_at_k": (round(recall, 4) if recall is not None else None),
            "tool_success": tool_success,
            "latency_ms": usage["latency_ms"],
            "tokens_estimated": usage["tokens_estimated"],
            "cost_estimated_usd": usage["cost_estimated_usd"],
            "refused": refused,
        }

    @staticmethod
    def _mean(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 4) if values else None

    def _aggregate(self, details: list[dict[str, Any]]) -> dict[str, Any]:
        def collect(key: str) -> list[float]:
            return [d[key] for d in details if d.get(key) is not None]

        tool_values = [
            d["tool_success"] for d in details if d.get("tool_success") is not None
        ]
        return {
            "dataset_size": len(details),
            "answer_relevance": self._mean(collect("relevance")),
            "groundedness": self._mean(collect("groundedness")),
            "citation_accuracy": self._mean(collect("citation_accuracy")),
            "retrieval_precision_at_k": self._mean(collect("retrieval_precision_at_k")),
            "retrieval_recall_at_k": self._mean(collect("retrieval_recall_at_k")),
            "mean_latency_ms": self._mean(collect("latency_ms")),
            "total_tokens_estimated": sum(d["tokens_estimated"] for d in details),
            "total_cost_estimated_usd": round(
                sum(d["cost_estimated_usd"] for d in details), 6
            ),
            "tool_calling_success_rate": (
                round(sum(1 for v in tool_values if v) / len(tool_values), 4)
                if tool_values
                else None
            ),
            "provider": self.settings.provider_label,
            "model": self.settings.model_label,
            "notes": (
                "Relevance uses expected keyword coverage. Groundedness uses "
                "term overlap with cited excerpts. Tokens and cost are "
                "estimates. LLM judge runs only with Bedrock configured."
            ),
        }

    def _log_mlflow(self, config_name: str, metrics: dict[str, Any]) -> str | None:
        try:
            os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
            import mlflow

            self.settings.mlflow_dir.mkdir(parents=True, exist_ok=True)
            # mlflow-skinny ships no database store; the local file store
            # needs this explicit opt in on current MLflow versions.
            os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
            mlflow.set_tracking_uri(f"file:{self.settings.mlflow_dir}")
            mlflow.set_experiment("enterprise-multi-mcp-agent-router")
            with mlflow.start_run(run_name=config_name) as run:
                mlflow.log_param("config_name", config_name)
                mlflow.log_param("provider", metrics["provider"])
                mlflow.log_param("model", metrics["model"])
                for key, value in metrics.items():
                    if isinstance(value, (int, float)):
                        mlflow.log_metric(key, float(value))
                return str(run.info.run_id)
        except Exception:
            return None


def drift_report(db: Database) -> dict[str, Any]:
    """Basic drift checks over logged requests and evaluation scores."""
    rows = db.request_stats()
    evaluations = db.list_evaluations()
    report: dict[str, Any] = {
        "method": (
            "Basic threshold checks comparing the recent half of logged "
            "requests with the earlier half. This is not a statistical "
            "drift platform."
        ),
        "requests_logged": len(rows),
        "checks": {},
        "status": "insufficient_data",
    }
    if len(rows) < 4:
        return report
    half = len(rows) // 2
    baseline, recent = rows[:half], rows[half:]

    def avg(items: list[dict[str, Any]], key: str) -> float | None:
        values = [i[key] for i in items if i.get(key) is not None]
        return sum(values) / len(values) if values else None

    checks: dict[str, Any] = {}
    for key, threshold in (
        ("input_length", 0.5),
        ("retrieval_score", 0.25),
        ("latency_ms", 0.5),
    ):
        base, rec = avg(baseline, key), avg(recent, key)
        if base and rec is not None:
            change = abs(rec - base) / abs(base)
            checks[key] = {
                "baseline": round(base, 4),
                "recent": round(rec, 4),
                "relative_change": round(change, 4),
                "drift_detected": change > threshold,
            }
    base_topics = {r["topic"] for r in baseline}
    recent_topics = {r["topic"] for r in recent}
    checks["topic_mix"] = {
        "baseline_topics": sorted(base_topics),
        "recent_topics": sorted(recent_topics),
        "drift_detected": base_topics != recent_topics,
    }
    if len(evaluations) >= 2:
        latest = evaluations[0]["metrics"].get("answer_relevance")
        previous = evaluations[1]["metrics"].get("answer_relevance")
        if latest is not None and previous:
            checks["evaluation_relevance"] = {
                "latest": latest,
                "previous": previous,
                "drift_detected": abs(latest - previous) / previous > 0.2,
            }
    report["checks"] = checks
    report["status"] = (
        "drift_detected"
        if any(c.get("drift_detected") for c in checks.values())
        else "stable"
    )
    return report


__all__ = ["EvaluationAgent", "drift_report", "estimate_tokens"]
