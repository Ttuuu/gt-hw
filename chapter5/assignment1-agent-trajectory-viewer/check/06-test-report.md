# 测试报告

执行时间：2026-12-12

一键命令：

```bash
./scripts/verify.sh
```

## Python

```text
$ uv run pytest -q
..........                                                               [100%]
```

结果：10 个测试通过。

覆盖点：

- Turn、Call、Summary 和父子关系；
- 真实 Codex `FileChange.changes` 字典格式；
- `duration` 毫秒回退；
- session 模型元数据；
- 家目录、临时目录和常见密钥脱敏；
- 损坏 JSONL 与未知事件诊断；
- CLI parse、validate 和非法 JSON 处理。

覆盖率命令：

```bash
uv run pytest --cov=src/codex_trace --cov-report=term-missing -q
```

实际结果：`329` statements，`57` missed，总覆盖率 `83%`。

## 数据校验

```text
$ uv run codex-trace validate frontend/public/data/sample-trace.json
OK: frontend/public/data/sample-trace.json
```

真实样例结果：

- Turn：1；
- 调用：14；
- 模型调用：9；
- 工具调用：4；
- 失败调用：1；
- 对话墙钟时长：9.0 秒。

## 前端单元测试

```text
$ npm test

✓ tests/trace.test.ts (8 tests)
✓ tests/app.test.ts (3 tests)
✓ tests/components.test.ts (7 tests)

Test Files  3 passed (3)
Tests       18 passed (18)
```

覆盖点：

- 时长和 UTC 时间格式；
- 时间轴位置、宽度和父子缩进；
- 类型、状态和文本筛选；
- 汇总卡；
- Turn 折叠；
- 调用详情；
- 空数据与加载失败。

覆盖率命令：

```bash
npm run test:coverage
```

实际结果：

```text
Statements  83.76%
Branches    82.50%
Functions   73.84%
Lines       86.06%
```

## 生产构建

```text
$ npm run build

✓ 1425 modules transformed.
dist/index.html                   0.51 kB
dist/assets/index-Cu-9XqLV.css  350.22 kB
dist/assets/index-OiWQnd6Y.js   273.23 kB
✓ built in 1.40s
```

结果：`vue-tsc --noEmit` 与 Vite 构建均成功。

## 浏览器验证

通过 Codex 内置浏览器打开 `http://127.0.0.1:4173/`，确认：

- 页面显示模型 `newapi-2/deepseek-v4.1-flash`；
- 总时长 `9.0 秒`；
- 1 个 Turn；
- 14 次调用；
- 1 次失败；
- 失败命令显示退出码 1 和真实失败输出；
- 文件变更与回归测试调用按时间顺序展示。
