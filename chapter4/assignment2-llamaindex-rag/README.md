# 基于 LlamaIndex 的登录项目混合检索 RAG

本项目以登录项目资料为语料，基于 LlamaIndex 建立向量索引和 BM25 关键词索引，
使用 RRF 融合两路召回结果，再将带来源编号的证据交给真实模型生成回答。
项目同时验证资料从“30 分钟”更新为“20 分钟”后，旧分块退出当前检索。

## 截图

### 1. 建立索引

![建立索引](screenshots/01-ingest.png)

展示真实 BGE-M3 建库结果：12 个文档、33 个节点、1024 维向量，以及一条带来源
元数据的分块样例。

### 2. 向量、BM25 与 RRF 查询

![三路检索对比](screenshots/02-compare.png)

![三路检索结果与回答](screenshots/02-compare-answer.png)

两张图共同展示完整查询过程：向量检索 Top-5、BM25 检索 Top-5、RRF Top-5、
证据装配、最终回答和引用编号检查。

### 3. 更新为 20 分钟后的验证

![更新后验证](screenshots/03-updated.png)

展示旧 TTL 节点退出、更新后的 Top-5、新回答及引用编号检查结果。

## 一、作业理解

这个作业要求完成一条可追踪、可更新、可验证的 RAG 链路：

1. 对登录项目资料进行解析和分块，并保留文件路径、标题等来源信息。
2. 使用真实 Embedding 建立向量索引，同时基于同一批分块建立 BM25 索引。
3. 分别运行向量检索、BM25 检索和 RRF 混合检索，比较召回结果。
4. 将检索结果装配为带编号的证据，交给真实模型生成有来源引用的回答。
5. 更新资料中的登录会话有效期后，重新建立两类索引。
6. 验证旧分块退出当前检索，新回答引用更新后的资料。

项目最终形成“资料准备 → 双索引 → 混合检索 → 证据装配 → 模型回答 →
资料更新 → 索引重建 → 结果复核”的完整闭环。

## 二、整体架构

```mermaid
flowchart LR
    A[corpus 登录项目资料] --> B[LlamaIndex Document]
    B --> C[标题分块 + SentenceSplitter]
    C --> D[同一批 TextNode]

    D --> E[硅基流动 BAAI/bge-m3]
    E --> F[SimpleVectorStore]

    D --> G[jieba 分词 + BM25]

    Q[用户问题] --> V[向量检索 Top-20]
    Q --> K[BM25 检索 Top-20]
    F --> V
    G --> K

    V --> R[RRF 0.7 / 0.3]
    K --> R
    R --> T[Top-5 证据 E1...E5]
    T --> L[硅基流动 DeepSeek-V3]
    L --> S[带引用回答]
    S --> C1[引用编号检查]

    U[资料更新为 20 分钟] --> D2[重建同一批节点]
    D2 --> F2[重建向量索引]
    D2 --> G2[重建 BM25]
```

架构边界：

- **文档层**负责解析、清洗、分块和来源元数据。
- **索引层**保证向量索引与 BM25 使用同一批节点、同一语料版本。
- **检索层**统一输出 `NodeWithScore`，RRF 只使用名次。
- **生成层**只接收已编号证据，不直接访问原始语料。
- **更新层**同时重建向量和 BM25，并核对旧节点是否退出。

## 三、核心实现

### 1. 文档解析与分块

支持以下资料格式：

- Markdown 文档。
- Python 源码。
- HTML 发布说明。
- CSV 会话矩阵。
- PDF 产品需求文档。

Markdown 先按标题切分，再用 `SentenceSplitter` 控制分块长度。代码文件整文件保留，
避免函数和常量被切断。每个节点包含：

```text
file_path
heading
doc_type
source_hash
node_id
```

节点 ID 由“相对路径 + 标题 + 正文哈希”生成。内容变化后 ID 随之变化，用于判断
旧分块是否退出。

### 2. 硅基流动双模型

Embedding 与回答生成都通过硅基流动 OpenAI-compatible 接口：

```text
Base URL: https://api.siliconflow.cn/v1
Embedding: BAAI/bge-m3
Embedding dimension: 1024
LLM: deepseek-ai/DeepSeek-V3
```

