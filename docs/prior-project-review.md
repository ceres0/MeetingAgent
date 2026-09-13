# 旧项目审查：从 EinoMeetingAgent 到 DecisionOps Agent

审查日期：2026-09-10。旧项目本地路径：`/Users/ceres/CodingRepository/EinoMeetingAgent`。此次只读检查 README、roadmap、业务源码和测试源码，未读取密钥配置、未修改旧项目、未运行旧项目测试。

本文件是源码审查记录，不是用户过往经历的代写。下文“测试存在”表示查到了测试实现；历史文档中的测试通过记录不代表本次重新执行。

## 审查结论

旧项目已有 ReAct 工具调用、服务端 meeting/session 范围限制、Todo 审批、SQLite 持久化，以及多角色讨论与摘要暂停恢复。新项目的价值应来自可追溯证据、受约束的行动执行、故障恢复和评测。仅把 Go 改成 Python 或增加角色数量，不能证明新的工程能力。

## 已实现的能力

下表定位均相对于旧项目根目录。行号来自本次读取的源码快照。

| 能力 | 代码证据 | 可成立的表述 |
| --- | --- | --- |
| API 与服务边界 | `internal/api/routes.go:11`、`models/meeting_service.go:18` | Hertz 路由集中注册；会议创建逻辑在服务层 |
| 多种持久化 | `models/meeting_store.go`、`models/chat_history_store.go:12`、`models/todo_confirmation_store.go:75` | 会议为 JSON 文件；Todo、聊天历史、审批与多角色运行信息使用 SQLite |
| Eino ReAct | `models/meeting_agent.go:22`、`handlers/meeting.go:149` | `/agent/chat` 确实接入 ReAct builder；不是只定义了工具而没有使用 |
| 服务端工具范围 | `models/agent_tools.go:22`、`:271` | `ScopeToMeeting` 绑定范围；模型请求不同 meeting_id 时被业务代码拒绝 |
| 创建 Todo 需确认的 Agent 路径 | `models/agent_skills.go:54`、`models/agent_tools.go:177` | 该 Agent 的 create_todo 实际生成持久化提议，而非直接写 Todo |
| 审批原子性和重复批准 | `models/todo_confirmation_store.go:146`、`:177` | 同库事务创建 Todo 并记录 approved/todo_id；已批准请求复用结果 |
| 多角色讨论工作流 | `models/multi_roleplay_workflow.go:100`、`:367` | prepare→discussion→summary；每轮主持人后专家依次发言 |
| 摘要暂停和恢复 | `models/multi_roleplay_workflow.go:219`、`:284` | 支持 awaiting_summary_approval；恢复摘要，已完成结果可直接复用 |
| 部分失败处理 | `models/multi_roleplay_workflow.go:203`、`:438` | 专家调用失败提供占位；主持人失败终止并尝试保存部分讨论 |
| 基础运行观测和超时 | `models/llm_observability.go:15`、`main.go:47` | 普通模型调用有 run_id/provider/model/duration/error；存在请求 context timeout |

相关测试源码：`models/todo_confirmation_store_test.go:9` 覆盖范围、重复批准、拒绝终态及 resolving 恢复；`models/multi_roleplay_workflow_test.go:44` 起覆盖轮次、暂停、失败和恢复；`models/meeting_agent_chat_test.go:49` 起覆盖历史与 SSE 事件顺序。

## 文档设想与源码现状

| 主题 | 源码与文档证据 | 状态 |
| --- | --- | --- |
| 长会议检索 | `models/meeting.go:185` 直接发送全文；`models/agent_tools.go:87` 返回完整会议；`docs/current-roadmap.md:89` 明确缺少 chunking/FTS/vector/source attribution | 未实现 RAG，不可写为现有成果 |
| 会话摘要记忆 | `models/meeting_agent_chat.go:13` 使用最近 10 条；`docs/current-roadmap.md:104` 明确摘要记忆未实现 | 已有原始聊天历史，尚无滚动摘要记忆 |
| 任意节点断点恢复 | `models/multi_roleplay_workflow.go:340` 轮次为内存循环；`:291` 恢复仅接受 awaiting summary 或 completed | 有摘要恢复，不等于通用 durable execution |
| token 流式 Agent | `models/meeting_agent_chat.go:73` 完整 Generate；`:83` 一次发送答案 | 有 SSE 生命周期，不是 token streaming |
| Agent 工具观测 | `models/llm_provider.go:63` 普通模型包观测层；`:75` 的工具调用模型未包该层 | 不宜宣称完整 Agent/tool/token/cost trace |
| 多租户鉴权 | `main.go:17` 中间件为 run ID、timeout、logger；路由无用户鉴权 | meeting scope 是工具范围，不等同于已认证的租户权限 |

