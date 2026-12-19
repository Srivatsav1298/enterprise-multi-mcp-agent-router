from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import Settings, get_settings


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:16]}"


class Database:
    """SQLite store for conversations, approvals, audit, demo enterprise data."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.path: Path = self.settings.db_path
        self._init_schema()
        self._seed_enterprise_data()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations(
                    id TEXT PRIMARY KEY, title TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE IF NOT EXISTS messages(
                    id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT,
                    content TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS approvals(
                    id TEXT PRIMARY KEY, action TEXT, status TEXT, requested_by TEXT,
                    details TEXT, idempotency_key TEXT UNIQUE,
                    executed INTEGER DEFAULT 0,
                    result TEXT, created_at TEXT, decided_at TEXT);
                CREATE TABLE IF NOT EXISTS audit_log(
                    id TEXT PRIMARY KEY, actor TEXT, action TEXT, details TEXT,
                    created_at TEXT);
                CREATE TABLE IF NOT EXISTS customers(
                    id TEXT PRIMARY KEY, name TEXT, segment TEXT, region TEXT,
                    status TEXT, account_manager TEXT);
                CREATE TABLE IF NOT EXISTS orders(
                    id TEXT PRIMARY KEY, customer_id TEXT, product TEXT,
                    amount_usd REAL, status TEXT, order_date TEXT);
                CREATE TABLE IF NOT EXISTS support_requests(
                    id TEXT PRIMARY KEY, customer_id TEXT, title TEXT,
                    priority TEXT, status TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS evaluations(
                    id TEXT PRIMARY KEY, config_name TEXT, metrics TEXT,
                    details TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS human_reviews(
                    id TEXT PRIMARY KEY, evaluation_id TEXT, reviewer TEXT,
                    score REAL, comment TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS request_log(
                    id TEXT PRIMARY KEY, topic TEXT, input_length INTEGER,
                    retrieval_score REAL, latency_ms REAL, success INTEGER,
                    created_at TEXT);
                """
            )

    def _seed_enterprise_data(self) -> None:
        seed_file = self.settings.sample_data_dir / "enterprise.json"
        if not seed_file.exists():
            return
        with self.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
            if count:
                return
            data = json.loads(seed_file.read_text(encoding="utf-8"))
            for row in data.get("customers", []):
                conn.execute(
                    "INSERT OR IGNORE INTO customers VALUES (?,?,?,?,?,?)",
                    (
                        row["id"],
                        row["name"],
                        row["segment"],
                        row["region"],
                        row["status"],
                        row["account_manager"],
                    ),
                )
            for row in data.get("orders", []):
                conn.execute(
                    "INSERT OR IGNORE INTO orders VALUES (?,?,?,?,?,?)",
                    (
                        row["id"],
                        row["customer_id"],
                        row["product"],
                        row["amount_usd"],
                        row["status"],
                        row["order_date"],
                    ),
                )
            for row in data.get("support_requests", []):
                conn.execute(
                    "INSERT OR IGNORE INTO support_requests VALUES (?,?,?,?,?,?)",
                    (
                        row["id"],
                        row["customer_id"],
                        row["title"],
                        row["priority"],
                        row["status"],
                        row["created_at"],
                    ),
                )

    # conversations -----------------------------------------------------
    def create_conversation(self, title: str) -> str:
        cid = new_id("conv_")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO conversations VALUES (?,?,?,?)",
                (cid, title[:80], now_iso(), now_iso()),
            )
        return cid

    def conversation_exists(self, cid: str) -> bool:
        with self.connect() as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM conversations WHERE id=?", (cid,)
                ).fetchone()
                is not None
            )

    def add_message(self, cid: str, role: str, content: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO messages VALUES (?,?,?,?,?)",
                (new_id("msg_"), cid, role, content, now_iso()),
            )
            conn.execute(
                "UPDATE conversations SET updated_at=? WHERE id=?",
                (now_iso(), cid),
            )

    def list_conversations(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT c.*, COUNT(m.id) AS message_count FROM conversations c
                   LEFT JOIN messages m ON m.conversation_id=c.id
                   GROUP BY c.id ORDER BY c.updated_at DESC"""
            ).fetchall()
        return [dict(r) for r in rows]

    def get_conversation(self, cid: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            conv = conn.execute(
                "SELECT * FROM conversations WHERE id=?", (cid,)
            ).fetchone()
            if conv is None:
                return None
            msgs = conn.execute(
                "SELECT role, content, created_at FROM messages "
                "WHERE conversation_id=? ORDER BY created_at, rowid",
                (cid,),
            ).fetchall()
        result = dict(conv)
        result["messages"] = [dict(m) for m in msgs]
        return result

    def recent_messages(self, cid: str, limit: int = 6) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE conversation_id=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (cid, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # approvals / audit -------------------------------------------------
    def create_approval(
        self,
        action: str,
        requested_by: str,
        details: dict[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM approvals WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                return self._approval_dict(existing)
            aid = new_id("appr_")
            conn.execute(
                "INSERT INTO approvals(id,action,status,requested_by,details,"
                "idempotency_key,created_at) VALUES (?,?,?,?,?,?,?)",
                (
                    aid,
                    action,
                    "pending",
                    requested_by,
                    json.dumps(details),
                    idempotency_key,
                    now_iso(),
                ),
            )
            row = conn.execute("SELECT * FROM approvals WHERE id=?", (aid,)).fetchone()
        self.audit(
            requested_by, "approval.created", {"approval_id": aid, "action": action}
        )
        return self._approval_dict(row)

    @staticmethod
    def _approval_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["details"] = json.loads(result["details"] or "{}")
        if result.get("result"):
            try:
                result["result"] = json.loads(result["result"])
            except json.JSONDecodeError:
                pass
        return result

    def list_approvals(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals ORDER BY created_at DESC"
            ).fetchall()
        return [self._approval_dict(r) for r in rows]

    def get_approval(self, aid: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id=?", (aid,)).fetchone()
        return self._approval_dict(row) if row else None

    def decide_approval(self, aid: str, status: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE approvals SET status=?, decided_at=? "
                "WHERE id=? AND status='pending'",
                (status, now_iso(), aid),
            )
        return self.get_approval(aid)

    def mark_approval_executed(self, aid: str, result: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE approvals SET executed=1, result=? WHERE id=?",
                (json.dumps(result), aid),
            )

    def audit(self, actor: str, action: str, details: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO audit_log VALUES (?,?,?,?,?)",
                (new_id("aud_"), actor, action, json.dumps(details), now_iso()),
            )

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # enterprise demo data ----------------------------------------------
    def query_enterprise(
        self, entity: str, filters: dict[str, Any], limit: int = 20
    ) -> list[dict[str, Any]]:
        allowed = {
            "customers": {"id", "name", "segment", "region", "status"},
            "orders": {"id", "customer_id", "product", "status"},
            "support_requests": {"id", "customer_id", "priority", "status"},
        }
        if entity not in allowed:
            raise ValueError(f"Unsupported entity: {entity}")
        clauses: list[str] = []
        params: list[Any] = []
        for key, value in filters.items():
            if key not in allowed[entity]:
                raise ValueError(f"Unsupported filter for {entity}: {key}")
            clauses.append(f"{key} LIKE ?")
            params.append(f"%{value}%")
        sql = f"SELECT * FROM {entity}"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " LIMIT ?"
        params.append(max(1, min(limit, 100)))
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_customer(self, customer_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM customers WHERE id=? OR name LIKE ?",
                (customer_id, f"%{customer_id}%"),
            ).fetchone()
            if row is None:
                return None
            customer = dict(row)
            customer["orders"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM orders WHERE customer_id=?", (customer["id"],)
                ).fetchall()
            ]
            customer["support_requests"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM support_requests WHERE customer_id=?",
                    (customer["id"],),
                ).fetchall()
            ]
        return customer

    def create_support_request(
        self, customer_id: str, title: str, priority: str
    ) -> dict[str, Any]:
        rid = new_id("SR-")
        with self.connect() as conn:
            customer = conn.execute(
                "SELECT id FROM customers WHERE id=?", (customer_id,)
            ).fetchone()
            if customer is None:
                raise ValueError(f"Unknown customer: {customer_id}")
            conn.execute(
                "INSERT INTO support_requests VALUES (?,?,?,?,?,?)",
                (rid, customer_id, title, priority, "open", now_iso()),
            )
            row = conn.execute(
                "SELECT * FROM support_requests WHERE id=?", (rid,)
            ).fetchone()
        return dict(row)

    # evaluations / request log ------------------------------------------
    def save_evaluation(
        self, config_name: str, metrics: dict[str, Any], details: Any
    ) -> str:
        eid = new_id("eval_")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO evaluations VALUES (?,?,?,?,?)",
                (eid, config_name, json.dumps(metrics), json.dumps(details), now_iso()),
            )
        return eid

    def list_evaluations(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, config_name, metrics, created_at FROM evaluations "
                "ORDER BY created_at DESC"
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["metrics"] = json.loads(item["metrics"])
            result.append(item)
        return result

    def get_evaluation(self, eid: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM evaluations WHERE id=?", (eid,)
            ).fetchone()
            if row is None:
                return None
            item = dict(row)
            item["metrics"] = json.loads(item["metrics"])
            item["details"] = json.loads(item["details"])
            reviews = conn.execute(
                "SELECT * FROM human_reviews WHERE evaluation_id=?", (eid,)
            ).fetchall()
            item["human_reviews"] = [dict(r) for r in reviews]
        return item

    def add_human_review(
        self, evaluation_id: str, reviewer: str, score: float, comment: str
    ) -> dict[str, Any]:
        rid = new_id("rev_")
        with self.connect() as conn:
            if (
                conn.execute(
                    "SELECT 1 FROM evaluations WHERE id=?", (evaluation_id,)
                ).fetchone()
                is None
            ):
                raise ValueError("Unknown evaluation")
            conn.execute(
                "INSERT INTO human_reviews VALUES (?,?,?,?,?,?)",
                (rid, evaluation_id, reviewer, score, comment, now_iso()),
            )
        return {
            "id": rid,
            "evaluation_id": evaluation_id,
            "reviewer": reviewer,
            "score": score,
            "comment": comment,
            "created_at": now_iso(),
        }

    def log_request(
        self,
        topic: str,
        input_length: int,
        retrieval_score: float | None,
        latency_ms: float,
        success: bool,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO request_log VALUES (?,?,?,?,?,?,?)",
                (
                    new_id("req_"),
                    topic,
                    input_length,
                    retrieval_score,
                    latency_ms,
                    int(success),
                    now_iso(),
                ),
            )

    def request_stats(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM request_log ORDER BY created_at"
            ).fetchall()
        return [dict(r) for r in rows]
