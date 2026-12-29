# 运行与恢复手册

浏览器工作台、任务跟进、项目共享和飞书配置见 [工作台指南](product-workbench.md)。本地 BGE-M3/Qdrant 的启动、索引构建、策略切换与故障恢复见 [混合检索指南](hybrid-retrieval.md)。

## 启动与目录

从仓库根目录执行 `uv sync --frozen`，之后使用 `uv run meeting-agent --help`。默认读当前目录 `.env`，运行数据存 `runtime/business.db` 与 `runtime/checkpoints.db`。必须一起保留这两个数据库及相邻锁文件所在目录；不要在服务运行中手工只复制某个 `.db` 忽略 WAL。离线 demo 独立使用 `runtime/demo/`。源码和报告均不包含真实密钥。

`uv run meeting-agent serve --offline` 在 127.0.0.1:8000 启动单进程服务。此模式用规则模型和 BM25，关闭工作台云网关和飞书投递。与 `--fake` 同用时以 `--offline` 为准。旧 `--fake` 单独使用时只替换生成模型，若环境已配置网关或飞书，确认操作仍会发出外部请求。

真实调用需配置 `HARNESS_PROVIDER=deepseek`、`mimo` 或 `openai-codex` 并去掉这两个离线相关选项。未配置 provider 时默认 `mimo`，需要 `MIMO_API_KEY`。旧 `POST /v1/runs` 仍同步执行，较长请求可占用连接。CLI 不会后台继续运行。浏览器使用 `/v1/product` 的分析作业接口，返回 202 后在当前服务的单线程队列执行。服务重启后已持久化的运行中作业标为 `interrupted`，由用户显式重试。

浏览器访问 `http://127.0.0.1:8000/` 打开本地会议工作台；`/docs` 继续提供交互 API 文档，健康检查为 `/health`。静态文件随服务从 `/web` 提供，无需单独构建前端；`/share/{token}` 为只读共享页。升级后请重启旧服务以加载新路由，图标请求仍返回 204。

默认只有本机 local 工作区；非本机来源拒绝访问数据。外网监听需设置 `AGENT_API_TOKENS` 为工作区到独立长随机 token 的 JSON 映射，客户端用 `X-API-Key`，再执行 `serve --host 0.0.0.0`。CLI 禁用代理头推断；若自行放到代理后面，配置认证、TLS、限流与请求超时，不依赖 local 模式承担代理信任。工作台“连接设置”把密钥保存在当前浏览器会话。同一工作区密钥代表服务主体，可编辑该工作区数据；项目成员目录不是登录账号，也不限制成员的编辑权限。只读共享链接提供另一条有期限、可撤销的访问路径，包含已确认任务及其引用片段。项目仍未验收公网生产部署。

`AGENT_MAX_CONTEXT_CHARS` 控制证据文本字符预算，不包含 JSON 元数据和 schema 开销；`AGENT_LLM_TIMEOUT_SECONDS` 是单次调用超时配置，不是整条 run 的硬时限。`AGENT_MAX_OUTPUT_TOKENS` 默认 8192，控制 DeepSeek/MiMo 输出额度；当前 Codex SDK 没有对应的单 turn token 上限参数。DeepSeek/MiMo thinking 模式会使用更多输出额度，调整必须用真实 smoke 复核；`DEEPSEEK_REASONING_EFFORT` 仅 DeepSeek thinking enabled 时传入，不用于 MiMo。

## 模型 provider 配置

CLI、API 和真实模型评测统一通过 `HARNESS_PROVIDER` 选择模型。配置来自进程环境和当前目录的 `.env`，进程环境优先。`fake` 为离线规则模型；`deepseek` 沿用原有 `DEEPSEEK_*` 配置；`mimo` 使用 `MIMO_*` 配置连接 OpenAI 兼容接口；`openai-codex` 使用官方 Python `openai-codex` SDK。未知 provider 会在配置校验时失败，不会静默回退到另一供应商。

MiMo 使用现有依赖，不需要 extra。在本地 `.env` 中设置 `MIMO_API_KEY`，再执行：

```bash
HARNESS_PROVIDER=mimo uv run meeting-agent serve
HARNESS_PROVIDER=mimo uv run meeting-agent run MEETING_ID '最终确定了什么？'
HARNESS_PROVIDER=mimo uv run python scripts/live_smoke.py --output runtime/mimo-smoke.json
```

| 配置 | MiMo 行为 |
| --- | --- |
| `MIMO_API_KEY` | 必填，使用 MiMo 控制台提供的 key |
| `MIMO_BASE_URL` | 默认 `https://api.xiaomimimo.com/v1`，连接按量计费实时 API |
| `MIMO_MODEL` | 默认 `mimo-v2.6-pro`，可改为账号可用且支持 JSON mode 的模型 |
| `MIMO_THINKING` | 本项目默认 `disabled`，可设为 `enabled` |

