"""用量记账（Repository）：SQLite 持久化 Token/Cost/TTFT/Latency/重试/fallback/错误（PPT6 八节）。"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class CallRecord:
    trace_id: str
    requested_model: str
    resolved_model: str
    provider: str
    call_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    run_id: str | None = None
    step_id: str | None = None
    prompt_name: str | None = None
    prompt_version: str | None = None
    prompt_hash: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    cost: float = 0.0
    ttft_ms: float | None = None
    latency_ms: float = 0.0
    attempts: int = 1
    retries: int = 0
    fallback_from: str | None = None
    finish_reason: str | None = None
    status: str = "ok"
    error_code: str | None = None
    rejection_reasons: list[dict[str, str]] = field(default_factory=list)
    client_fingerprint: str | None = None  # 调用方应用标识（API Key 短指纹）
    degraded: bool = False  # 模态降级（剥离媒体降级到文本模型）
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  trace_id TEXT, run_id TEXT, step_id TEXT, call_id TEXT PRIMARY KEY,
  requested_model TEXT, resolved_model TEXT, provider TEXT,
  prompt_name TEXT, prompt_version TEXT, prompt_hash TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER, reasoning_tokens INTEGER,
  cost REAL, ttft_ms REAL, latency_ms REAL,
  attempts INTEGER, retries INTEGER, fallback_from TEXT,
  finish_reason TEXT, status TEXT, error_code TEXT,
  rejection_reasons TEXT, client_fingerprint TEXT, degraded INTEGER DEFAULT 0, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_calls_trace ON calls(trace_id);
CREATE INDEX IF NOT EXISTS idx_calls_run ON calls(run_id);
CREATE TABLE IF NOT EXISTS checkpoints (
  request_id TEXT PRIMARY KEY,
  model TEXT,
  status TEXT,
  content TEXT,
  updated_at TEXT
);
"""


