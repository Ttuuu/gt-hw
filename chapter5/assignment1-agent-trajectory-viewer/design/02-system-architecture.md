# 系统架构

## 组件

### Capture

`scripts/capture_sample.sh` 创建临时工作区，调用 Codex，定位持久化 session，并裁剪、脱敏轨迹所需事件。

### Parser

`src/codex_trace/` 将 Codex 事件转换为统一模型：

- Turn：对话轮次与墙钟时间；
- Call：模型、工具、计划和子 Agent 调用；
- Session：模型、来源、工作目录和总时长；
- Diagnostics：损坏行、未知事件和截断记录。

### Viewer

Vue SPA 读取 `sample-trace.json`，提供：

- 汇总指标；
- 类型、状态和关键词筛选；
- Turn 泳道；
- 调用瀑布图；
- 详情抽屉。

## 数据流

```text
临时样例工作区
    → codex exec
    → Codex persisted session
    → 事件裁剪与脱敏
    → codex-trace parse
    → schema validation
    → sample-trace.json
    → Vue Viewer
```

## 可靠性

- 损坏 JSONL 不会导致有效记录全部丢失；
- 未知 item 单独计数；
- 缺失时间字段有兼容回退；
- CLI 输出采用临时文件 + `os.replace` 原子替换；
- Viewer 无数据或加载失败时显示明确状态。
