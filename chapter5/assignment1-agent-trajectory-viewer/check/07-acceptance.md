# 验收记录

## 必备项

- [x] 总运行时长：真实页面显示 `2 分 45 秒`；
- [x] 对话轮次：真实页面显示 `2` 轮；
- [x] 每次调用开始时间：UTC 时间轴与详情；
- [x] 每次调用持续时长：条形宽度、行尾和详情；
- [x] 每次调用内容：摘要与详情抽屉；
- [x] 调用先后关系：Turn 泳道和瀑布位置；
- [x] 可运行说明：`README.md`；
- [x] 真实示例：最新 Codex 会话和截图。

## 加分项

- [x] 调用类型；
- [x] 调用状态；
- [x] 父子关系；
- [x] 错误信息；
- [x] 模型和工具名称。

## 证据

- 最新会话脚本：`scripts/pull_latest_session.sh`
- 运行摘要：`artifacts/run/summary.json`
- 脱敏原始事件：`artifacts/raw/sample-session.jsonl`
- 统一轨迹：`frontend/public/data/sample-trace.json`
- 总览截图：`screenshots/trace-live-overview.png`
- 调用详情截图：`screenshots/trace-live-detail.png`
- 测试结果：`check/06-test-report.md`

## 结论

作业五要求已覆盖。
