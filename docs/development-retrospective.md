# 开发复盘：用真实证据讲判断与失败

日期：2026-09-10。这份记录描述本轮 AI 协作开发中实际观察到的过程；它不是用户过去的生产事故，也不能自动当成用户已经亲自完成的经历。面试前请亲自复现至少两个案例，并补上自己的判断。

## 1. 旧项目已经有审批，但并未覆盖所有 AI 写入

原本容易产生的概括是“已有 Todo 审批，因此 AI 写入已经受到控制”。审查源码发现，旧 `/agent/chat` 的确有持久审批；旧 `MeetingService.CreateMeeting` 却会先把模型抽取的 Todo 写入 SQLite，再保存会议 JSON。这是不同入口的行为不一致，以及跨存储部分失败的代码推导风险，本轮没有在旧项目运行复现事故。

选择：新导入入口只保存会议和 chunks；任务只从 `proposal → approval → execute` 创建。任务整批插入与提案执行标记在同一事务；中途失败保留 approved 状态供重试。没有为此引入分布式事务。

依据：[旧项目审查](prior-project-review.md)、`storage.py` 的 `execute_proposal`、`tests/test_storage.py` 的事务回滚和并发执行测试、`tests/test_api.py` 的导入/审批路径测试。

个人思考练习：如果未来接飞书，为什么同一 SQLite 事务仍不能解决“发送成功但响应丢失”？画出 commit、请求、响应和 checkpoint 的先后顺序，再提出 outbox 与对账方案。

## 2. 共享 schema 的自动 strip 会破坏证据位置

初版所有字符串继承 `str_strip_whitespace=True`。并行的数据层审查指出，这会修改原始 transcript 和 chunk.text，使原文首尾空白与字符偏移的约定不一致。

选择：在共享 schema 中给 transcript、Chunk.text 和 Citation.quote 使用 `ExactText`，保留字面内容；标题、问题等普通字段仍可规范化。另加 transcript 非空白、quote 有实质内容的约束。

这不是“让 AI 多注意一些”能长期保证的事。把业务不变量写入类型和测试，才能让多个模块继续协作而不反复争论。依据：`schemas.py`、`tests/test_retrieval.py` 的原文切片与偏移测试。

## 3. 检索命中率很好看，但不足以回答最终决定

固定 36 问合成诊断集中，head 截断的单次命中率为 80%，但所有必需证据齐全只有 18/30；6 个决定变更问题没有一个同时拿到前后证据。只看命中率会把“拿到旧建议”也算成功。

选择：同时报告 all-evidence hit rate，并把新旧决定设为两份必需证据。进一步检查裁剪后的真实文本，不能仅凭 chunk_id 命中算成功。BM25 失败题 `rag-03` 恰好返回了正确块 ID，但预算只留下该块前 48 字，答案在末尾，计分仍失败。

BM25 有答案 Recall@3 为 96.67%，但无答案检索仅拒绝 1/6。这个结果推翻了“非空检索就是证据充分”的假设。当前选择保留失败和公开限制，未为一个题目加特例、删除样例或声称解决幻觉。

依据：[评测报告](../reports/retrieval-eval.json)、[指标定义与逐例分析](evaluation.md)。下一步应冻结失败集、独立构造留出会议，比较 query、chunk、reranker 和语义充分性判断，不能直接把换向量库当作已证明的答案。

## 4. 真实模型内容通过了，provider 输出预算契约仍有错误

首轮 DeepSeek smoke 的三个内容断言都通过，但行动生成花了约 136.8 秒，有一次传输重试。draft 的已知输出用量为 4946 tokens，配置记录是 4096，并且 `unknown_usage=true` 表示失败请求还有未知用量。首轮完整结果保存在 [修复前报告](../reports/live-smoke-before-provider-fix.json)。

这不是充分证据去断言“DeepSeek 不遵守限制”或“模型推理一定太慢”。检查实际 LangChain 请求序列化发现，当前 `ChatOpenAI(max_tokens=...)` 会发送 `max_completion_tokens`；DeepSeek 官方接口描述的是 `max_tokens`。因此首先修复自己能证明的协议不匹配。

