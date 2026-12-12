#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RAW_DIR="$ROOT/artifacts/raw"
RUN_DIR="$ROOT/artifacts/run"
FRONTEND_DATA="$ROOT/frontend/public/data/sample-trace.json"
RAW_FILE="$RAW_DIR/sample-session.jsonl"
SUMMARY_FILE="$RUN_DIR/summary.json"
CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  cat <<'EOF'
用法：
  ./scripts/pull_latest_session.sh [session.jsonl]

不传参数时，自动选择 $CODEX_HOME/sessions 下最近修改的会话。
也可以显式传入一个 Codex rollout JSONL。
EOF
  exit 0
fi

if [[ $# -gt 1 ]]; then
  echo "错误：最多只能传入一个 session.jsonl 路径。" >&2
  exit 2
fi

if [[ $# -eq 1 ]]; then
  SESSION_PATH="$1"
else
  SESSION_PATH="$(
    python3 - "$CODEX_HOME" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1]) / "sessions"
files = list(root.rglob("*.jsonl")) if root.exists() else []
if not files:
    raise SystemExit(f"错误：{root} 下没有可用的 Codex session JSONL")
print(max(files, key=lambda path: path.stat().st_mtime))
PY
  )"
fi

if [[ ! -f "$SESSION_PATH" ]]; then
  echo "错误：session 文件不存在：$SESSION_PATH" >&2
  exit 1
fi

mkdir -p "$RAW_DIR" "$RUN_DIR" "$(dirname "$FRONTEND_DATA")"

PYTHONPATH="$ROOT/src" python3 - "$SESSION_PATH" "$RAW_FILE" "$HOME" <<'PY'
from __future__ import annotations

import json
import sys
from pathlib import Path

from codex_trace.redaction import redact_text

source = Path(sys.argv[1])
destination = Path(sys.argv[2])
home = sys.argv[3]
allowed_items = {
    "UserMessage",
    "Reasoning",
    "AgentMessage",
    "CommandExecution",
    "FileChange",
    "McpToolCall",
    "CollabAgentToolCall",
    "Plan",
}
safe_session_keys = {
    "id",
    "session_id",
    "timestamp",
    "cwd",
    "runtime_workspace_roots",
    "originator",
    "cli_version",
    "source",
    "thread_source",
    "model_provider",
    "model",
}


def safe_payload(record: dict) -> dict | None:
    record_type = record.get("type")
    payload = record.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}

    if record_type == "session_meta":
        keep = {
            key: payload[key]
            for key in safe_session_keys
            if key in payload
        }
        provenance = (
            (payload.get("base_instructions") or {}).get("provenance") or {}
        )
        if provenance.get("model"):
            keep["model"] = provenance["model"]
        return keep

    if record_type != "event_msg":
        return None

    event_type = payload.get("type")
    if event_type == "item_completed":
        item = payload.get("item") or {}
        if not isinstance(item, dict) or item.get("type") not in allowed_items:
            return None
        return payload
    if event_type == "thread_settings_applied":
        settings = payload.get("thread_settings") or {}
        return {
            "type": event_type,
            "thread_settings": {
                key: settings[key]
                for key in ("model", "model_provider_id", "reasoning_effort")
                if key in settings
            },
        }
    if event_type in {"task_started", "task_complete"}:
        return payload
    return None


records: list[str] = []
for line_number, line in enumerate(
    source.read_text(encoding="utf-8").splitlines(),
    start=1,
):
    if not line.strip():
        continue
    try:
        record = json.loads(line)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"session 第 {line_number} 行不是合法 JSON：{exc}")
    payload = safe_payload(record)
    if payload is None:
        continue
    sanitized = {
        key: record[key]
        for key in ("timestamp", "ordinal", "type")
        if key in record
    }
    sanitized["payload"] = payload
    records.append(
        redact_text(
            json.dumps(sanitized, ensure_ascii=False),
            home_path=home,
        )
    )

if not records:
    raise SystemExit("错误：没有找到可展示的 Codex 轨迹事件")
destination.write_text("\n".join(records) + "\n", encoding="utf-8")
PY

export UV_CACHE_DIR="${UV_CACHE_DIR:-$ROOT/.uv-cache}"
uv run --project "$ROOT" codex-trace parse \
  "$RAW_FILE" \
  --out "$FRONTEND_DATA" \
  --home "$HOME" \
  --max-detail-chars 8000
uv run --project "$ROOT" codex-trace validate "$FRONTEND_DATA"

python3 - "$SUMMARY_FILE" "$RAW_FILE" "$FRONTEND_DATA" "$SESSION_PATH" <<'PY'
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

summary_path = Path(sys.argv[1])
raw_path = Path(sys.argv[2])
trace_path = Path(sys.argv[3])
source_path = Path(sys.argv[4])
trace = json.loads(trace_path.read_text(encoding="utf-8"))
root = summary_path.parent.parent.parent
summary = {
    "runner": "Codex session snapshot",
    "sourceSession": source_path.name,
    "sessionId": trace["session"]["id"],
    "model": trace["session"]["model"],
    "provider": trace["session"]["provider"],
    "turnCount": trace["summary"]["turnCount"],
    "callCount": trace["summary"]["callCount"],
    "modelCallCount": trace["summary"]["modelCallCount"],
    "toolCallCount": trace["summary"]["toolCallCount"],
    "errorCount": trace["summary"]["errorCount"],
    "startedAt": trace["session"]["startedAt"],
    "endedAt": trace["session"]["endedAt"],
    "durationMs": trace["session"]["durationMs"],
    "capturedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    "rawJsonl": str(raw_path.relative_to(root)),
    "traceJson": str(trace_path.relative_to(root)),
    "rawTransform": "仅保留轨迹所需事件，脱敏家目录、临时路径和常见密钥",
    "rawSha256": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
    "rawBytes": raw_path.stat().st_size,
}
summary_path.write_text(
    json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print(
    "已生成最新轨迹："
    f"{summary['sessionId']} | "
    f"{summary['turnCount']} Turn | "
    f"{summary['callCount']} 次调用 | "
    f"{summary['durationMs'] / 1000:.1f} 秒"
)
print(f"Viewer 数据：{trace_path}")
PY

echo "刷新前端页面即可查看本次 Codex 对话。"