class UsageRepository:
    def __init__(self, path: str = ":memory:"):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            try:  # 老库迁移：新增 degraded 列
                self._conn.execute("ALTER TABLE calls ADD COLUMN degraded INTEGER DEFAULT 0")
                self._conn.commit()
            except sqlite3.OperationalError:
                pass  # 列已存在

    def insert(self, rec: CallRecord) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO calls (
                   trace_id, run_id, step_id, call_id,
                   requested_model, resolved_model, provider,
                   prompt_name, prompt_version, prompt_hash,
                   input_tokens, output_tokens, cached_tokens, reasoning_tokens,
                   cost, ttft_ms, latency_ms,
                   attempts, retries, fallback_from,
                   finish_reason, status, error_code,
                   rejection_reasons, client_fingerprint, degraded, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rec.trace_id, rec.run_id, rec.step_id, rec.call_id,
                    rec.requested_model, rec.resolved_model, rec.provider,
                    rec.prompt_name, rec.prompt_version, rec.prompt_hash,
                    rec.input_tokens, rec.output_tokens, rec.cached_tokens, rec.reasoning_tokens,
                    rec.cost, rec.ttft_ms, rec.latency_ms,
                    rec.attempts, rec.retries, rec.fallback_from,
                    rec.finish_reason, rec.status, rec.error_code,
                    json.dumps(rec.rejection_reasons, ensure_ascii=False), rec.client_fingerprint,
                    int(rec.degraded), rec.created_at,
                ),
            )
            self._conn.commit()

    def _rows_to_dicts(self, rows: list) -> list[dict[str, Any]]:
        cols = [d[0] for d in self._conn.execute("SELECT * FROM calls LIMIT 0").description]
        out = []
        for row in rows:
            d = dict(zip(cols, row))
            d["rejection_reasons"] = json.loads(d["rejection_reasons"] or "[]")
            out.append(d)
        return out

    def find_by_trace(self, trace_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM calls WHERE trace_id=? ORDER BY created_at", (trace_id,)
            ).fetchall()
        return self._rows_to_dicts(rows)

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        """最近的调用日志（网关日志页）：调用方/时间/模型/降级/延迟/成本/状态。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM calls ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return self._rows_to_dicts(rows)

    def summary_by_client(self) -> list[dict[str, Any]]:
        """按 x-api-key（调用方指纹）聚合用量。"""
        with self._lock:
            rows = self._conn.execute(
                """SELECT COALESCE(client_fingerprint,'anonymous') AS client,
                          COUNT(*) AS calls, COALESCE(SUM(cost),0) AS cost,
                          COALESCE(SUM(input_tokens+output_tokens+reasoning_tokens),0) AS tokens,
                          SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed
                   FROM calls GROUP BY client ORDER BY cost DESC"""
            ).fetchall()
        return [{"client": r[0], "calls": r[1], "cost": r[2], "tokens": r[3], "failed": r[4]} for r in rows]

    def summary_by_channel(self) -> list[dict[str, Any]]:
        """按上游渠道（provider + 实际模型）聚合用量。"""
        with self._lock:
            rows = self._conn.execute(
                """SELECT COALESCE(provider,'?') AS provider, COALESCE(resolved_model,'?') AS model,
                          COUNT(*) AS calls, COALESCE(SUM(cost),0) AS cost,
                          COALESCE(SUM(input_tokens+output_tokens+reasoning_tokens),0) AS tokens,
                          COALESCE(AVG(latency_ms),0) AS avg_latency_ms,
                          SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed
                   FROM calls GROUP BY provider, model ORDER BY cost DESC"""
            ).fetchall()
        return [{
            "provider": r[0], "model": r[1], "calls": r[2], "cost": r[3],
            "tokens": r[4], "avg_latency_ms": r[5], "failed": r[6],
        } for r in rows]

    def metrics_summary(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(cost),0), COALESCE(SUM(input_tokens+output_tokens+reasoning_tokens),0), "
                "COALESCE(AVG(latency_ms),0) FROM calls"
            ).fetchone()
            err = self._conn.execute("SELECT COUNT(*) FROM calls WHERE status='failed'").fetchone()[0]
        return {"calls": row[0], "total_cost": row[1], "total_tokens": row[2], "avg_latency_ms": row[3], "failed": err}

    # ---- 流式 checkpoint（1.3 断线续传的内容级恢复） ----

    def save_checkpoint(self, request_id: str, model: str, status: str, content: str) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO checkpoints (request_id, model, status, content, updated_at) VALUES (?,?,?,?,?)
                   ON CONFLICT(request_id) DO UPDATE SET
                     model=excluded.model, status=excluded.status, content=excluded.content,
                     updated_at=excluded.updated_at""",
                (request_id, model, status, content, datetime.now(timezone.utc).isoformat()),
            )
            self._conn.commit()

    def get_checkpoint(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT request_id, model, status, content, updated_at FROM checkpoints WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        cols = ["request_id", "model", "status", "content", "updated_at"]
        return dict(zip(cols, row))


class UsageService:
    def __init__(self, repo: UsageRepository | None = None):
        self.repo = repo or UsageRepository()

    def record(self, rec: CallRecord) -> None:
        self.repo.insert(rec)

    def query_trace(self, trace_id: str) -> list[dict[str, Any]]:
        return self.repo.find_by_trace(trace_id)

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.repo.recent(limit)

    def summary_by_client(self) -> list[dict[str, Any]]:
        return self.repo.summary_by_client()

    def summary_by_channel(self) -> list[dict[str, Any]]:
        return self.repo.summary_by_channel()

    def metrics(self) -> dict[str, Any]:
        return self.repo.metrics_summary()

    def save_checkpoint(self, request_id: str, model: str, status: str, content: str) -> None:
        self.repo.save_checkpoint(request_id, model, status, content)

    def get_checkpoint(self, request_id: str) -> dict[str, Any] | None:
        return self.repo.get_checkpoint(request_id)
