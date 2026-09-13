# v0.1 协作契约

Python package: `src/meeting_agent`。共享 Pydantic 契约在 `schemas.py`。

## 数据层（storage.py / retrieval.py）

`Store(path)` 每次操作用独立 SQLite 连接、外键/忙等待/WAL。JSON 返回值必须可序列化。

- `create_meeting(workspace_id, meeting: MeetingInput) -> dict`：不可变原文，生成 meeting_id，切分 Chunk。
- `get_meeting(workspace_id, meeting_id) -> dict` / `list_meetings(workspace_id) -> list[dict]`
- `get_chunks(workspace_id, meeting_id) -> list[Chunk]`
- `create_run(workspace_id, request: RunRequest) -> tuple[dict, bool]`，幂等键+输入摘要；相同 key 不同输入抛 Conflict；第二个 bool 表示 created。
- `get_run(workspace_id, run_id) -> dict` / `update_run(workspace_id, run_id, **fields)`，fields 允许 status/result/error；result 为 graph 输出 JSON。
- `append_event(workspace_id, run_id, event: str, data: dict) -> dict` / `list_events(workspace_id, run_id, after=0) -> list[dict]`
- `save_proposal(workspace_id, run_id, actions: list[dict]) -> dict`：内容哈希，重复调用不覆写不同内容。
- `get_proposal(workspace_id, run_id) -> dict | None`
- `decide_proposal(workspace_id, run_id, proposal_hash, decision) -> dict`：一致重试幂等，反转决定抛 Conflict。
- `execute_proposal(workspace_id, run_id, proposal_hash) -> list[dict]`：只执行已批准提案，原子创建本地 tasks；唯一键抵抗重放。
- `list_tasks(workspace_id) -> list[dict]`
- `NotFound` / `Conflict` / `Forbidden` 业务异常。

Retriever: `retrieve(chunks: list[Chunk], queries: list[str], *, top_k=6, max_chars=6000, strategy='bm25') -> list[Chunk]`。中文 ngram + 英文词 BM25，有明确低分拒答，无网络，作用域在数据库读取阶段锁定。`strategy='head'` 为同预算全文截断基线。

## 模型层（provider.py / config.py / prompts.py，根代理实现）

`ModelPort.complete(stage: str, payload: dict) -> tuple[dict, dict]`。
stage 为 `plan` 或 `draft`；plan payload 包含 question/mode；draft payload 包含 question/mode/evidence（Chunk.model_dump 列表）/errors（上轮校验错误）/previous_draft。返回通过对应 Plan / Draft schema 的 dict 与 usage dict（input_tokens/output_tokens/latency_ms/provider/model，fake 明示）。每次调用有 timeout、输出 token 限制；schema 错误允许一次格式修复，记录真实用量，网络错误有界重试且不回显敏感内容。

## 工作流（workflow.py / validation.py，独立代理实现）

`Workflow(store, model, checkpoint_path, *, max_context_chars=6000)`；`start(workspace_id, request: RunRequest) -> dict`；`get(workspace_id, run_id) -> dict`；`resume(workspace_id, run_id, approval: ApprovalRequest) -> dict`；`retry(workspace_id, run_id) -> dict`；`close()`。
返回 Store run dict 含 `run_id,status,result,error`；result 包含 draft/evidence/plan/usage/validation_errors/proposal_hash 等公共可序列化 graph 状态。

图：plan → retrieve → draft → validate →（最多一次重新 draft）→ proposal → approval interrupt → execute / rejected；qa 在 validate 通过后结束，无副作用；validation 持续失败以 needs_review 结束，永不进入审批。无检索结果也要明确 insufficient_evidence。

引用必须属于本次实际送入模型的 chunks，quote 必须原文子串。owner/due_date 必须出现在自己行动项的有效引用 quote 中；缺 owner 的行动项阻止执行并要求澄清。quote 校验不等于语义蕴含，显式暴露限制。qa 模式不得执行 actions。每个节点记录事件与用量；不记录密钥或模型隐藏推理。SQLite checkpoint 在新 Workflow 实例可恢复。

应用进程限制单 worker；Workflow 以进程文件锁保护多个实例的 graph 操作（可序列化整个 invoke，MVP 不宣称高并发）。检查点与业务库非单事务：业务节点用幂等重放补偿，完成状态可以从 checkpoint 修复。错误返回脱敏错误码，可 retry，不吞掉异常伪装成功。

## API / CLI（根代理）

FastAPI，同步路由在线程池运行；API key 在服务端映射 workspace，没配 key 时只有 local 工作区（仅 localhost 使用）。运行 /events 提供持久事件重放 SSE，明确不宣称 token streaming。CLI ingest/run/approve/retry/demo/eval/serve。离线 fake 只验证工程链路，真实 .env DeepSeek 使用合成样例做小规模 smoke，不读取/发送旧会议内容。
