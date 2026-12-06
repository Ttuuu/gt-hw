from __future__ import annotations

import json
from pathlib import Path

from guarded_harness.audit import AuditLog


def test_audit_is_append_only_and_traceable_by_run_and_tool_call(tmp_path: Path):
    path = tmp_path / "audit.jsonl"
    audit = AuditLog(path)

    audit.append(
        "gate",
        run_id="run-1",
        step=1,
        tool_call_id="call-1",
        tool="write_file",
        decision="deny",
        rule="path_boundary",
        actor="policy",
    )
    audit.append(
        "approval",
        run_id="run-1",
        step=1,
        tool_call_id="call-1",
        decision="approve",
        actor="alice",
    )
    audit.append(
        "execution",
        run_id="run-1",
        step=1,
        tool_call_id="call-1",
        result_code="ok",
        duration_ms=3,
    )

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert [json.loads(line)["sequence"] for line in lines] == [1, 2, 3]
    trace = audit.trace("run-1", "call-1")
    assert [e["event_type"] for e in trace] == ["gate", "approval", "execution"]
    assert trace[0]["rule"] == "path_boundary"
