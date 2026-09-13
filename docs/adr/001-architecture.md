# ADR 001：证据驱动的会议行动 Agent 架构

此文保留 v0.1 的初始取舍；本地 BGE-M3/Qdrant 后续接入决策见 [ADR 002](002-local-hybrid-retrieval.md)。

日期：2026-09-10。状态：已接受，v0.1 已实现与本机验证；具体证据见 [验收记录](../verification.md)。本 ADR 不声称存在生产吞吐、答案正确率或成本改善的实测结论。

## 背景与目标

旧项目的 Eino ReAct、会议工具、Todo 审批和多角色工作流已存在；缺少长会议检索、来源引用和通用持久化恢复，详见 [旧项目审查](../prior-project-review.md)。新项目要回答“证据是否足够、能否形成可审批行动、失败后如何继续”，并使每个重要判断可验证。

v0.1 采用 Python、LangChain 模型组件、LangGraph、SQLite、中文 ngram/英文词 BM25，提供 FastAPI 和 CLI。目标是单机可复现的工程项目，主要业务副作用为写入本地任务表。部署与外部工作系统集成不是本 ADR 的已完成范围。

## 决策与替代方案

| 决策 | 对本项目的具体理由 | 代价与边界 | 没有选择的方案 |
| --- | --- | --- | --- |
| Python | 沿用用户已有会议业务认知，把新增精力放在模型适配、检索评测、故障实验；源码与实验能在一个语言内完成 | 要管理环境、依赖版本与同步/异步边界；不宣称性能优于 Go | 继续 Go/Eino 也合理，但对本次 Python LLM 应用岗位能力展示的增量较少 |
| LangChain 模型组件 | 使用 `langchain-openai` 等适配组件，对外暴露自己的 ModelPort；集中 schema 校验、用量和重试处理 | 不同兼容端点能力并不一致；可替换 SDK，但需要维护端口契约 | 直接 HTTP/原生 SDK 能更轻；当抽象妨碍兼容调试时可替换，不把框架依赖当护城河 |
| LangGraph 状态图 | 流程有条件分支、有界修复、审批暂停、恢复；显式节点比把控制流写进一个 prompt 更便于审查 | 检查点重放、版本演进和业务状态对齐需要工程设计 | 普通函数链适合无恢复需求的流程；自由 ReAct 循环会让这条固定审批业务更难限定 |
| SQLite 业务库与 checkpoint | 无需额外部署，可把提案决策与本地 task 写入建模为事务，适合复现 | 单 worker、图操作串行保护；checkpoint 与业务库不是同一个事务；不宣称高并发 | Postgres 需要部署和迁移维护，待出现多进程写入等真实要求再引入 |
| BM25 + 中英文确定性切词 | 建立可解释、无 embedding API 依赖的 lexical baseline，便于定位召回失败 | 同义改写、指代、跨段否决易失败；分数不是置信概率，阈值需要样例校准 | embedding/hybrid/reranker 后续依据失败分布和预算验证价值 |
| 服务端校验与人工批准 | 模型提议查询与内容，代码决定权限、引用范围、状态流转和可执行性 | quote/字段校验不能证明完整语义蕴含，人工仍需读关键证据 | 再加一个“审核 Agent”可能改善部分错误，但不能替代硬规则和真实评测 |

