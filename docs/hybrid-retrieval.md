# BGE-M3、Qdrant 与 BM25 混合检索

本轮已完成本地部署、索引与工作流接入、新问题集，以及三路真实检索对照。默认仍保留已有增强 BM25；`dense`、`hybrid` 可以显式切换。本轮没有调用 DeepSeek 生成答案，检索指标不等于答案准确率。

## 本机已运行的组件

| 组件 | 实际配置 |
| --- | --- |
| Ollama | 0.12.9，宿主机进程，127.0.0.1:11434 |
| BGE-M3 | `bge-m3`，GGUF F16，566.70M，1024维 dense |
| 推理配置 | `num_ctx=8192`、`num_gpu=0`、`truncate=false`，输出 L2/float32 归一化 |
| Qdrant | 1.19.1，Linux arm64 容器，127.0.0.1:6333/6334 |
| 索引 | unnamed Cosine 向量，默认精确搜索，原始块及版本按作用域过滤 |

模型 digest 为 `7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab`。镜像固定为 `qdrant/qdrant@sha256:12364fe851b9f17356fc88189fc06d1b521262e04659ec7345975b00c9246a10`。详见 [运行版本记录](../reports/local-retrieval-runtime.json)。

Docker Hub 首次连接较慢，重试后镜像成功拉取且确认为 arm64；最后采用该镜像并纳入 Compose，未使用 x86 仿真。期间尝试的原生二进制备用下载已停止。其他容器没有重启或修改。

当前 Ollama 默认推理路径对部分中文长片段返回 runner EOF，同一输入切 CPU 后成功。本轮因此固定 CPU，并把该选项纳入 fingerprint，所有文档和查询统一重建；不将成功的英文默认路径与中文 CPU 向量混为一个索引版本。记录见 [诊断](../reports/ollama-runner-diagnostic.json) 和 [首轮失败报告](../reports/hybrid-retrieval-v1-initial-ollama-failure.json)。这定位了可用的运行配置，没有证明 EOF 的底层根因。

## 怎么使用

服务已经启动。重建环境时，先安装锁定依赖与启动 Qdrant：

```bash
uv sync --frozen
docker compose -f compose.retrieval.yml up -d
```

Ollama 使用宿主机安装，首次启动在单独终端执行（已有服务时不重复启动）：

```bash
mkdir -p runtime/ollama/models
OLLAMA_MODELS="$PWD/runtime/ollama/models" OLLAMA_HOST=127.0.0.1:11434 ollama serve
```

另一个终端下载模型并检查服务：

```bash
ollama pull bge-m3
uv run meeting-agent retrieval-health
```

配置项见 [.env.example](../.env.example)。现有含密钥的 `.env` 未被修改。`EMBEDDING_NUM_GPU=0` 是项目默认稳定参考配置；如果以后测试其他推理设置，需新 fingerprint、新索引和独立报告，不要混用缓存。

先导入会议，再用命令返回的实际 meeting_id 建索引：

```bash
uv run meeting-agent import-corpus --source vcsum --split train --limit 1
uv run meeting-agent index-meeting MEETING_ID
uv run meeting-agent run MEETING_ID '会议最终确认了什么？请引用原文。' --retrieval hybrid
```

`--retrieval dense` 使用纯向量；`--retrieval bm25` 使用现有增强词面工作流。设置 `AGENT_RETRIEVAL_MODE` 可改变服务默认值；服务启动后修改配置需要重启。切换方案评测时使用新的 run/idempotency_key，以免返回已有幂等结果。

API 提供 `POST /v1/meetings/{meeting_id}/index`；先按 API key 绑定工作区，再读取原文建索引。数据、模型或远端索引出现损坏时可以强制重建：

```bash
uv run meeting-agent index-meeting MEETING_ID --force
```

对应 API 为 `POST /v1/meetings/{meeting_id}/index?force=true`。只删除并重建当前 workspace/meeting/index_version 的派生点，其他会议和版本保留。

