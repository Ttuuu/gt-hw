from __future__ import annotations

import json
from pathlib import Path

import pytest

from codex_trace.parser import TraceParseError, parse_session_file, parse_session_lines, validate_trace
from codex_trace.redaction import redact_text


BASE_MS = 1_800_000_000_000


def event(event_type: str, payload: dict, timestamp: str = "2027-01-15T08:00:00.000Z") -> dict:
    return {
        "timestamp": timestamp,
        "type": event_type,
        "payload": payload,
    }


def make_session_lines() -> list[str]:
    records = [
        event(
            "session_meta",
            {
                "id": "session-1",
                "timestamp": "2027-01-15T08:00:00.000Z",
                "cwd": "/Users/alice/project",
                "model_provider": "test-provider",
                "base_instructions": {"provenance": {"model": "test-model"}},
            },
        ),
        event(
            "event_msg",
            {
                "type": "task_started",
                "turn_id": "turn-1",
                "root_turn_id": "turn-1",
                "started_at": BASE_MS // 1000,
            },
        ),
        event(
            "event_msg",
            {
                "type": "item_completed",
                "turn_id": "turn-1",
                "item": {
                    "type": "UserMessage",
                    "id": "user-1",
                    "content": [{"type": "text", "text": "修复计算器并运行测试"}],
                },
                "started_at_ms": BASE_MS,
                "completed_at_ms": BASE_MS,
            },
        ),
        event(
            "event_msg",
            {
                "type": "item_completed",
                "turn_id": "turn-1",
                "item": {
                    "type": "Reasoning",
                    "id": "reason-1",
                    "summary_text": ["先读取代码并运行测试。"],
                },
                "started_at_ms": BASE_MS + 100,
                "completed_at_ms": BASE_MS + 900,
            },
        ),
        event(
            "event_msg",
            {
                "type": "item_completed",
                "turn_id": "turn-1",
                "item": {
                    "type": "CommandExecution",
                    "id": "cmd-1",
                    "command": ["python3", "-m", "pytest"],
                    "cwd": "/Users/alice/project",
                    "status": "completed",
                    "aggregated_output": "1 failed\n",
                    "exit_code": 1,
                    "duration": {"secs": 0, "nanos": 600_000_000},
                },
                "started_at_ms": BASE_MS + 1_000,
                "completed_at_ms": BASE_MS + 1_600,
            },
        ),
        event(
            "event_msg",
            {
                "type": "item_completed",
                "turn_id": "turn-1",
                "item": {
                    "type": "FileChange",
                    "id": "patch-1",
                    "status": "completed",
                    "changes": [{"path": "/Users/alice/project/src/calculator.py"}],
                },
                "started_at_ms": BASE_MS + 1_700,
                "completed_at_ms": BASE_MS + 1_800,
            },
        ),
        event(
            "event_msg",
            {
                "type": "item_completed",
                "turn_id": "turn-1",
                "item": {
                    "type": "AgentMessage",
                    "id": "answer-1",
                    "content": [{"type": "Text", "text": "已修复并验证。"}],
                    "phase": "final_answer",
                },
                "started_at_ms": BASE_MS + 1_900,
                "completed_at_ms": BASE_MS + 2_200,
            },
        ),
        event(
            "event_msg",
            {
                "type": "task_complete",
                "turn_id": "turn-1",
                "root_turn_id": "turn-1",
                "started_at": BASE_MS // 1000,
                "completed_at": BASE_MS // 1000 + 3,
                "duration_ms": 3_000,
                "last_agent_message": "已修复并验证。",
            },
        ),
    ]
    return [json.dumps(record, ensure_ascii=False) for record in records]


def test_parse_builds_turns_calls_summary_and_parent_links() -> None:
    trace = parse_session_lines(make_session_lines(), source_name="fixture.jsonl")

    assert trace["schemaVersion"] == "1.0"
    assert trace["session"]["id"] == "session-1"
    assert trace["session"]["model"] == "test-model"
    assert trace["session"]["startedAt"] == "2027-01-15T08:00:00.000Z"
    assert trace["session"]["durationMs"] == 3_000
    assert trace["summary"] == {
        "turnCount": 1,
        "callCount": 5,
        "modelCallCount": 2,
        "toolCallCount": 2,
        "errorCount": 1,
        "eventCount": 5,
    }

    assert len(trace["turns"]) == 1
    turn = trace["turns"][0]
    assert turn["id"] == "turn-1"
    assert turn["ordinal"] == 1
    assert turn["durationMs"] == 3_000
    assert turn["status"] == "completed"
    assert [call["type"] for call in turn["calls"]] == [
        "message.user",
        "model.reasoning",
        "tool.command",
        "tool.file_change",
        "model.response",
    ]

    command = turn["calls"][2]
    assert command["parentId"] == "reason-1"
    assert command["status"] == "error"
    assert command["durationMs"] == 600
    assert command["toolName"] == "command"
    assert command["error"] == "命令退出码 1"
    assert "python3 -m pytest" in command["summary"]


