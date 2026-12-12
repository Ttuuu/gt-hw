# Greeting Demo

这是一个用于生成真实 Agent 轨迹的小型 Python 项目。

## 当前行为

`src/greeting.py` 负责生成问候语。测试期望：

- 普通姓名使用 `Hello, <name>!`
- 空姓名或纯空白姓名使用 `Hello, world!`

## 复现

在项目目录执行：

```bash
python3 -m unittest discover -s tests -v
```

当前代码存在一个边界缺陷，测试会失败。