`agent.md` 的“Capabilities Not Yet Complete”与 roadmap 可帮助找方向，但不能替代读代码。例如源码已有 timeout，不应沿用旧计划中“需要实现超时”的说法。

## 本轮由代码推导的风险

以下没有被本轮运行复现，更不代表用户过去遇到过生产事故。

1. **审批覆盖不一致。** `models/meeting_service.go:60` 在导入会议时直接依据模型抽取 TodoList 创建任务。审批对 `/agent/chat` 成立，但“所有 AI 写入都需要人工审批”不成立。
2. **跨存储部分失败。** 同一方法先创建 SQLite Todo，再在 `:69` 保存会议 JSON；Todo 写失败只打印日志，会议保存失败可能留下无对应会议文件的 Todo。需要注入文件保存失败验证，而不是仅靠推理宣布事故发生。
3. **多提议呈现不完整。** `models/todo_confirmation_store.go:51` 的 `LatestPending` 只取一条；`models/meeting_agent_chat.go:87` 只发布该请求。若同一轮产生多个提议，需要验证其余请求是否仍可被用户发现。
4. **摘要并发恢复可能重复调用模型。** `ResumeSummary` 先读取 awaiting 状态再生成摘要，未见原子占用该状态的过程。可能浪费调用，不能据此直接推断出现重复业务副作用。
5. **状态保存错误有被忽略的路径。** `models/multi_roleplay_workflow.go:90`、`:206` 等使用 `_ = SaveRun`。真正进程崩溃与数据库故障的恢复语义需要单独测试。
6. **聊天内容进入请求日志。** `handlers/meeting.go:134` 从 query 取 message；`main.go:75` 将完整 query string 拼入日志。新项目宜用 POST 请求体，并按字段记录元数据。

## 对新项目的增量要求

新项目设计依据见 [协作契约](implementation-contract.md) 和 [ADR 001](adr/001-architecture.md)。本文件创建时，以下是验收目标，最终实现状态以源码、测试和实际运行记录为准。

| 增量 | 需要交付的证据 | 不能据此宣称 |
| --- | --- | --- |
| 限定 workspace/meeting 的 BM25 检索 | 两个相同关键词的会议与工作区隔离测试；命中 chunk 与原文偏移 | 已实现通用语义检索或跨租户生产权限体系 |
| 答案/行动引用校验 | 引用必须来自本轮送入模型的 chunk；quote 为原文子串；伪造引用失败用例 | 字符串匹配证明语义正确、彻底消除幻觉 |
| 受约束行动闭环 | owner/date 证据检查、缺信息停在 needs_review、提案 hash、批准后幂等写本地任务 | 已向飞书/Jira 等外部系统可靠交付 |
| LangGraph 持久化恢复 | 暂停后关闭实例并新建实例恢复；重试与重复批准测试 | 任意外部副作用 exactly once 或进程杀死实验已完成 |
| 事件与用量记录 | run/node/LLM usage/错误状态、事件游标重放 | token 流、完整分布式 tracing、缺失 usage 时的真实成本 |
| 评测与失败分析 | 固定数据集、基线、质量口径、真实模型样例及失败记录 | fake 测试分数等于模型质量，少数合成样例代表生产效果 |

## 用户可以亲自完成的验证

- 用本地合成会议复现一次“原始方案在后文被否决”，比较系统是否采用最终决定。
- 为同义改写设计 BM25 不易命中的问题，记录漏召回，决定是否值得加 embedding。
- 在审批暂停后启动新实例恢复，核对 task 数量、提案 hash 和事件记录；再进行独立进程终止实验，并区分两种证据强度。
- 直接提交不存在的 chunk_id、原文没有的负责人、过期 proposal_hash；记录具体拒绝位置。
- 选取一条模型输出做人工语义审查，找到“引用是真的、结论仍然不成立”的例子，保留原输出和修订。

执行后再把结果写入 [面试手册](interview-playbook.md) 的个人实验记录。不要把上面的待做清单写成个人已经完成的工作。
