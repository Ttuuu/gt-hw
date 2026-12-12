# 需求理解与追踪

## 理解

作业重点不是聊天界面，而是把一次完整 Agent 对话拆解为可分析的调用时间线。时间的正确性和真实数据证据比视觉装饰更重要。

## 需求追踪矩阵

| 要求 | 设计 | 实现 | 验证 |
|---|---|---|---|
| 总运行时长 | Turn 墙钟时间 | `session.durationMs` | 页面汇总卡、schema 测试 |
| 对话轮次 | 按 `turn_id` 聚合 | `turns[]` | 页面泳道、解析器测试 |
| 开始时间 | 事件毫秒时间戳 | `startedAt` | 页面时间轴、真实样例 |
| 持续时长 | 起止时间差 | `durationMs` | 页面条形宽度、详情 |
| 内容摘要 | item 内容标准化 | `summary/detail` | 解析器测试、详情截图 |
| 调用类型 | item type 映射 | `type/kind` | 类型筛选、颜色 |
| 状态 | status/exit code | `status/error` | 失败调用截图 |
| 父子关系 | 同轮模型→后续工具 | `parentId` | 详情抽屉、纯函数测试 |
| 模型/工具 | session/tool metadata | `model/toolName` | Hero 与详情 |
| 可运行 | Vite + Python CLI | 全部源码 | 构建与启动验证 |
| 真实样例 | Codex 受控会话 | raw + normalized | 文件和截图 |
