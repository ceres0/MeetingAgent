# 运行与恢复手册

本地 BGE-M3/Qdrant 的启动、索引构建、策略切换与故障恢复见 [混合检索指南](hybrid-retrieval.md)。

## 启动与目录

从仓库根目录执行 `uv sync --frozen`，之后使用 `uv run meeting-agent --help`。默认读当前目录 `.env`，运行数据存 `runtime/business.db` 与 `runtime/checkpoints.db`。必须一起保留这两个数据库及相邻锁文件所在目录；不要在服务运行中手工只复制某个 `.db` 忽略 WAL。离线 demo 独立使用 `runtime/demo/`。源码和报告均不包含真实密钥。

`uv run meeting-agent serve --fake` 在 127.0.0.1:8000 启动。真实调用去掉 `--fake`。默认 HTTP 路由同步完成到终态/审批处才返回，较长请求可占用连接；CLI 不会后台继续运行。

默认只有本机 local 工作区；非本机来源拒绝访问数据。外网监听需设置 `AGENT_API_TOKENS` 为工作区到独立长随机 token 的 JSON 映射，客户端用 `X-API-Key`，再执行 `serve --host 0.0.0.0`。CLI 禁用代理头推断；若自行放到代理后面，配置认证、TLS、限流与请求超时，不依赖 local 模式承担代理信任。这仍是单机个人项目，并未验收公网生产部署。

`AGENT_MAX_CONTEXT_CHARS` 控制证据文本字符预算，不包含 JSON 元数据和 schema 开销；`AGENT_MAX_OUTPUT_TOKENS` 默认 8192，控制 provider 输出额度；`AGENT_LLM_TIMEOUT_SECONDS` 是单次请求超时配置，不是整条 run 的硬时限。thinking 模式会使用更多输出额度，调整必须用真实 smoke 复核。`DEEPSEEK_REASONING_EFFORT` 仅 thinking enabled 时传入。

## 接口

交互契约位于 `/docs` 和 `/openapi.json`。

| 接口 | 行为 |
| --- | --- |
| POST `/v1/meetings` | 输入 title、transcript，可选 meeting_date（缺失为 null）；不可变保存与切分，不调用 LLM |
| GET `/v1/meetings`、`/{id}`、`/{id}/chunks` | 读取会议列表、原文及位置证据 |
| POST `/v1/runs` | 输入 meeting_id、question、mode=qa/actions、idempotency_key；同步执行 |
| GET `/v1/runs/{id}` | 读取状态；必要时以 checkpoint 对齐业务状态展示 |
| POST `/v1/runs/{id}/approval` | proposal_hash + decision=approve/reject；不接受修改后的行动 |
| POST `/v1/runs/{id}/retry` | 在同一 run 的 checkpoint 继续可重试流程 |
| GET `/v1/runs/{id}/events` | `after` 或 `Last-Event-ID` 游标，仅回放已持久事件后结束 |
| GET `/v1/tasks` | 返回当前工作区已经批准创建的本地任务 |

输入无效 422（不回显输入正文），请求体超过 1MB 返回 413；key 无效 401；其他工作区对象 404；幂等/提案/决定冲突 409。工作流执行失败通过 HTTP 成功返回一份 `status=failed` 的 run 记录，调用方必须检查状态，不能只检查 HTTP 200。

请求体上限在 JSON 解码前计真实接收字节；另外 transcript 最多 200,000 字符，question 最多 2,000 字符。输入正文和 API key 不作为事件字段。

## 状态与下一步

| 状态 | 含义 | 下一步 |
| --- | --- | --- |
| pending / running | 已建 run 或流程未结束 | 正常请求等待返回；进程中断后 `retry` |
| awaiting_approval | 有内容固定且已通过规则验证的提案 | 阅读 draft/evidence/limitations，再批准或拒绝 |
| completed | 问答结束，或批准的任务已写入 | 查看回答与 tasks；重复请求复用结果 |
| rejected | 提案被明确拒绝 | 不会写任务；不能对同一提案反转决定 |
| needs_review | 一次内容修复后仍不合法 | 阅读 validation_errors，补充原文/负责人后建立新 run |
| insufficient_evidence | 没有足够支持事实的证据 | 补充资料或调整问题；不得强迫模型凑答案 |
| failed | 模型/节点执行失败，保留 checkpoint | 解决 provider/存储问题后用相同 provider 配置 `retry` |

同 idempotency_key 同输入返回旧 run；相同 key 修改问题/会议/模式报冲突。请求未返回时也应该重用原 key，以免建立另一条独立执行。

## 恢复保证的范围

模型调用、节点事件可能重复。事件是审计日志，语义为至少一次；token usage 汇总已拿到响应的用量。调用成功但事件尚未写入就崩溃的窗口仍无法精确计算费用，供应商账单才是最终依据。

失败调用的 `model.usage` 事件包含允许列出的 `error_code`。draft/review 明确截断时会在同额度下尝试一次非思考、精简 JSON 恢复并累计两次用量；plan 不做该恢复。最终 `MODEL_OUTPUT_TRUNCATED` 表示仍因长度失败，可调整任务范围后同 run retry。`MODEL_SCHEMA_INVALID` 表示一次格式修复后仍不合法；`PROVIDER_TRANSIENT_ERROR` 已用尽临时错误重试；`PROVIDER_REQUEST_REJECTED` 应检查端点、凭据或配置；`PROVIDER_CLIENT_ERROR` 是未分类客户端错误，不能据此猜测远端是否计费。详见 [长会议修复](long-meeting-fix.md)。

长会议和多维解释会进入额外的覆盖检查。结构与覆盖检查共享一次内容修复；`draft_history` 保留已返回的候选及检查结果，`retrieval_diagnostics` 记录查询和原文窗口选择。派生窗口可能合并连续存储块，使用运行结果中的 evidence 和偏移查证，不应假设窗口 ID 一定对应 `/chunks` 的单条原块。

批准决定先落业务数据库，再恢复 graph。task 批量写入与执行标记同事务；commit 后 checkpoint 失败，重试读取原任务。最终 checkpoint 成功但业务 run 展示状态落后时，`get` 可以对齐。

这些保证针对同一台机器同一个数据目录的本地 SQLite 任务，不等于外部 API exactly-once。接入飞书/远程任务前应引入 outbox、远端幂等键与不确定结果对账，不能直接在 interrupt 前发送。当前没有外部发送实现。

checkpoint 数据结构随应用版本变化。没有实现旧 checkpoint 的在线 schema 迁移；升级依赖或状态字段前应使用备份副本运行恢复测试。只恢复业务库、丢失 checkpoint 的情形没有完整自动重建流程。

## 下一步以什么为依据

1. 先冻结检索失败集和独立留出集，再比较 embedding/hybrid/reranker，尤其测试指代和术语改写；不要因评测失败修改 gold。
2. 真正并发需求出现后，拆出作业执行、按 run 调度和锁，改 Postgres checkpoint/业务库；给队列重试与远程副作用单独设计一致性。
3. 有真实会话产品需求后，分开存证据与对话记忆；不要把过时的摘要当作最新会议事实。
4. 长时间运行或外部部署前补限流、审计权限、作业取消、备份和迁移、数据删除策略。当前没有这些生产能力。
