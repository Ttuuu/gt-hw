#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RAW_DIR="$ROOT/artifacts/raw"
RUN_DIR="$ROOT/artifacts/run"
FRONTEND_DATA="$ROOT/frontend/public/data/sample-trace.json"
RAW_FILE="$RAW_DIR/sample-session.jsonl"
EXEC_STREAM_FILE="$RAW_DIR/sample-exec-stream.jsonl"
STDERR_FILE="$RAW_DIR/sample-session.stderr.log"
EXEC_STREAM_RAW="$RUN_DIR/sample-exec-stream.raw.jsonl"
STDERR_RAW="$RUN_DIR/sample-session.raw.stderr.log"
SUMMARY_FILE="$RUN_DIR/summary.json"

if ! command -v codex >/dev/null 2>&1; then
  echo "错误：未找到 codex CLI。请先安装并完成登录。" >&2
  exit 1
fi

mkdir -p "$RAW_DIR" "$RUN_DIR" "$(dirname "$FRONTEND_DATA")"
WORKSPACE="$(mktemp -d "${TMPDIR:-/tmp}/codex-trace-sample.XXXXXX")"
trap 'rm -rf "$WORKSPACE"' EXIT
cp -R "$ROOT/samples/demo-app/." "$WORKSPACE/"

PROMPT="$(cat <<'EOF'
你在一个临时 Python 示例项目中工作。请先阅读 README.md、src/greeting.py 和 tests/test_greeting.py，
运行 python3 -m unittest discover -s tests -v 复现失败；然后只修改 src/greeting.py 修复边界缺陷，
再次运行同一测试命令。最后用中文简要说明根因、修改和测试结果，不要修改 tests/。
EOF
)"

STARTED_AT="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
STARTED_EPOCH_MS="$(python3 -c 'import time; print(int(time.time() * 1000))')"

set +e
codex exec \
  --json \
  --sandbox workspace-write \
  --skip-git-repo-check \
  -C "$WORKSPACE" \
  "$PROMPT" \
  >"$EXEC_STREAM_RAW" \
  2>"$STDERR_RAW"
EXIT_CODE=$?
set -e

ENDED_AT="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
ENDED_EPOCH_MS="$(python3 -c 'import time; print(int(time.time() * 1000))')"

if [[ ! -s "$EXEC_STREAM_RAW" ]]; then
  echo "错误：codex exec 没有产生 JSONL。请检查 $STDERR_RAW。" >&2
  exit "$EXIT_CODE"
fi

THREAD_ID="$(python3 - "$EXEC_STREAM_RAW" <<'PY'
import json
import sys
from pathlib import Path

for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    record = json.loads(line)
    if record.get("type") == "thread.started" and record.get("thread_id"):
        print(record["thread_id"])
        break
PY
)"

if [[ -z "$THREAD_ID" ]]; then
  echo "错误：无法从 codex exec 输出中取得 thread_id。" >&2
  exit 1
fi

CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
PERSISTED_SOURCE="$(find "$CODEX_HOME/sessions" -type f -name "*${THREAD_ID}.jsonl" -print -quit)"
if [[ -z "$PERSISTED_SOURCE" ]]; then
  echo "错误：找不到 thread $THREAD_ID 对应的 Codex 持久化 session。" >&2
  exit 1
fi

python3 - "$PERSISTED_SOURCE" "$EXEC_STREAM_RAW" "$STDERR_RAW" \
  "$RAW_FILE" "$EXEC_STREAM_FILE" "$STDERR_FILE" <<'PY'
import json
import os
import re
import sys
from pathlib import Path

home = str(Path.home())
temp_pattern = re.compile(
    r"(?:/private)?/var/folders/[^/\s]+/[^/\s]+/T/(codex-trace-sample\.[A-Za-z0-9]+)"
)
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


def sanitize_text(text: str) -> str:
    text = text.replace(home, "~")
    return temp_pattern.sub(r"$TMPDIR/\1", text)


def sanitize_stream(source: Path, destination: Path) -> None:
    text = source.read_text(encoding="utf-8")
    destination.write_text(sanitize_text(text), encoding="utf-8")


def sanitize_persisted(source: Path, destination: Path) -> None:
    output: list[str] = []
    for line in source.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        record_type = record.get("type")
        payload = record.get("payload") or {}
        if record_type == "session_meta":
            keep = {
                key: payload.get(key)
                for key in (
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
                )
                if key in payload
            }
            provenance = (
                (payload.get("base_instructions") or {}).get("provenance") or {}
            )
            if provenance.get("model"):
                keep["model"] = provenance["model"]
            record = {**record, "payload": keep}
        elif record_type == "event_msg":
            event_type = payload.get("type")
            if event_type == "item_completed":
                item = payload.get("item") or {}
                if item.get("type") not in allowed_items:
                    continue
            elif event_type == "thread_settings_applied":
                settings = payload.get("thread_settings") or {}
                payload = {
                    "type": event_type,
                    "thread_settings": {
                        key: settings.get(key)
                        for key in ("model", "model_provider_id", "reasoning_effort")
                        if key in settings
                    },
                }
                record = {**record, "payload": payload}
            elif event_type not in {"task_started", "task_complete"}:
                continue
        else:
            continue
        output.append(json.dumps(record, ensure_ascii=False))
    destination.write_text(sanitize_text("\n".join(output) + "\n"), encoding="utf-8")


sanitize_persisted(Path(sys.argv[1]), Path(sys.argv[4]))
sanitize_stream(Path(sys.argv[2]), Path(sys.argv[5]))
sanitize_stream(Path(sys.argv[3]), Path(sys.argv[6]))
PY

export UV_CACHE_DIR="${UV_CACHE_DIR:-$ROOT/.uv-cache}"
uv run --project "$ROOT" codex-trace parse \
  "$RAW_FILE" \
  --out "$FRONTEND_DATA" \
  --home "${HOME}" \
  --max-detail-chars 8000
uv run --project "$ROOT" codex-trace validate "$FRONTEND_DATA"

python3 - "$SUMMARY_FILE" "$RAW_FILE" "$EXEC_STREAM_FILE" "$STDERR_FILE" "$EXIT_CODE" \
  "$STARTED_AT" "$ENDED_AT" "$STARTED_EPOCH_MS" "$ENDED_EPOCH_MS" "$THREAD_ID" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

summary_path = Path(sys.argv[1])
raw_path = Path(sys.argv[2])
exec_stream_path = Path(sys.argv[3])
stderr_path = Path(sys.argv[4])
root = summary_path.parent.parent
summary = {
    "runner": "codex exec --json",
    "threadId": sys.argv[10],
    "exitCode": int(sys.argv[5]),
    "startedAt": sys.argv[6],
    "endedAt": sys.argv[7],
    "wallClockDurationMs": int(sys.argv[9]) - int(sys.argv[8]),
    "rawJsonl": str(raw_path.relative_to(root)),
    "execStreamJsonl": str(exec_stream_path.relative_to(root)),
    "stderr": str(stderr_path.relative_to(root)),
    "rawTransform": "仅保留 session_meta 基础字段及 task/item 事件，已脱敏家目录和临时路径",
    "rawSha256": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
    "rawBytes": raw_path.stat().st_size,
    "stderrBytes": stderr_path.stat().st_size,
}
summary_path.write_text(
    json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print(f"已记录运行摘要：{summary_path}")
PY

if [[ "$EXIT_CODE" -ne 0 ]]; then
  echo "错误：Codex 运行失败，退出码 $EXIT_CODE。原始日志已保留。" >&2
  exit "$EXIT_CODE"
fi

echo "真实轨迹已生成：$FRONTEND_DATA"