## 数据流和一致性

```mermaid
flowchart LR
    S[SQLite 原文与权限] --> B[BM25 词面召回]
    S --> E[本地 BGE-M3 编码原始块]
    E --> Q[Qdrant 版本化向量索引]
    U[原问题与规划查询] --> B
    U --> QE[本地 query embedding]
    QE --> Q
    B --> F[RRF 融合]
    Q --> V[核对 scope / ID / hash / offsets]
    V --> F
    F --> P[共同原文窗口组装]
    S --> P
    P --> A[原 Agent 校验、审核、审批流程]
```

SQLite 继续保存原文和业务状态。Qdrant 不存参考答案，也不作为会议正文的权威来源；回包按 SQLite 提供的 chunks 再核对 scope、源 ID、hash、offset、ordinal 和点 UUID。

每次向量查询强制 `workspace_id + meeting_id + index_version` 过滤。模型 digest、推理选项、维度、规范化规则及原文块 manifest 参与索引身份。不存在先跨工作区搜索再过滤的步骤。

索引构建流程是 `pending → embed/upsert(wait=true) → 精确计数校验 → ready`。本地文件锁防止重复构建；业务 SQLite 与 Qdrant 没有共享事务。部分写入失败保持 failed，重新构建可恢复；强制重建解决点数未变的 payload 损坏和多余点问题。

默认查询不自动做昂贵建库。索引未 ready、模型 tag 发生变化、远端返回损坏数据时，生产路径可以明确降级到 BM25；`retrieval_diagnostics` 会保存 requested_mode、actual_mode、fallback、fallback_reason。`AGENT_RETRIEVAL_FALLBACK=false` 禁用降级。评测强制禁用，失败单独计数，不能充当 hybrid 成功结果。

`runtime/` 中的模型缓存、向量缓存、Qdrant 存储和版本记录均为派生数据。缓存不保存原文，但向量和 hash 仍应按原业务数据管理，不应视为匿名数据。

## 新增问题集

[hybrid-qa-v1.json](../data/local/meeting-corpus/evaluation/hybrid-qa-v1.json) 包含 **12 场、36 问**：

- dev/test 各6场18问，各含3个不同 AMI 系列和3场 VCSum。
- 每场2个有答案问题、1个未讨论问题，总计24 answer、12 abstain。
- 68处 gold spans 均通过原文 Unicode 半开字符区间校验，允许跨 chunk。
- 会议、AMI系列、原文hash跨 split 交集为0；与既往评测使用的会议/AMI系列交集为0。
- 直接阅读原文编写问题，没有用参考摘要或 claim 改写问题；`human_verified=false`。

数据及审计在 `data/local/` 忽略目录中，详见 [隔离审计](../data/local/meeting-corpus/evaluation/hybrid-qa-v1-audit.json)。它是代理编写并核查来源的定向问题集，非独立人工金标或人类盲测。运行前固定数据和参数，部署修复后原样复测，未根据 test 分数调检索权重。

## 三路对比如何保持一致

```bash
uv run meeting-agent eval-hybrid \
  --dataset data/local/meeting-corpus/evaluation/hybrid-qa-v1.json \
  --output reports/my-hybrid-eval.json \
  --data-dir runtime/hybrid-evaluation
```

可用 `--split dev` 或 `--split test` 单独运行。完整报告逐会议/问题原子保存，返回错误时不丢掉已有结果；CLI 在任何 arm 有错误时以非零码退出。运行新实验应使用新的 output 路径保留历史。

三路都用原问题、相同原始块、同一作用域、20候选、同一窗口组装器与6000字符预算。dense 使用 Qdrant exact，hybrid 使用应用侧等权 RRF（常数60）。无 planner、答案模型、reranker 或自动调参。先单独计量 query embedding 并写缓存，再量 warm retrieval，缓存未命中时不能伪称 warm。