Embedding 适配层会校验：

- 返回向量数量与输入文本数量一致。
- 返回结果按原始输入顺序排列。
- 每个向量维度为 1024。

生成阶段只使用检索到的证据，不读取其他资料。回答中的 `[E1]` 等编号会与当前证据
集合核对；报告同时标记 `semantic_support: NOT_CHECKED`，避免把“编号合法”
误写成“语义正确”。

### 3. 同批节点双索引

LlamaIndex 节点同时进入：

- `SimpleVectorStore`：保存 BGE-M3 向量和节点正文。
- `bm25_nodes.pkl`：保存与向量索引完全相同的节点，供进程内 BM25 使用。

向量存储采用本地 JSON 持久化，不需要启动数据库服务。存储边界独立，后续可以替换成
Milvus，而不改变文档解析、BM25、RRF 和回答生成逻辑。

### 4. BM25 与 RRF

中文使用 `jieba` 分词，并额外保留完整代码标识符，例如
`SESSION_TTL_SECONDS`。

向量分数和 BM25 分数不在同一量纲，因此不直接相加。RRF 公式为：

```text
score = sum(weight / (60 + rank))
```

默认设置：

- 向量候选：Top-20。
- BM25 候选：Top-20。
- RRF 权重：向量 `0.7`，BM25 `0.3`。
- 最终证据：Top-5。

### 5. 证据装配与回答

RRF 结果转换为 `E1`、`E2` 等证据，每条证据包含：

- 证据编号。
- 文件相对路径。
- 标题路径。
- 节点 ID。
- 检索分数。
- 原始分块正文。

模型提示词要求只依据证据回答，并为事实标注引用。生成完成后检查引用编号是否存在、
是否越界，不把结构检查冒充成语义验证。

### 6. 更新一致性

更新验证脚本会：

1. 复制原始语料到 `artifacts/corpus-v2/`。
2. 把登录会话有效期从 30 分钟改为 20 分钟。
3. 删除旧 PDF，并生成更新后的 Markdown 文档替代。
4. 重建 BGE-M3 向量索引和 BM25 索引。
5. 比较新旧节点 ID，确认旧 TTL 节点退出。
6. 重新检索并生成 20 分钟版本的带引用回答。

## 四、项目结构

```text
assignment2-llamaindex-rag/
├── corpus/                    # 登录项目资料
├── scripts/
│   ├── ingest.py              # 建立向量和 BM25 索引
│   ├── query.py               # 单路查询
│   ├── compare.py             # 三路 Top-5 对比与回答
│   └── update_and_query.py    # 更新语料并重建索引
├── src/assignment2_rag/
│   ├── config.py              # 模型、路径和运行参数
│   ├── documents.py           # 文档解析、分块和 TTL 更新
│   ├── embeddings.py          # 硅基流动 BGE-M3
│   ├── storage.py             # 向量索引、BM25 节点和 manifest
│   ├── retrieval.py           # 向量、BM25 和 RRF
│   ├── answer.py              # 证据装配、LLM 调用和引用检查
│   └── reporting.py           # CLI 输出与 JSON 报告
├── tests/                     # 14 个确定性测试
├── artifacts/
│   ├── storage-v1/            # 原始资料索引
│   ├── storage-v2/            # 20 分钟资料索引
│   └── reports/               # 三路查询与更新报告
└── screenshots/               # 真实 CLI 截图
```

## 五、运行方式

### 1. 安装依赖

```bash
uv sync
```

### 2. 临时配置硅基流动凭据

Embedding 和 LLM 默认共用同一把密钥：

```bash
export SILICONFLOW_API_KEY="你的硅基流动密钥"
export SILICONFLOW_BASE_URL="https://api.siliconflow.cn/v1"
export RAG_LLM_MODEL="deepseek-ai/DeepSeek-V3"
```

如生成模型使用独立密钥，再额外设置：

```bash
export RAG_LLM_API_KEY="你的生成模型密钥"
```

### 3. 建立索引

```bash
PYTHONPATH=src .venv/bin/python scripts/ingest.py \
  --corpus corpus \
  --store artifacts/storage-v1 \
  --overwrite
```