选择：明确使用 Chat Completions，在 `extra_body` 中传入 DeepSeek 的 `max_tokens` 字段，让 SDK 合并请求时保持它的名称。新增测试通过真实 LangChain + OpenAI SDK 的 HTTP 序列化，再由 `httpx.MockTransport` 截获实际 JSON，验证 endpoint、max_tokens、thinking、reasoning_effort 和 response_format。只 mock `ModelPort.complete` 无法发现这一类错误。

第一次修正字段后仍用 4096 配置，行动生成失败；该轮通用异常未保留具体类型，不能断言一定是截断，报告见 [4096 失败记录](../reports/live-smoke-budget-4096.json)。进一步检查 SDK 源码，发现 LengthFinishReasonError 可以在返回 AIMessage 前抛出，已知用量在异常的 completion 中；原通用捕获会漏掉这类已知用量。随后增加专门处理和回归测试，截断直接标为 `MODEL_OUTPUT_TRUNCATED`，不盲目重复同一额度。

最后把默认可配置额度调为 8192，三例复验通过。最终行动生成响应实际上少于 4096，因此不能用一次成功证明“增加额度解决了所有问题”；模型随机性和网络状态仍是混杂因素，首轮失败的具体类型也没有被追溯证实。

依据：`tests/test_provider.py::test_actual_langchain_http_payload_uses_deepseek_wire_contract`、`test_sdk_length_failure_preserves_billable_usage_without_blind_retry`、`provider.py`、[DeepSeek 请求契约](https://api-docs.deepseek.com/api/create-chat-completion/)、[最新复验报告](../reports/live-smoke.json)。这些实验属于协议与故障处理验收，不能用单次时延变化宣布性能优化收益。

可采用的个人叙述框架：我先对照配置与 usage 发现异常；没有立刻调 prompt 或归咎于 provider，而是检查请求报文，区分框架抽象和实际协议；之后补能穿透抽象层的测试，再用真实 API 验收。请先亲自读懂和复现实验，再用第一人称讲述。

## 5. 业务测试通过后，独立审查仍发现输入边界问题

独立审查使用合成输入复现了三个问题：非 ASCII API key 让字符串 `compare_digest` 抛 TypeError；超过 SQLite 64 位范围的事件游标抛 OverflowError；配置校验异常默认带原始输入，使错误日志可能包含配置凭据。

选择：认证使用 bytes 常量时间比较；query/header 游标统一限制为 `0..2**63-1`；Settings 使用 `hide_input_in_errors=True`，测试异常字符串不会出现合成密钥。真实 `.env` 未被输出或修改。

依据：`tests/test_api.py` 中非法 key 和游标测试、`tests/test_provider.py` 中配置错误脱敏测试。审查同时验证客户端不能用额外字段修改批准内容，跨工作区审批/重试被拒绝。它没有做公网部署攻防，因此不能包装成完整安全审计。

个人思考练习：这里为何不能仅用“key 不相等”和“小整数游标”的 happy path 测试？解释 Pydantic 的 SecretStr、repr=False 与异常输入展示为什么是不同边界。

## 6. 引用来源有效，并不表示结论正确

项目明确保留“真实引用但错误归属/否定”的反例。validator 能证明 quote 来自本轮原文，也能发现不存在的 chunk 与虚构日期；它不能证明主谓关系、撤销、反讽或指代。再加一个模型审核也不能自动变成确定性保证。

选择：将限制放进返回结果和面试叙述，行动必须人工审批；给后续语义评测单独定义指标，避免把字面检查包装成事实正确性。依据：`validation.py` 和 `tests/test_validation.py` 中的语义边界反例。

## 把协作成果变成个人经验

从上述案例选一个，先自己预判原行为，再运行测试/修改输入，最后不看文档解释根因和修复。保留自己的实验记录、输出与一次小修改。这比背诵技术名词或把 AI 的全部产出说成独立完成更经得起追问。[个人实验模板](interview-playbook.md) 留给用户填写。
