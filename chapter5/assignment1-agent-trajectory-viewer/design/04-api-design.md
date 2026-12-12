# 数据接口设计

## CLI

### parse

```text
codex-trace parse <session.jsonl> --out <trace.json> [--home <path>] [--max-detail-chars <n>]
```

读取 Codex session JSONL，输出统一轨迹文档。

### validate

```text
codex-trace validate <trace.json>
```

校验 schemaVersion、汇总计数、Turn、Call 和非负时长。

## 统一轨迹文档

```json
{
  "schemaVersion": "1.0",
  "session": {
    "id": "thread-id",
    "model": "model-name",
    "startedAt": "UTC ISO-8601",
    "endedAt": "UTC ISO-8601",
    "durationMs": 165000
  },
  "summary": {
    "turnCount": 2,
    "callCount": 28,
    "modelCallCount": 11,
    "toolCallCount": 15,
    "errorCount": 0
  },
  "turns": [
    {
      "id": "turn-id",
      "ordinal": 1,
      "startedAt": "UTC ISO-8601",
      "durationMs": 34000,
      "calls": []
    }
  ],
  "calls": [
    {
      "id": "call-id",
      "turnId": "turn-id",
      "parentId": "model-call-id-or-null",
      "type": "tool.command",
      "kind": "tool",
      "name": "command",
      "status": "error",
      "startedAt": "UTC ISO-8601",
      "durationMs": 1,
      "summary": "python3 -m unittest ...",
      "detail": "command output",
      "error": "命令退出码 1"
    }
  ],
  "diagnostics": {}
}
```

## Viewer 数据加载

```text
GET ./data/sample-trace.json
```

静态部署无需额外 API。