Token Plan 使用专用 key 和端点，需将 `MIMO_API_KEY` 与 `MIMO_BASE_URL` 一起替换为控制台提供的值，见 [MiMo 官方接入说明](https://mimo.mi.com/docs/en-US/quick-start/summary/first-api-call)。MiMo 使用 `max_completion_tokens` 和 `thinking.type` 参数，以及 `response_format={"type":"json_object"}`；JSON mode 不保证业务字段正确，仍由共用的 Pydantic、证据和审核锚点校验处理，见 [MiMo 结构化输出文档](https://mimo.mi.com/docs/en-US/quick-start/usage-guide/text-generation/structured-output)。出现认证或端点拒绝时，先检查 key 与端点是否属于同一种服务；运行 smoke 会调用真实模型并消耗额度。

MiMo 的输出额度包含思考与最终回答。启用 `MIMO_THINKING` 后需为两者预留额度，参见 [MiMo 深度思考说明](https://mimo.mi.com/docs/en-US/quick-start/usage-guide/text-generation/deep-thinking)。

```bash
# Codex 是可选依赖；SDK 包含固定版本的本地 Codex 运行时
uv sync --frozen --extra codex

HARNESS_PROVIDER=openai-codex uv run --extra codex meeting-agent serve
HARNESS_PROVIDER=openai-codex uv run --extra codex meeting-agent run MEETING_ID '最终确定了什么？'
HARNESS_PROVIDER=openai-codex uv run --extra codex meeting-agent retry RUN_ID
```

使用 Codex 的命令始终带 `uv run --extra codex`，以免 uv 按默认依赖重新同步时移除可选 SDK。可在 `.env` 中设置 `HARNESS_PROVIDER=openai-codex`，之后不必重复命令前缀。`--fake` 仍只覆盖本次命令。

| 配置 | Codex 行为 |
| --- | --- |
| `CODEX_MODEL` | 默认 `gpt-6-luna`；显式设为空字符串时使用 SDK/账号默认模型 |
| `CODEX_API_KEY` | 可选；未设置时读取 `OPENAI_API_KEY`，两者都未设置时使用已有 Codex 登录 |
| `OPENAI_BASE_URL` | 可选 API 端点，默认交给 SDK；不允许在 URL 中放凭据或查询参数 |
| `CODEX_REASONING_EFFORT` | 可选 `minimal`、`low`、`medium`、`high`、`xhigh`，实际支持范围由模型决定 |
| `CODEX_PATH` | 可选 Codex 可执行文件绝对路径；默认使用 SDK 自带运行时 |

服务使用运行进程所属用户的 Codex 登录状态。未登录时先完成 Codex 登录，或在本地环境中提供上述 API key；不要把 key 写进命令示例、报告或版本库。Python SDK 不需要 Node/npm，官方安装与运行方式见 [OpenAI Codex SDK 文档](https://developers.openai.com/codex/sdk/)。

显式 API key 通过 SDK 的临时凭据存储登录，仅供当前子进程使用，不覆盖已有登录。若受管理配置不允许临时凭据存储，返回 `CODEX_AUTH_CONFIGURATION_ERROR`；需调整部署配置或改用已有 Codex 登录。Codex 的 `usage.requests` 统计 SDK 调用次数，运行时内部的 HTTP 重试不逐次计入。成对评测比较要求显式设置 `CODEX_MODEL` 和 `CODEX_REASONING_EFFORT`，避免继承的本机默认配置变化影响结论。

Codex 的每次模型调用启动独立 app-server，在空临时目录中创建独立临时 thread，禁用可配置的 shell、联网搜索、继承的 MCP 服务及应用/插件等工具来源，并以只读沙箱和拒绝审批限制残余工具；不保证模型工具列表为空。规划、草稿、审核及修复均由本项目控制，不复用其他会议或工作区的对话。共用的结构化处理仍负责 Pydantic 校验、证据 ID 回填、审核锚点和内容修复额度；审批与任务写入仍在本地工作流中完成。切换 provider 时创建新的评测轮次；恢复已有 run 时使用该 run 原有 provider 配置。

启动时报缺少 SDK 时执行上述 `uv sync --frozen --extra codex`；`CODEX_RUNTIME_UNAVAILABLE` 时检查 SDK 安装或 `CODEX_PATH`。认证、模型不可用或端点拒绝时检查运行服务的用户、凭据、`CODEX_MODEL` 和 `OPENAI_BASE_URL`。`PROVIDER_TIMEOUT` 表示调用超时；`PROVIDER_TURN_FAILED` 表示 Codex turn 未完成，`MODEL_EMPTY_RESPONSE` 表示没有最终回答。缺失的 token usage 标为未知，不能按 0 token 解释。

## 接口

交互契约位于 `/docs` 和 `/openapi.json`。下表为原有工作流接口；新增项目、后台作业、任务更新、共享及飞书接口见 [工作台接口表](product-workbench.md#接口)。`GET /v1/tasks` 保留原始批准记录；要查看后续进度及历史，请使用 `GET /v1/product/tasks`。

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
| awaiting_approval | 有内容固定且已通过规则验证的提案 | 阅读当前 proposal 及其原文依据和限制，再批准或拒绝；人工编辑后不要沿用旧 draft |
| completed | 问答结束，或批准的任务已写入 | 查看回答与 tasks；重复请求复用结果 |
| rejected | 提案被明确拒绝 | 不会写任务；不能对同一提案反转决定 |
| needs_review | 需要人工核对，或修复后仍有阻塞项 | 若存在 `can_edit_proposal=true` 的版本化提案，在工作台补负责人或取消选择并保存新版本，再独立批准；无提案的语义/来源失败仍需检查原文或调整请求 |
| insufficient_evidence | 没有足够支持事实的证据 | 补充资料或调整问题；不得强迫模型凑答案 |
| failed | 模型/节点执行失败，保留 checkpoint | 解决 provider/存储问题后用相同 provider 配置 `retry` |

同 idempotency_key 同输入返回旧 run；相同 key 修改问题/会议/模式报冲突。请求未返回时也应该重用原 key，以免建立另一条独立执行。

## 恢复保证的范围

模型调用、节点事件可能重复。事件是审计日志，语义为至少一次；token usage 汇总已拿到响应的用量。调用成功但事件尚未写入就崩溃的窗口仍无法精确计算费用，供应商账单才是最终依据。

失败调用的 `model.usage` 事件包含允许列出的 `error_code`。DeepSeek/MiMo 的 draft/review 明确截断时会在同额度下尝试一次非思考、精简 JSON 恢复并累计两次用量；plan 不做该恢复，Codex 不使用这项策略。最终 `MODEL_OUTPUT_TRUNCATED` 表示仍因长度失败，可调整任务范围后同 run retry。`MODEL_SCHEMA_INVALID` 表示一次格式修复后仍不合法；`PROVIDER_TRANSIENT_ERROR` 已用尽临时错误重试；`PROVIDER_REQUEST_REJECTED` 应检查端点、凭据或配置；`PROVIDER_CLIENT_ERROR` 是未分类客户端错误，不能据此猜测远端是否计费。详见 [长会议修复](long-meeting-fix.md)。

长会议和多维解释会进入额外的覆盖检查。结构与覆盖检查共享一次内容修复；`draft_history` 保留已返回的候选及检查结果，`retrieval_diagnostics` 记录查询和原文窗口选择。派生窗口可能合并连续存储块，使用运行结果中的 evidence 和偏移查证，不应假设窗口 ID 一定对应 `/chunks` 的单条原块。

批准决定先落业务数据库，再恢复 graph。task 批量写入与执行标记同事务；commit 后 checkpoint 失败，重试读取原任务。最终 checkpoint 成功但业务 run 展示状态落后时，`get` 可以对齐。

这些保证针对同一台机器同一个数据目录的本地 SQLite 任务，不等于外部 API exactly-once。新增飞书交付在用户确认预览后保存冻结内容、状态和回执，再调用远端。`failed` 的明确失败可重新预览后重试；`unknown` 只允许按用户提供的远端任务 GUID 发起 GET 核对，不再次 POST 创建。成功后仅复用回执，不自动同步后续任务变更。配置、权限和排障见 [飞书交付](product-workbench.md#飞书任务交付)；真实飞书租户联调尚未执行。

checkpoint 数据结构随应用版本变化。没有实现旧 checkpoint 的在线 schema 迁移；升级依赖或状态字段前应使用备份副本运行恢复测试。只恢复业务库、丢失 checkpoint 的情形没有完整自动重建流程。

## 下一步以什么为依据

1. 先冻结检索失败集和独立留出集，再比较 embedding/hybrid/reranker，尤其测试指代和术语改写；不要因评测失败修改 gold。
2. 现有作业队列只服务当前单 worker 进程。真正并发需求出现后，再拆出独立作业执行、按 run 调度和锁，评估 Postgres checkpoint/业务库，并重新验证远程副作用一致性。
3. 有真实会话产品需求后，分开存证据与对话记忆；不要把过时的摘要当作最新会议事实。
4. 长时间运行或外部部署前补生产级限流、个人身份与角色权限、作业取消、持续备份和迁移、数据删除策略。现有本地审计及手工恢复流程不等于这些生产能力。
