# DecisionOps Agent · 会议决策与执行助理

把会议原文变成**可追溯的回答、可审核的行动和可恢复的执行记录**。基于 Python、LangChain 模型组件、LangGraph、FastAPI 和 SQLite，面向 LLM 应用 / Agent 工程岗位的可运行个人项目。

它延续 EinoMeetingAgent 的会议领域，新增重点是证据检索、引用校验、可恢复状态图和可复现评测。旧项目已经有 ReAct 与 Todo 确认，不能把换语言当成全部创新：[旧项目审查](docs/prior-project-review.md)。

## 新增：本地 BGE-M3 + Qdrant 混合检索

已部署 Ollama BGE-M3 与 Qdrant 1.19.1，接入 `bm25/dense/hybrid` 可切换路径、版本化索引、明确降级和强制重建。默认继续使用现有增强 BM25，混合路径可用 `--retrieval hybrid` 选择。详见 [部署与使用指南](docs/hybrid-retrieval.md)。

新问题集含12场未使用的公开会议、36问，dev/test按会议和AMI系列隔离。固定协议实测24个有答案问题的最终完整证据覆盖为 BM25 **12/24**、dense **10/24**、hybrid **14/24**；开发/测试组差异明显，未把检索分数当答案准确率。当前 **383项测试通过**。[结果汇总](reports/latest-hybrid-validation.json)

```bash
docker compose -f compose.retrieval.yml up -d
uv run meeting-agent retrieval-health
uv run meeting-agent index-meeting MEETING_ID
uv run meeting-agent run MEETING_ID '最终确定了什么？' --retrieval hybrid
```

## 五分钟运行

需要 Python 3.11–3.14、uv；本次在 Python 3.13 验证。应用的文件锁采用 Linux/macOS `flock`；Windows 请用 WSL。

```bash
uv sync --frozen
uv run meeting-agent demo
uv run meeting-agent eval
uv run meeting-agent serve --fake
```