**这里的 BM25 是 controlled 共同组装基线，不等同于默认线上增强 BM25。** 默认线上还包含多查询保底与更细的时序规则。下一轮完整系统比较必须让三路使用同一份规划查询和相同后处理，不能把本轮分数直接当作线上方案替换证明。

## 实际结果

CPU 配置下，395个原始块全部成功建索引，36题×3路无服务/协议错误。完整结果：[hybrid-retrieval-cpu-v1.json](../reports/hybrid-retrieval-cpu-v1.json)。

| 有答案问题指标（24题） | BM25 | Dense | Hybrid |
| --- | ---: | ---: | ---: |
| 候选宏平均 span recall@20 | 73.89% | 92.92% | 90.56% |
| 候选包含全部所需证据 | 15/24 | 19/24 | 20/24 |
| 最终上下文宏平均 span recall | 67.50% | 58.13% | 72.85% |
| 最终6000字包含全部证据 | 12/24 | 10/24 | 14/24 |
| 首个完整证据 MRR@20 | 0.7004 | 0.6618 | 0.6355 |

| 最终完整证据覆盖，分组 | BM25 | Dense | Hybrid |
| --- | ---: | ---: | ---: |
| dev（12题有答案） | 6/12 | 3/12 | 5/12 |
| test（12题有答案） | 6/12 | 7/12 | 9/12 |

Dense 补充了候选，但最终窗口覆盖反而较弱；混合总体增加了两题的完整证据覆盖，dev 却低于 BM25。候选召回、排序和上下文分配仍需分别归因，不能将“召回了更多”直接等同于“回答更正确”。本轮因此保留 BM25 默认路径，提供显式 dense/hybrid 选项，未宣布混合检索普遍更优。

12个无答案问题三路都返回了非空上下文。这只是检索行为，不是100%误答率；是否拒答要由后续生成与证据充分性评测判断。gold spans 不是所有等价证据的穷举，严格整段覆盖也可能低估部分语义充分的结果。

## 时间与工程验收

- 12场索引构建耗时之和约 **162.87秒**；实际编码395个文档块和36个查询。
- query embedding 平均 **146.72ms**，按最近秩计算的样本 p95 **224.33ms**。
- BM25/dense/hybrid 的平均 warm retrieval 分别约 **3.67 / 7.94 / 10.66ms**，不含 query 推理，也不是冷启动完整问答延迟。
- 本轮实际部署、HTTP API 联调通过：强制重建、重复复用、跨工作区404、hybrid工作流实际使用向量服务且没有降级。生成器使用fake，仅验证连接和业务约束：[API smoke](../reports/hybrid-api-smoke.json)。
- 全套 **383项测试通过**，Ruff通过。覆盖版本漂移、异常向量、缓存隔离、作用域篡改、索引部分失败、强制重建、ANN空结果、生命周期清理、跨块区间计分及降级误报等。

上述时间是当前本机的一次小规模测量，包含特定 Ollama/模型/CPU配置，不是生产 SLA。汇总和限制见 [latest-hybrid-validation.json](../reports/latest-hybrid-validation.json)。

## 实现入口与依据

代码：[embeddings.py](../src/meeting_agent/embeddings.py)、[vector_index.py](../src/meeting_agent/vector_index.py)、[hybrid_retrieval.py](../src/meeting_agent/hybrid_retrieval.py)、[hybrid_evaluation.py](../src/meeting_agent/hybrid_evaluation.py)。

Ollama 的 `/api/embed` 支持批量文本和 `truncate=false`，过长输入应报错而非静默改变文档：[官方接口](https://docs.ollama.com/api/embed)。本项目只使用 Ollama 提供的 BGE-M3 dense 表示，未把其 learned sparse 当作 BM25：[模型页](https://ollama.com/library/bge-m3)。Qdrant Query API 提供过滤、向量查询与参数化搜索：[官方接口](https://api.qdrant.tech/api-reference/search/query-points)。