### 4. 三路查询与回答

```bash
PYTHONPATH=src .venv/bin/python scripts/compare.py \
  --store artifacts/storage-v1 \
  --question "登录会话的有效期是多少分钟？" \
  --top-k 5 \
  --weights 0.7,0.3
```

只查看检索、不调用 LLM：

```bash
PYTHONPATH=src .venv/bin/python scripts/compare.py \
  --store artifacts/storage-v1 \
  --question "登录会话的有效期是多少分钟？" \
  --top-k 5 \
  --weights 0.7,0.3 \
  --no-llm
```

### 5. 更新为 20 分钟并验证

```bash
PYTHONPATH=src .venv/bin/python scripts/update_and_query.py \
  --source corpus \
  --corpus artifacts/corpus-v2 \
  --store artifacts/storage-v2 \
  --question "登录会话的有效期是多少分钟？" \
  --top-k 5 \
  --weights 0.7,0.3
```

### 6. 测试

```bash
UV_CACHE_DIR=.uv-cache uv run pytest -q
```

最近一次结果：

```text
14 passed
```

## 六、实际运行结果

### 1. 建库结果

```text
文档数：12
节点数：33
Embedding Provider：siliconflow
Embedding Model：BAAI/bge-m3
Embedding Dimension：1024
```

### 2. 三路查询

问题：

```text
登录会话的有效期是多少分钟？
```

RRF 前五条：

| 排名 | 来源 | 标题 |
|---|---|---|
| 1 | `docs/session-rules.md` | 登录会话有效期规则 > 有效期长度 |
| 2 | `docs/payment-session.md` | 支付会话规则 > 与登录会话的区别 |
| 3 | `app/session.py` | 正文 |
| 4 | `app/config.py` | 正文 |
| 5 | `tables/session-matrix.csv` | 正文 |

真实模型回答：

```text
根据证据，登录会话的有效期为30分钟。管理后台规则、SESSION_TTL_SECONDS
代码常量和会话矩阵表均确认当前默认值为30分钟。[E1][E3][E5]
```

引用检查：

```text
status: VALID_CITATIONS
semantic_support: NOT_CHECKED
```

完整三路 Top-5、分数和回答见：

`artifacts/reports/query-comparison.json`

### 3. 更新验证

```text
更新后有效期：20 分钟
退出旧 TTL 节点：9 个
旧 PDF 退出当前语料：是
```

真实模型回答：

```text
登录会话的有效期是20分钟。管理后台规则、代码常量 SESSION_TTL_SECONDS
和会话矩阵表均已更新为20分钟。[E1][E3][E5]
```

引用检查：

```text
status: VALID_CITATIONS
semantic_support: NOT_CHECKED
```

完整变更清单、更新后 Top-5 和回答见：

`artifacts/reports/update-verification.json`

## 七、产物说明

| 路径 | 说明 |
|---|---|
| `artifacts/storage-v1/manifest.json` | 原始语料的模型、节点 ID、语料哈希和分块样例 |
| `artifacts/storage-v1/bm25_nodes.pkl` | 与向量索引同批次的 BM25 节点 |
| `artifacts/storage-v2/manifest.json` | 20 分钟版本的索引清单 |
| `artifacts/reports/query-comparison.json` | 向量、BM25、RRF、证据和回答 |
| `artifacts/reports/update-verification.json` | 旧节点退出、新证据和新回答 |
| `screenshots/01-ingest.png` | 建库结果 |
| `screenshots/02-compare.png` | 三路检索对比 |
| `screenshots/02-compare-answer.png` | RRF 结果、证据装配与真实模型回答 |
| `screenshots/03-updated.png` | 更新后回答与节点退出验证 |

## 八、已验证边界

- 文档解析和稳定节点 ID。
- 同一批节点建立向量与 BM25 双索引。
- BGE-M3 返回数量、顺序和 1024 维校验。
- BM25 中文分词和完整代码标识符保留。
- RRF 等权与加权融合。
- 证据编号、去重和引用越界检查。
- 无模型密钥时明确跳过，不伪造回答。
- 更新语料后旧 TTL 节点退出。
- 更新后真实模型使用 20 分钟资料回答。