打开 [交互 API 文档](http://127.0.0.1:8000/docs)。`demo` 完全离线，使用明确标记的规则模型：导入合成会议 → 生成两项提案 → 关闭并重建工作流 → 批准 → 重复批准 → 验证只有两项任务。它证明工程链路，不代表真实 LLM 理解质量。`demo` 只会自动批准它自己创建的合成提案。

现有 `.env` 可直接使用，程序读取 `HARNESS_PROVIDER` 和 `DEEPSEEK_*`，不会覆盖文件。没有配置时参考 [.env.example](.env.example)。密钥、本地数据库和运行目录已加入 [.gitignore](.gitignore)。

```bash
# 真实模型服务；从当前目录 .env 读取配置
uv run meeting-agent serve

# 使用仓库合成会议做三例真实模型 smoke，需要 API 额度
uv run python scripts/live_smoke.py

# 工程回归与静态检查
uv run pytest -q
uv run ruff check .
```

初始 Pro 报告保留在 [reports/live-smoke.json](reports/live-smoke.json)，Flash 切换时的修复前复验见 [模型验证报告](docs/model-validation-flash.md)。最新改动和结果见 [长会议修复](docs/long-meeting-fix.md) 与 [修复汇总](reports/latest-long-meeting-fix.json)。检索基线报告位于 [reports/retrieval-eval.json](reports/retrieval-eval.json)。不能把 smoke 通过率当成泛化准确率。

## 最新：真实长会议修复

已加入原问题保底的独立查询融合、相关时序发言及邻接窗口、问题维度覆盖检查、一次同额度非思考截断恢复，并保存候选草稿及校验历史。仍使用 Flash、6000 字符上下文和 8192 单次输出额度。

v4 对最终决定、任务期限关联、解释目的遗漏三个关键回归点 **3/3 语义通过**，该阶段 **180 项测试通过**。此前 v3 的 8 问公开组为 7 成功/1 部分，4 问留出为 2 成功/2 needs_review；没有混合不同版本宣称全套通过。更复杂的跨段多约束问题仍会漏召回，见 [实际修复与剩余边界](docs/long-meeting-fix.md)。

## Flash 切换时的验证（长会议修复前）

当前 `.env` 配置为 `deepseek-flash`。17 个真实模型验收输入中，15 个完整通过、1 个解释部分覆盖、1 个运行失败；包括原 smoke 3 例、合成边界 6 例及公开真实会议 8 问。公开组存在检索漏证据与 8192 输出截断，保留失败报告及独立代理复核，没有包装成生产准确率。

同样三个 smoke 当时总时延由 Pro 的 64.94 秒到 Flash 的 42.69 秒，但输出 token 从 4510 增加到 9607，并多做一次内容修复。详细限制与归因见 [Flash 验证说明](docs/model-validation-flash.md)。当时全套 134 项测试通过。

## 新增：用户收集的真实数据集

已将提供的归档整理为 **385 场可导入会议**（VCSum 239、AMI 137、内部与旧项目 9），保留来源、数据划分、原句位置和参考标注。重复格式已归并，未知日期保留 null，AI 纪要独立保存。详见 [数据使用指南](docs/datasets.md) 与 [本次数据验收](reports/dataset-preparation.json)。

```bash
uv run meeting-agent corpus-info
uv run meeting-agent import-corpus --source vcsum --split train --limit 5
```

数据整理阶段全套 130 项测试通过。归档没有现成 QA 问题，待复核队列不能直接算人工 QA 金标；现有 36 问合成评测保留，未用真实语料参考答案替换测试问题。Flash 复验另从公开 dev 原文编写了 8 个诊断问题，明确属于代理标注的非盲测样例。

## 一个可演示的业务场景

[合成会议](data/examples/launch-review.json) 先提出 9 月 12 日全量发布，后明确撤销，改为 9 月 15 日内部灰度；最终确认两项任务，预算尚未讨论。

- 问“最终何时、向谁发布”：带出处说明最初建议和最终决定的差别。
- 要求“整理确认的行动”：提取任务、负责人和原文截止日期，进入 `awaiting_approval`。
- 批准提案 hash：写入本地任务；重复批准复用已有结果；拒绝不会写任务。
- 问“批准预算多少钱”：证据不足时拒答，不用常识填一个金额。
- 断开服务再启动：审批继续使用原 run；模型或节点失败通过同 run 的 `retry` 恢复。

```bash
uv run meeting-agent ingest data/examples/launch-review.json
# 将输出中的 meeting_id 代入
uv run meeting-agent run MEETING_ID '最终上线时间是什么？'
uv run meeting-agent run MEETING_ID '整理确认的行动与负责人' --actions --key review-001
# 先阅读 result.draft 和 result.evidence，再代入 run_id 与 proposal_hash
uv run meeting-agent approve RUN_ID PROPOSAL_HASH
uv run meeting-agent show RUN_ID
uv run meeting-agent tasks
```

CLI 操作本机 `local` 工作区。通过 API key 建立的其他工作区通过 API 操作。更改会议原文需重新导入，提案不可原地更换内容或复用旧批准；补充负责人时创建新会议版本与新 run，旧证据和决定保留。

## 系统如何工作

```mermaid
flowchart TD
    I[导入原文：不可变存储与位置切分] --> P[plan：模型规划最多三条检索查询]
    P --> R[retrieve：工作区/会议范围内 BM25]
    R --> D[draft：结构化回答与行动]
    D --> V[validate：引用范围/原文/责任字段]
    V -->|错误，最多一次| D
    V -->|仍然无效| N[needs_review]
    V -->|无证据| A[insufficient_evidence]
    V -->|简单且合格| T{问答或行动}
    V -->|长会议或多维解释| COV[覆盖检查]
    COV -->|有证据但遗漏，共享一次修复额度| D
    COV -->|仍不完整或证据不足| N
    COV -->|合格| T
    T -->|问答| Q[completed：无副作用]
    T -->|有效行动| S[持久化不可变提案与 hash]
    S --> H[LangGraph interrupt：等待人工审批]
    H -->|拒绝| X[rejected]
    H -->|批准| E[SQLite 事务：本地 tasks 与执行标记]
    E --> C[completed：幂等重放]
```

模型决定查询与候选内容；代码决定可访问范围、校验、调用上限、审批权限和副作用。这是**受约束的 Agent 工作流**，没有自由工具循环、模型自我批准或多角色自治群体。详细讨论见 [ADR 001](docs/adr/001-architecture.md)。

| 选择 | 用途与理由 | 承担的代价 |
| --- | --- | --- |
| Python + LangChain 模型组件 | `ChatOpenAI` 适配 DeepSeek 兼容接口，ModelPort 支持替换及测试 | 接口兼容不等于所有 provider 特性完全相同 |
| JSON mode + Pydantic | 明确结构，格式失败有界修复 | JSON 合法不代表事实正确，非 provider strict schema |
| LangGraph | 状态图、条件分支、持久 checkpoint、人工中断恢复 | 需要理解节点重放和两套存储的提交窗口 |
| SQLite + 本地文件锁 | 低部署成本，事务验证本地幂等，多个进程不会同时驱动同一数据库的图 | 图调用整体串行，LLM 等待期间影响其他运行；无多机扩展 |
| 中文 bigram / 英文 BM25 | 无 embedding 服务依赖，可解释的检索基线 | 同义表达、指代、跨块关系和弱词命中可能失败 |
| 本地 BGE-M3 + Qdrant | 可选语义召回与混合检索，缓存和索引可重建 | 增加模型推理与服务维护；实验收益不等同于答案正确率 |
| FastAPI + CLI | OpenAPI 可操作演示，同一服务层避免两套业务逻辑 | 当前同步执行，无异步作业队列和定制前端 |

`uv.lock` 固定本次安装版本；`langchain-openai` 与 `langchain-core` 是实际采用的 LangChain 组件，没有为了名字额外安装整套 LangChain 高层 Agent API。

## 可以检查的工程性质

1. **证据有位置。** 相邻完整发言行聚合到约 900 字符，超长行分段。chunk 保存原文、稳定 ID、行号及半开字符偏移；检索预算截短后重新计算偏移。字符上限不等于 token 上限。
2. **引用限制到本轮上下文。** 只接受实际提供给模型的 chunk；quote 必须是逐字子串；owner/due_date 必须出现在该行动自己的有效引用中；缺负责人不进入审批。
3. **审批有内容和身份边界。** 服务端 API key 映射工作区，不能通过模型字段或 `X-Workspace-ID` 选择权限；提案 hash 绑定不可变内容；审批决定不可反转。
4. **本地执行可以重放。** task 插入和提案 executed 标记在一个事务，唯一约束防重；checkpoint 与业务数据库分开提交，通过幂等重放与状态对齐恢复。
5. **失败是可观察状态。** 模型错误脱敏；节点、审批与调用用量写入事件表。格式修复、临时网络重试、内容修复分别有上限，未知 usage 明确标为未知。
6. **传输含义准确。** `/events` 是有游标的 SSE 事件回放，返回当前已保存事件后关闭。它不是 token streaming，也不是后台持续运行调度器。

真实引用**不保证语义蕴含**，字面姓名匹配也不能证明任务归属。项目专门保留了一个校验会通过但语义错误的反例，作为当前能力边界；行动执行前必须人工审阅。当前动作只写本地任务，没有实现飞书发送、远程任务服务、ASR或长期对话记忆。语义向量与混合检索已经作为可选路径接入，效果范围见单独评测。

## 代码与学习入口

```text
src/meeting_agent/
  schemas.py       输入、计划、引用、回答、行动与审批契约
  config.py        兼容现有 .env，服务端工作区令牌
  provider.py      LangChain / DeepSeek；显式 fake；格式与网络重试
  prompts.py       有版本的提示词与不可信证据边界
  retrieval.py     原文切分、中英 BM25、同预算 head 基线
  validation.py    引用与行动字段校验及语义限制
  storage.py       SQLite 业务事务、事件、提案与 tasks
  workflow.py      持久状态图、中断、恢复与重放
  api.py           FastAPI、鉴权、请求限制、事件回放
  cli.py           导入、运行、审批、demo、eval 与 serve
  evaluation.py    固定数据和逐样本检索评测
  embeddings.py    Ollama BGE-M3、严格向量校验和版本化缓存
  vector_index.py  Qdrant过滤索引、构建状态、完整性与强制重建
  hybrid_retrieval.py 三路召回、RRF、共同窗口与明确降级
  hybrid_evaluation.py 按会议隔离的原文span对比
tests/             状态、事务、隔离、故障、真实进程竞争等回归
data/              明确标记的合成演示与评测数据
reports/           实际运行生成的报告
docs/              选型、验收、评测、简历与面试材料
```

最新可复制经历见 [简历项目描述](docs/resume-project.md)，包含长短版、60秒讲述和数字口径。再对照 [面试手册](docs/interview-playbook.md) 与代码跑实验，其中有20个深入追问。[AI 协作指南](docs/ai-collaboration.md) 回答如何协作、否定 AI、做决策和复盘失败。[运行手册](docs/runbook.md) 解释启动、状态与恢复；[开发复盘](docs/development-retrospective.md) 记录本次真实发现，个人贡献需自己复现后如实表述。