LangChain 提供模型调用与结构化结果相关接口，但本项目不因依赖 LangChain 就自动具备 provider 原生严格 schema 保证；须检查实际端点支持并在应用层校验。官方参考：[Models](https://docs.langchain.com/oss/python/langchain/models)、[Structured output](https://docs.langchain.com/oss/python/langchain/structured-output)。

## 模型、代码与人的权责

模型负责生成最多三条检索查询，以及基于已给证据的结构化回答/行动草稿。它不能决定 workspace、扩大 meeting 范围、批准自身提案、直接写任务，也不能通过文字要求绕过校验。

代码负责 scope、预算、schema、引用有效性、有界修复、提案内容 hash、批准状态和事务。人工负责判断业务语义是否正确、信息是否足够，并批准或拒绝具体提案。负责人缺失时进入澄清/复核状态；系统不得为了输出“完整”而虚构负责人。

实现流程：

```mermaid
flowchart LR
  A[Plan 查询] --> B[限定范围检索]
  B --> C[Draft 结构化草稿]
  C --> D[校验]
  D -->|可修复且未超限| C
  D -->|仍有错误| E[needs_review]
  D -->|QA 完成| F[返回答案]
  D -->|行动有效| G[保存提案及 hash]
  G --> H[审批 interrupt]
  H -->|reject| I[拒绝结束]
  H -->|approve| J[幂等写本地任务]
```

合同和 schema 证据：[implementation-contract.md](../implementation-contract.md)、[schemas.py](../../src/meeting_agent/schemas.py)。实现与测试入口为 `src/meeting_agent/workflow.py`、`validation.py`、`provider.py`、`storage.py`、`retrieval.py` 和 `tests/`。

## 持久化与重放语义

LangGraph checkpointer 保存 thread 的图状态，供恢复使用；应用业务库保存 meetings、runs、proposals、tasks 和事件。它们承担不同职责。官方文档区分 checkpoint 与应用数据 store，并说明内存 checkpoint 无法跨进程重启保留状态：[Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)。

恢复 interrupt 时，包含 interrupt 的节点会从开头重跑。因此，interrupt 之前的持久化动作必须可重放，外部副作用不能随意放在这个位置。官方依据：[Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)。本项目采用稳定 run_id、提案 hash、事务与状态检查、task 唯一键，避免重复请求/重放创建重复本地任务；这不等于 LangGraph 自动提供 exactly once。

业务事务与 checkpoint 提交之间仍有崩溃窗口。假设 task 事务已提交但 checkpoint 尚未更新，执行节点重放应返回已创建任务，并修复运行结果；假设 checkpoint 保存了完成状态但展示用 run 状态没更新，读/重试路径应能重新对齐。必须用测试和故障实验验证这些窗口，不能靠“用了 SQLite”宣布解决。

SQLite 的原子提交针对数据库事务；不同数据库/非事务外部系统不会自动共享原子性。WAL 改善读写并发，但仍只有一个 writer，并不能消除部署限制。官方依据：[Atomic commit](https://sqlite.org/atomiccommit.html)、[WAL](https://sqlite.org/wal.html)、[Appropriate uses](https://sqlite.org/whentouse.html)。v0.1 因此限制单 worker，以进程文件锁保护图调用。

## 检索、引用与质量的边界

BM25 使用词频饱和、词项权重和长度归一化。我们采用它来建立 lexical baseline，尚未证明其优于任何向量方案。算法参考：[Stanford IR Book：Okapi BM25](https://nlp.stanford.edu/IR-book/html/htmledition/okapi-bm25-a-non-binary-model-1.html)。

检索只接收数据库已按 workspace/meeting 过滤的 chunks。与 `head` 截断基线比较时必须保持同一字符预算、相同输入集和相同 gold 证据。`head` 是“同预算从头截断”而非把完整会议全部交给大上下文模型；评测名称必须反映这一点。

引用校验检查 chunk 是否在本轮上下文中、quote 是否为原文子串，以及行动字段是否得到自身引用中明确字符串的支持。其意义是降低虚构来源和显然无据字段的风险。反例：“王明说预算由李华负责”同时包含两个名字，字符串检查仍不足以证明 owner=王明 正确。否定、撤销、跨句指代也需语义评估。

fake 模型用于精确触发工程分支。真实模型质量需人工标注或独立审核的评测样例；少量合成 smoke 仅验证端点兼容和有限样例表现。记录原始失败，不把修复后样例删掉再宣称全对。

## 何时重新决策

| 可观察触发条件 | 候选变化 | 先完成的实验 |
| --- | --- | --- |
| 同义改写/缩写/指代造成的 lexical 漏召回在真实问题中反复出现 | embedding 与 BM25 hybrid；必要时 query expansion | 冻结失败样例与独立留出集，比较 Recall@k、证据预算、延迟、成本与否决信息遗漏 |
| 候选中已经含 gold 证据，但正确证据经常排不到预算内 | reranker | 固定候选集合，比较排序质量与端到端答案质量；核算新增调用时延 |
| 多用户并发写、多个应用实例、远程数据库、备份恢复要求 | Postgres 业务库和对应 checkpointer | 并发冲突、迁移、恢复、权限测试；先定义目标再压测，不凭空设 QPS 成绩 |
| 任务长于 HTTP 生命周期，需要公平调度、主动重试、取消、后台持续推进 | 持久队列/worker/outbox | 明确 ack、lease、重投、取消与幂等语义；模拟 worker 崩溃 |
| 需要飞书/Jira 等外部执行 | 连接器、外部幂等键、outbox、状态核对 | 使用沙箱目标；验证“成功但回包丢失”的歧义和人工恢复路径 |
| 不同独立任务可并行，且分工相较单流程有质量/延迟收益 | 多 Agent 或子图 | 保持数据与预算一致进行消融；评估协调成本、冲突率和失败定位 |

这些是重新选择技术的条件，不是当前项目已支持的功能。