def test_missing_and_malformed_events_produce_diagnostics_without_dropping_valid_data() -> None:
    lines = make_session_lines()
    lines.insert(2, "{not-json")
    lines.insert(
        3,
        json.dumps(
            event(
                "event_msg",
                {
                    "type": "item_completed",
                    "turn_id": "turn-missing-time",
                    "item": {"type": "UnknownItem", "id": "unknown-1"},
                },
            )
        ),
    )

    trace = parse_session_lines(lines, source_name="fixture.jsonl")

    assert trace["summary"]["turnCount"] == 1
    assert trace["diagnostics"]["malformedLineCount"] == 1
    assert trace["diagnostics"]["malformedLines"] == [3]
    assert trace["diagnostics"]["unknownItemCount"] == 1
    assert trace["diagnostics"]["unknownItemTypes"] == {"UnknownItem": 1}


def test_parse_file_rejects_empty_session(tmp_path: Path) -> None:
    path = tmp_path / "empty.jsonl"
    path.write_text("", encoding="utf-8")

    with pytest.raises(TraceParseError, match="没有可解析"):
        parse_session_file(path)


def test_output_is_truncated_and_secrets_and_home_paths_are_redacted() -> None:
    lines = make_session_lines()
    command_index = next(
        index
        for index, line in enumerate(lines)
        if '"CommandExecution"' in line
    )
    record = json.loads(lines[command_index])
    record["payload"]["item"]["aggregated_output"] = (
        "token=sk-secret-value api_key=abc123 /Users/alice/project " + "x" * 200
    )
    lines[command_index] = json.dumps(record)

    trace = parse_session_lines(
        lines,
        source_name="fixture.jsonl",
        home_path="/Users/alice",
        max_detail_chars=80,
    )

    command = trace["turns"][0]["calls"][2]
    assert "/Users/alice" not in json.dumps(trace)
    assert "sk-secret-value" not in json.dumps(trace)
    assert "abc123" not in json.dumps(trace)
    assert "[truncated" in command["detail"]
    assert trace["diagnostics"]["truncatedDetailCount"] == 2


def test_redact_text_handles_common_bearer_and_environment_secret_forms() -> None:
    text = (
        "Authorization: Bearer secret-token\n"
        "DEEPSEEK_API_KEY=super-secret\n"
        "password='hello'\n"
        "/Users/alice/project/file.py"
    )

    result = redact_text(text, home_path="/Users/alice")

    assert "secret-token" not in result
    assert "super-secret" not in result
    assert "hello" not in result
    assert "/Users/alice" not in result
    assert "~/project/file.py" in result


def test_file_change_dict_and_item_duration_are_supported() -> None:
    lines = make_session_lines()
    file_change_index = next(
        index
        for index, line in enumerate(lines)
        if '"FileChange"' in line
    )
    record = json.loads(lines[file_change_index])
    record["payload"]["item"]["changes"] = {
        "/var/folders/02/demo/T/codex-trace-sample.123/src/greeting.py": {
            "type": "update",
            "unified_diff": "@@ -1 +1 @@\n-old\n+new\n",
        }
    }
    record["payload"]["item"]["duration"] = {"secs": 0, "nanos": 37_000_000}
    record["payload"]["completed_at_ms"] = record["payload"]["started_at_ms"]
    lines[file_change_index] = json.dumps(record)

    trace = parse_session_lines(lines, source_name="fixture.jsonl", home_path="/Users/alice")
    patch = trace["turns"][0]["calls"][3]

    assert patch["durationMs"] == 37
    assert "$TMPDIR/codex-trace-sample.123/src/greeting.py" in patch["summary"]


def test_compact_session_meta_model_is_supported() -> None:
    lines = make_session_lines()
    record = json.loads(lines[0])
    record["payload"].pop("base_instructions")
    record["payload"]["model"] = "compact-model"
    lines[0] = json.dumps(record)

    trace = parse_session_lines(lines, source_name="fixture.jsonl")

    assert trace["session"]["model"] == "compact-model"


def test_validate_trace_reports_schema_errors() -> None:
    trace = parse_session_lines(make_session_lines(), source_name="fixture.jsonl")
    assert validate_trace(trace) == []

    trace["summary"]["turnCount"] = -1
    trace["turns"][0]["calls"][0]["durationMs"] = -5
    errors = validate_trace(trace)

    assert any("turnCount" in error for error in errors)
    assert any("durationMs" in error for error in errors)
