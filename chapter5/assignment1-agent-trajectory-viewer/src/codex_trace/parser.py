from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .redaction import redact_text


SCHEMA_VERSION = "1.0"


class TraceParseError(ValueError):
    """Raised when a Codex session cannot be interpreted."""


def _iso_from_ms(value: int) -> str:
    return (
        datetime.fromtimestamp(value / 1000, tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content") or item.get("thinking")
                if text:
                    parts.append(str(text))
        return "\n".join(parts)
    return "" if content is None else str(content)


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    if limit <= 0 or len(text) <= limit:
        return text, False
    removed = len(text) - max(limit - 24, 0)
    return f"{text[: max(limit - 24, 0)]}\n[truncated {removed} chars]", True


def _command_text(item: dict[str, Any]) -> str:
    command = item.get("command")
    if isinstance(command, list):
        return " ".join(str(part) for part in command)
    if command:
        return str(command)
    parsed = item.get("parsed_cmd")
    if isinstance(parsed, list):
        return " ; ".join(str(entry.get("cmd", "")) for entry in parsed if isinstance(entry, dict))
    return ""


def _item_type_and_kind(item_type: str) -> tuple[str, str] | None:
    return {
        "UserMessage": ("message.user", "message"),
        "Reasoning": ("model.reasoning", "model"),
        "AgentMessage": ("model.response", "model"),
        "CommandExecution": ("tool.command", "tool"),
        "FileChange": ("tool.file_change", "tool"),
        "McpToolCall": ("tool.mcp", "tool"),
        "CollabAgentToolCall": ("agent.collab", "agent"),
        "Plan": ("plan", "plan"),
    }.get(item_type)


def _call_summary_and_detail(
    item_type: str,
    item: dict[str, Any],
    kind: str,
) -> tuple[str, str, str | None, str | None]:
    status = str(item.get("status") or "completed")
    error: str | None = None
    tool_name: str | None = None

    if item_type == "UserMessage":
        detail = _text_from_content(item.get("content"))
        return detail or "用户输入", detail, None, None
    if item_type == "Reasoning":
        detail = _text_from_content(item.get("summary_text") or item.get("raw_content"))
        return detail or "模型推理", detail, None, None
    if item_type == "AgentMessage":
        detail = _text_from_content(item.get("content"))
        return detail or "模型回答", detail, None, None
    if item_type == "CommandExecution":
        tool_name = "command"
        command = _command_text(item)
        output = str(item.get("aggregated_output") or item.get("output") or "")
        exit_code = item.get("exit_code")
        if exit_code not in (None, 0):
            status = "error"
            error = f"命令退出码 {exit_code}"
        detail = f"$ {command}\n\n{output}".strip()
        return command or "Shell 调用", detail, tool_name, error
    if item_type == "FileChange":
        tool_name = "file_change"
        changes = item.get("changes") or []
        if isinstance(changes, dict):
            changes = [
                {"path": path, **(value if isinstance(value, dict) else {})}
                for path, value in changes.items()
            ]
        paths = [
            str(change.get("path") or change.get("file") or "")
            for change in changes
            if isinstance(change, dict)
        ]
        paths = [path for path in paths if path]
        summary = "修改文件：" + (", ".join(paths) if paths else "未知路径")
        return summary, json.dumps(item, ensure_ascii=False, indent=2), tool_name, None
    if item_type == "McpToolCall":
        tool_name = str(item.get("tool_name") or item.get("name") or "mcp")
        summary = f"MCP 工具调用：{tool_name}"
        return summary, json.dumps(item, ensure_ascii=False, indent=2), tool_name, None
    if item_type == "CollabAgentToolCall":
        tool_name = str(item.get("tool_name") or item.get("tool") or "collab")
        summary = f"子 Agent 调用：{tool_name}"
        return summary, json.dumps(item, ensure_ascii=False, indent=2), tool_name, None
    if item_type == "Plan":
        detail = _text_from_content(item.get("plan") or item.get("content") or item.get("summary"))
        return "计划更新", detail, None, None

    detail = json.dumps(item, ensure_ascii=False, indent=2)
    return f"{kind} 调用", detail, tool_name, error


def parse_session_lines(
    lines: Iterable[str],
    *,
    source_name: str = "session.jsonl",
    home_path: str | Path | None = None,
    max_detail_chars: int = 8_000,
) -> dict[str, Any]:
    parsed_records: list[dict[str, Any]] = []
    malformed_lines: list[int] = []
    event_type_counts: Counter[str] = Counter()

    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            malformed_lines.append(line_number)
            continue
        if not isinstance(record, dict):
            malformed_lines.append(line_number)
            continue
        parsed_records.append(record)
        event_type_counts[str(record.get("type") or "unknown")] += 1

    if not parsed_records:
        raise TraceParseError(f"{source_name} 没有可解析的 JSONL 记录")

    session_meta: dict[str, Any] = {}
    model_name: str | None = None
    task_started: dict[str, dict[str, Any]] = {}
    task_completed: dict[str, dict[str, Any]] = {}
    items_by_turn: dict[str, list[dict[str, Any]]] = {}
    item_order = 0
    unknown_item_types: Counter[str] = Counter()
    truncated_detail_count = 0

    for record in parsed_records:
        record_type = record.get("type")
        payload = record.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        if record_type == "session_meta":
            session_meta = payload
        elif record_type == "event_msg":
            event_type = payload.get("type")
            if event_type == "thread_settings_applied":
                settings = payload.get("thread_settings") or {}
                model_name = settings.get("model") or model_name
            elif event_type == "task_started":
                turn_id = str(payload.get("turn_id") or f"turn-{len(task_started) + 1}")
                task_started[turn_id] = payload
            elif event_type == "task_complete":
                turn_id = str(payload.get("turn_id") or f"turn-{len(task_completed) + 1}")
                task_completed[turn_id] = payload
            elif event_type == "item_completed":
                item_order += 1
                item = payload.get("item")
                if not isinstance(item, dict):
                    continue
                item_type = str(item.get("type") or "")
                mapping = _item_type_and_kind(item_type)
                if mapping is None:
                    unknown_item_types[item_type or "unknown"] += 1
                    continue
                turn_id = str(payload.get("turn_id") or "turn-unscoped")
                items_by_turn.setdefault(turn_id, []).append(
                    {
                        "turnId": turn_id,
                        "payload": payload,
                        "item": item,
                        "itemOrder": item_order,
                        "mapping": mapping,
                    }
                )

    base_instructions = session_meta.get("base_instructions") or {}
    provenance = base_instructions.get("provenance") or {}
    model_name = (
        model_name
        or session_meta.get("model")
        or provenance.get("model")
        or session_meta.get("model_provider")
    )

    all_turn_ids = list(task_started)
    for turn_id in task_completed:
        if turn_id not in all_turn_ids:
            all_turn_ids.append(turn_id)
    for turn_id in items_by_turn:
        if turn_id not in all_turn_ids:
            all_turn_ids.append(turn_id)

    turns: list[dict[str, Any]] = []
    all_calls: list[dict[str, Any]] = []
    global_start_ms: int | None = None
    global_end_ms: int | None = None

    for ordinal, turn_id in enumerate(all_turn_ids, start=1):
        started_payload = task_started.get(turn_id, {})
        complete_payload = task_completed.get(turn_id, {})
        turn_start_ms = (
            int(started_payload["started_at"]) * 1000
            if started_payload.get("started_at") is not None
            else None
        )
        turn_end_ms = (
            int(complete_payload["completed_at"]) * 1000
            if complete_payload.get("completed_at") is not None
            else None
        )
        if turn_end_ms is None and complete_payload.get("duration_ms") is not None and turn_start_ms:
            turn_end_ms = turn_start_ms + int(complete_payload["duration_ms"])

        calls: list[dict[str, Any]] = []
        last_model_call_id: str | None = None
        for entry in items_by_turn.get(turn_id, []):
            payload = entry["payload"]
            item = entry["item"]
            call_type, kind = entry["mapping"]
            item_type = str(item.get("type") or "")
            fallback_ms = int(
                datetime.fromisoformat(
                    str(entry["payload"].get("timestamp") or "1970-01-01T00:00:00+00:00").replace("Z", "+00:00")
                ).timestamp()
                * 1000
            )
            start_ms = int(payload.get("started_at_ms") or turn_start_ms or fallback_ms)
            end_ms = int(payload.get("completed_at_ms") or start_ms)
            item_duration = item.get("duration")
            if isinstance(item_duration, dict):
                measured_ms = int(item_duration.get("secs") or 0) * 1000 + int(
                    item_duration.get("nanos") or 0
                ) // 1_000_000
                if measured_ms > max(0, end_ms - start_ms):
                    end_ms = start_ms + measured_ms
            if turn_start_ms is None:
                turn_start_ms = start_ms
            if turn_end_ms is None:
                turn_end_ms = end_ms

            call_id = str(item.get("id") or f"{turn_id}-call-{entry['itemOrder']}")
            summary, detail, tool_name, error = _call_summary_and_detail(item_type, item, kind)
            summary = redact_text(summary, home_path)
            detail = redact_text(detail, home_path)
            detail, truncated = _truncate(detail, max_detail_chars)
            if truncated:
                truncated_detail_count += 1

            parent_id: str | None = None
            if call_type.startswith("tool.") or call_type.startswith("agent."):
                parent_id = last_model_call_id

            call_status = "error" if error else str(item.get("status") or "completed")
            call = {
                "id": call_id,
                "turnId": turn_id,
                "parentId": parent_id,
                "type": call_type,
                "kind": kind,
                "name": tool_name or item_type,
                "toolName": tool_name,
                "model": model_name if kind == "model" else None,
                "status": call_status,
                "startedAt": _iso_from_ms(start_ms),
                "endedAt": _iso_from_ms(end_ms),
                "startedAtMs": start_ms,
                "endedAtMs": end_ms,
                "durationMs": max(0, end_ms - start_ms),
                "summary": summary,
                "detail": detail,
                "error": error,
            }
            calls.append(call)
            all_calls.append(call)
            if kind == "model":
                last_model_call_id = call_id

        turn_end_ms = turn_end_ms or turn_start_ms or 0
        turn_start_ms = turn_start_ms or turn_end_ms
        turn = {
            "id": turn_id,
            "ordinal": ordinal,
            "status": "completed" if turn_id in task_completed else "running",
            "startedAt": _iso_from_ms(turn_start_ms),
            "endedAt": _iso_from_ms(turn_end_ms),
            "startedAtMs": turn_start_ms,
            "endedAtMs": turn_end_ms,
            "durationMs": max(0, turn_end_ms - turn_start_ms),
            "userMessage": next(
                (call["detail"] for call in calls if call["type"] == "message.user"),
                "",
            ),
            "calls": calls,
        }
        turns.append(turn)
        global_start_ms = turn_start_ms if global_start_ms is None else min(global_start_ms, turn_start_ms)
        global_end_ms = turn_end_ms if global_end_ms is None else max(global_end_ms, turn_end_ms)

    global_start_ms = global_start_ms or 0
    global_end_ms = global_end_ms or global_start_ms
    summary = {
        "turnCount": len(turns),
        "callCount": len(all_calls),
        "modelCallCount": sum(call["kind"] == "model" for call in all_calls),
        "toolCallCount": sum(call["kind"] in {"tool", "agent"} for call in all_calls),
        "errorCount": sum(call["status"] == "error" or call["error"] is not None for call in all_calls),
        "eventCount": len(all_calls),
    }
    diagnostics = {
        "sourceName": source_name,
        "malformedLineCount": len(malformed_lines),
        "malformedLines": malformed_lines,
        "unknownItemCount": sum(unknown_item_types.values()),
        "unknownItemTypes": dict(sorted(unknown_item_types.items())),
        "truncatedDetailCount": truncated_detail_count,
        "eventTypeCounts": dict(sorted(event_type_counts.items())),
    }
    return {
        "schemaVersion": SCHEMA_VERSION,
        "session": {
            "id": session_meta.get("id") or session_meta.get("session_id") or source_name,
            "source": "codex",
            "sourceName": source_name,
            "model": model_name,
            "provider": session_meta.get("model_provider"),
            "cwd": redact_text(str(session_meta.get("cwd") or ""), home_path),
            "startedAt": _iso_from_ms(global_start_ms),
            "endedAt": _iso_from_ms(global_end_ms),
            "startedAtMs": global_start_ms,
            "endedAtMs": global_end_ms,
            "durationMs": max(0, global_end_ms - global_start_ms),
        },
        "summary": summary,
        "turns": turns,
        "calls": all_calls,
        "diagnostics": diagnostics,
    }


def parse_session_file(
    path: str | Path,
    *,
    home_path: str | Path | None = None,
    max_detail_chars: int = 8_000,
) -> dict[str, Any]:
    session_path = Path(path)
    try:
        lines = session_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise TraceParseError(f"无法读取 {session_path}: {exc}") from exc
    return parse_session_lines(
        lines,
        source_name=session_path.name,
        home_path=home_path,
        max_detail_chars=max_detail_chars,
    )


def validate_trace(trace: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if trace.get("schemaVersion") != SCHEMA_VERSION:
        errors.append(f"schemaVersion 必须为 {SCHEMA_VERSION}")
    turns = trace.get("turns")
    calls = trace.get("calls")
    summary = trace.get("summary")
    session = trace.get("session")
    if not isinstance(turns, list):
        return errors + ["turns 必须是数组"]
    if not isinstance(calls, list):
        errors.append("calls 必须是数组")
        calls = []
    if not isinstance(summary, dict):
        errors.append("summary 必须是对象")
    if not isinstance(session, dict):
        errors.append("session 必须是对象")

    for field in ("turnCount", "callCount", "modelCallCount", "toolCallCount", "errorCount", "eventCount"):
        value = summary.get(field) if isinstance(summary, dict) else None
        if not isinstance(value, int) or value < 0:
            errors.append(f"summary.{field} 必须是非负整数")
    if isinstance(summary, dict):
        if summary.get("turnCount") != len(turns):
            errors.append("summary.turnCount 与 turns 数量不一致")
        if summary.get("callCount") != len(calls):
            errors.append("summary.callCount 与 calls 数量不一致")

    for turn in turns:
        if not isinstance(turn, dict):
            errors.append("turn 必须是对象")
            continue
        if not isinstance(turn.get("durationMs"), int) or turn["durationMs"] < 0:
            errors.append(f"turn {turn.get('id')} durationMs 必须是非负整数")
        if not isinstance(turn.get("calls"), list):
            errors.append(f"turn {turn.get('id')} calls 必须是数组")
    for call in calls:
        if not isinstance(call, dict):
            errors.append("call 必须是对象")
            continue
        if not isinstance(call.get("durationMs"), int) or call["durationMs"] < 0:
            errors.append(f"call {call.get('id')} durationMs 必须是非负整数")
        for field in ("startedAt", "endedAt", "summary"):
            if not call.get(field):
                errors.append(f"call {call.get('id')} 缺少 {field}")
    return errors
