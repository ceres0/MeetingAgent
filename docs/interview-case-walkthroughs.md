# 面试 Case 实录：问题怎样表现、改在哪里、输出如何变化

配合 [STAR 主稿](interview-star-evaluation-iterations.md) 使用。本稿提供可以被追问的实现细节；每个 Case 都对应实际运行记录。

阅读约定：问题和代码块中的输出取自归档，JSON 只重新排版并保留注明的字段；中文解释是复盘。不同轮次是独立重跑，同轮 `draft_history` 的两次草稿才表示一次运行内的修复。节点顺序来自 `node.completed` 事件；`approval` 暂停时没有完成事件，待审批状态由结果确认。运行中的简短审核理由属于可观测输出，不是隐藏思维链。

原始字段与 Trace 的集中入口：[5 个 Case × 4 轮证据摘取](../data/local/evaluation-staging/interview-case-evidence.json)。每轮保留原报告路径、hash 与 Case 的 JSON 位置；原报告和不可覆盖归档没有修改。

本次进一步补充了每个 Case 的**原设计 → 失效路径 → 针对性改造 → 保证边界**。其中“代码事实”说明接口允许什么、校验检查什么；“Trace 事实”说明这次实际发生了什么；“机制分析”解释两者如何连接。没有读取模型内部推理，也没有做每条改动的独立消融，因此不把结构性分析包装成对模型心理或单一收益来源的证明。

## 先抓住原设计中的五个缺口

| 问题 | 原设计能保证的部分 | 尚未保证的部分 | 对应改造 |
|---|---|---|---|
| 引文在修复时损坏 | 最后能检测到引用不是连续原文 | 正确的引用仍随整稿重新生成，业务内容修改可能同时改坏证据 | 模型只选 ID，程序掌管原文字段 |
| 指代不明却直接回答 | 有引用、有相关内容、JSON 合法 | 有相关证据不代表用户对象已确定；澄清没有独立交付结构 | 显式答复类型、澄清字段和相应校验，再用语义审核检查类型选择 |
| 午餐纠正被忽略 | 各段引文确实存在，各话题均被提及 | 对过去某句发言的真实转述，不等于正确回答最终安排 | 明确同一事项的纠正判别，并审核正文与不确定项的整体一致性 |
| 一个目标拆成多个任务 | 每项负责人、日期、引用都合法 | 单项字段合法不能决定整份答案的任务粒度 | 按用户交付目标划分任务，生成和审核共同检查 |
| 审核器误批评 | 问题类型合法、行动索引存在 | 索引存在不代表被批评的那句话真的属于该行动 | 对审核意见增加实际输出/用户问题锚点，验证其来源后再接入反馈 |

面试时应说明旧保护为什么仍有价值：引用校验确实挡住了坏引文，审批确实阻止了未经确认的执行。改进是在这些保护之前减少可避免的错误，或补上其不负责的语义检查，不能将所有未通过都解释成“校验器设计错了”。

## 先回答“到底改了哪一层”

| 环节 | R1：类型与引用 | R2：一致性 | R3：审核文本锚点 |
|---|---|---|---|
| 提示词 | 四种答复类型；只选证据 ID；约束类型修复 | 增加口语纠正、跨字段一致性、数字限定、任务粒度与类比规则 | 恢复聚焦类型的生成指令；审核须定位实际文本；明确无用户历史 |
| 模型输入与输出 schema | `ResponseInfo`、`ModelDraft`、`evidence_ids`；保留原 Draft 的兼容结构 | `ReviewIssue` 的代码、说明、声明/行动索引 | `AnchoredReviewIssue` 的答复锚点与用户要求锚点 |
| 确定性代码 | `build_evidence_units` 切连续原文；`resolve_model_draft` 回填引用、拒绝非法 ID | 解析并校验 issue/索引，将具体问题传回修复 | `validate_review_anchors` 校验锚点来源及索引；不接收没有有效问题的否决 |
| 工作流和模型调用 | 让草稿、历史记录、校验与结果携带答复类型 | 将问题接入已有的一次内容修复额度并记录 Trace | 原生路径所有有证据回复均审核；传入“无历史”上下文；补充脱敏 schema 诊断 |
| 检索与工具 | 三轮都保持 BM25 默认、相同预算；没有增加外部工具、reranker 或更换 embedding | 检索源码保持不变 | 检索源码保持不变；内容修复返回 `draft`，不重新检索 |
| 审批和执行 | 行动仍是待审批提案 | 没有调用邮件工具或实际发送通知 | 没有允许模型批准任务；执行数据库逻辑未改 |

模型仍通过已有的 `plan / draft / review` 阶段返回 JSON；`retrieve` 和业务节点由图执行。`evidence_ids` 是输出字段，不是新注册的外部工具；审核意见增加后可能多调用一次草稿和审核，也不等于扩充工具数量。归档运行前检查是另一项配套工程，不是 R3 质量收益的来源。

已比较冻结文件：`retrieval.py`、`hybrid_retrieval.py`、`embeddings.py`、`vector_index.py`、`storage.py` 以及 `PLAN_PROMPT` 在 R0～R3 未变。每次规划产生的查询仍可能不同，因此某些 Case 的召回片段会变化；这不是固定所有上下文的单因素实验。[源码层次核对](../data/local/evaluation-staging/interview-layer-differences.json)

## Case A · R1：内容修复时把引文改坏，导致行动无法交付

Case：`aq-v1-ami-TS3004a-02`，对比 R0 → R1。

**用户问题原文**

```text
Draft only the Marketing Expert's user-requirements task for the next meeting. Use the named role as owner and include devices and market needs; leave the calendar due date empty because a relative interval is not a calendar date.
```

含义：只起草 Marketing Expert 的下一次会议用户需求任务，覆盖设备与市场需求；负责人用角色名，没有日历日期则留空。

**S/T：问题具体如何出现。** R0 首稿的引用校验通过，但覆盖审核要求补充设备与市场需求，触发了一次内容修复。修复稿的任务大意仍合理，却把原文中的口语行删除，还出现时间戳不一致；它不再是连续原文，最终在校验处停止。错误不是用户要求执行任务被拒绝，而是任务草稿尚不满足交付条件。

**送入该次运行的真实原文节选**

```text
[00:14:22] Marketing Expert: Um if we uh control the V_C_R_ and the D_V_D_ player player with it uh it has to be clear,
[00:14:34] Marketing Expert: because uh kids and uh elderly are gonna use it,
[00:14:39] Marketing Expert: so uh
[00:14:39] Marketing Expert: it's not only for the uh technical persons.
```

**R0 修复稿 actions[0].citations[2].quote 原值**

```text
[00:14:22] Marketing Expert: Um if we uh control the V_C_R_ and the D_V_D_ player player with it uh it has to be clear,
[00:14:34] Marketing Expert: because uh kids and uh elderly are gonna use it,
[00:14:39] Marketing Expert: it's not only for the uh technical persons.
```

可以直接指出差异：模型删掉了中间一行 `so uh`，将不连续的两段内容合并为一条引用。语义相近仍不满足逐字连续引用契约。

**R0 最终错误与状态**

```json
{
  "validation_errors": [
    "actions[0].citations[0].quote_not_verbatim",
    "actions[0].citations[2].quote_not_verbatim",
    "actions[0].citations[4].quote_not_verbatim"
  ],
  "status": "needs_review"
}
```

**R1 独立重跑的行动字段节选**

```json
{
  "actions": [
    {
      "title": "Marketing Expert to prepare the user-requirements task for the next meeting, covering devices (universal remote, TV, VCR, DVD player) and market needs (market norms, buttons, user needs).",
      "owner": "Marketing Expert",
      "due_date": null
    }
  ],
  "validation_errors": [],
  "status": "awaiting_approval"
}
```

**R1 actions[0].citations[4].quote 的连续节选：原口语行与时间戳保留**

```text
[00:14:34] Marketing Expert: because uh kids and uh elderly are gonna use it,
[00:14:39] Marketing Expert: so uh
[00:14:39] Marketing Expert: it's not only for the uh technical persons.
[00:14:46] Marketing Expert: Um I think it must be a very good control,
```

**原设计为什么允许这种错误发生。** R0 已经在 Prompt 中要求连续引用，生成后的校验也确实检查 `quote in chunk_text`。但模型侧的 `Citation.quote` 仍是一个待生成字符串；`ExactText` 只避免解析时自动去掉空白，并不会替模型从原文复制。这意味着“应当逐字复制”是一条模型指令，直到生成结束才用程序发现是否违反。

更具体的耦合发生在修复边上：任务标题、负责人和引文都属于同一份 `Draft`；覆盖不足和引用错误都会返回同一个 `draft` 节点，传入 `previous_draft` 与错误，重新产出整份结果。旧流程没有只修改标题的字段补丁，也没有冻结首稿中已合法的 citations。因此，只要求补充设备范围，也会让已正确的原文字段重新经过生成。

本题的链条有直接 Trace 支持：**首稿引用合法 → 覆盖审核要求补内容 → 整稿重写 → 引文删行/时间戳变化 → 逐字校验拒绝**。覆盖修复和引用修复共用一次内容修复额度；当第二稿出现新引用错误时，额度已用完，流程按设计保守停止。修复稿还发生了截断恢复，但这不足以证明模型“为了压缩才删掉口语”，内部原因不能从日志确定。

**A：为什么这样改造。** 引文内容在检索完成后已经确定，适合交给程序保存。R1 在 `draft` 内先构建保留位置的证据单元；Prompt 要求只选本轮 ID，模型 schema 从自由生成 `citations` 改为 `evidence_ids`。Provider 解析后，代码用 ID 注册表回填原文，未知、重复、跨范围 ID 直接报错。业务文字可以继续重写，已选原文由程序取出，减少整稿修复误改证据的机会。

这改变了成功结果的生成方式：**内容字段由模型生成，引用字符串由本轮注册表确定**。模型仍可能输出非法 ID，但它不会被成功解析为一个合法引用；有效 ID 也可能选错语义对象，所以来源准确和语义支持仍要分别检查。增加“必须逐字”提示或重试次数，都不能移除自由生成引用这个薄弱点；放宽为模糊匹配则会改变可追溯性标准，因此保留原逐字校验。

旧实现依据：[Citation 字符串字段](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r0-calibrated-bm25-12/revisions/0001/source/schemas.py:41)、[事后引用检查](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r0-calibrated-bm25-12/revisions/0001/source/validation.py:51)、[整稿修复输入](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r0-calibrated-bm25-12/revisions/0001/source/workflow.py:221)。

R1 还保存了 `citation_selection.actions[0]` 中的 5 个证据 ID 和解析后的引用。这里能核对的是已解析记录；没有将它冒充未保存的完整模型原始响应。

| 轮次 | 实际完成的节点顺序 | 内容修复 | API 请求 | 最终状态 |
|---|---|---:|---:|---|
| R0 | plan → retrieve → draft → validate → review → draft → validate | 1 | 5 | `needs_review` |
| R1 | plan → retrieve → draft → validate → review → validate → proposal | 0 | 3 | `awaiting_approval` |

**R：观察到的效果。** R1 只生成一次草稿，通过审核后进入待审批，API 请求由 5 次降到 3 次；没有执行行动。R0 这次运行共 5 次请求，其中修复 draft 因输出截断额外重试一次；`schema_retries=0`，并非格式修复。两轮实际检索片段也不同，因此能证明整体版本和引用机制改善，不能声称做过证据 ID 的独立消融。

**面试可讲：**“最具体的一次失败，是模型修正文案时顺手删掉了引用中的口语行，导致行动卡在引用校验。我把逐字复制从生成任务改成了程序取原文，模型只负责选择证据 ID。校验标准保留，任务从待复核变成待审批。”

实现落点：[R1 类型与 ID 提示词](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r1-response-evidence-bm25/revisions/0001/source/prompts.py:47)；[证据单元构建](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r1-response-evidence-bm25/revisions/0001/source/evidence_units.py:61)；[引用解析](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r1-response-evidence-bm25/revisions/0001/source/evidence_units.py:156)；[答复与模型 schema](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r1-response-evidence-bm25/revisions/0001/source/schemas.py:85)。

## Case B · R1：回答了相关内容，却没有解决用户指代

Case：`aq-v1-vcsum-214563405-03`，对比 R0 → R1。

**用户问题原文**

```text
刚才说的那个效率具体怎么提升？
```

**R0 answer[0].text 原值**

```text
这里说的效率不是单一指标，而是被拆成会议的效率、研发的效率、决策的效率，目标是最终出成果。
```

**S/T：** 原文同时包含会议效率、研发效率和决策效率。旧输出继续展开多个方面的建议，却没有确认用户说的是哪一种；流程返回 `completed`，并不代表澄清任务已完成。R0 的普通覆盖审核也认为它完整。要修的是答复意图和交付方式，不是再找一条包含“效率”的证据。

**R1 response 原值与空答案数组**

```json
{
  "response": {
    "clarification_options": [
      "会议的效率",
      "研发的效率",
      "决策的效率",
      "敏捷要提升的整体效率"
    ],
    "clarification_question": "您指的“那个效率”是会议效率、研发效率、决策效率，还是敏捷要提升的整体效率？",
    "kind": "clarify",
    "missing_information": [
      "前文“那个效率”缺少唯一指代，无法确定具体对应哪一项效率指标"
    ]
  },
  "answer": []
}
```

**原设计的缺口不是“不能写问句”，而是无法独立表达澄清。** R0 的 `Draft` 只有 `answer / actions / uncertainties / insufficient_evidence`。当答案和行动都为空、`insufficient_evidence=false` 时，校验必定返回 `draft.empty_without_abstention`。因此，“会议里有资料，但用户没有明确问哪一个对象”缺少准确的机器表达；把问句放进 uncertainties 并标成资料不足，或者放进要求引文的 Claim，都不能形成单独可验证的澄清交付。

语义层还发生了一个替代：原问题需要先确定“那个”指向什么，模型却回答“资料里有哪些效率以及怎么改善”。R0 的 plan 已列出“此前提到的效率所指的对象或环节”，但审核把列举三类效率和相关建议当成了完成覆盖。这说明不是拆分维度里完全没有指代问题，而是生成和验收没有把它落实为“对象不能唯一确认时应追问”的输出条件。

**A：为什么要同时改 Prompt、schema 和校验。** Prompt 说明何时应澄清；`ResponseInfo` 提供 `clarify` 与具体问题；`ModelDraft` 禁止澄清同时输出未经确认的事实或行动；校验器允许合法澄清的答案数组为空。只加 Prompt，正确问句仍可能撞上旧的空结果规则；只加字段，没有类型选择规则，模型仍可能选择普通回答。工作流继续用 `completed` 表示本次运行结束，用 `response.kind` 表示交付的是澄清。

还保留了格式修复的类型限制：一次模型调用中的 schema 修复应修字段，不能通过翻转拒答/澄清类型绕过错误。R1 本例没有发生格式重试，所以类型锁只是已实现的保障。它也不意味着新增了会话 Memory 或自动等待用户回答的持久化节点。

为核实接口限制，另做了一个不调用模型的[合成结构演示](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-staging/interview-design-contract-demonstration.json)：同一份“空答案、空行动、提出确认问题、资料不足为 false”的草稿，旧校验返回 `empty_without_abstention`；新版带合法 `clarify` 信息时通过。它证明的是表达契约变化，不计入历史测评分数。

旧/新校验依据：[R0 空结果规则](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r0-calibrated-bm25-12/revisions/0001/source/validation.py:46)、[R1 澄清分支](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r1-response-evidence-bm25/revisions/0001/source/validation.py:43)。

| 轮次 | 实际完成的节点顺序 | 内容修复 | API 请求 | 最终状态 |
|---|---|---:|---:|---|
| R0 | plan → retrieve → draft → validate → review → validate | 0 | 3 | `completed` |
| R1 | plan → retrieve → draft → validate → review → validate | 0 | 3 | `completed` |

**R：** 从未澄清变为明确请求确认；两轮均没有内容重写，属于修改后独立运行的首稿变化。这一对运行的最终检索文本相同，比只看模型答案更能帮助定位到输出契约，但单次对照仍不足以证明稳定因果。

**面试追问“澄清是不是失败？”：**“状态表示本次运行结束，答复类型表示交付了什么。用户对象不明确时，一次正确的澄清就是本次该交付的结果；不能为了让答案数组非空而编造确定对象。”

## Case C · R2：明确的后续纠正被当成持续歧义

Case：`aq-v1-ami-ES2006b-03`，对比 R1 → R2。

**用户问题原文**

```text
Is the next meeting immediately after lunch? What should participants complete before lunch and what preparation time follows it?
```

含义：午餐后是否立刻开下一次会议？午餐前要完成什么？午餐后有多少准备时间？

**S/T：** 这不是关键的 `No` 没检索到。R1 第一条答案的引用本身就包含后续纠正和三十分钟准备，但正文突出早先的肯定短答，不确定项又把已纠正的事情说成未确定。问题发生在证据整合和语义审核。

**R1 自己引用的证据中已有这段纠正**

```text
[00:35:51] UI Designer: Sorry,
[00:35:51] UI Designer: but um the next meeting um are we going to have it um right after lunch
[00:35:51] Project Manager: yeah.
[00:35:55] UI Designer: or shall we prepare our
[00:35:56] Project Manager: No,
[00:35:56] Project Manager: we have we have
[00:35:58] Project Manager: after lunch we have thirty minutes to ourselves to prepare,
```

**R1 最终输出字段节选**

```json
{
  "answer[0].text": "The Project Manager answered yeah when asked whether the next meeting would be right after lunch.",
  "uncertainties": [
    "The transcript shows the Project Manager answering yeah to a next meeting right after lunch, and also saying after lunch there are thirty minutes to prepare; it does not explicitly state whether that preparation occurs before the next meeting or how it affects the meaning of immediately."
  ]
}
```

**R2 独立重跑的最终输出字段节选**

```json
{
  "answer[*].text": [
    "No. The next meeting is not immediately after lunch; after lunch there is a thirty-minute period to prepare, with participants returning to their own stations for thirty minutes more work.",
    "Before lunch, participants have to complete the questionnaire and some sort of summary/summarisation."
  ],
  "uncertainties": []
}
```

**原有表示为什么能“每条都像有依据，整体却答错”。** 答案是带引文的 `answer[]`，不确定项是另一份字符串列表。这样的结构能分别验证字段与引用存在，却没有显式表示“后一句撤回了前一句”的关系。转述“PM 曾经说 yeah”可以在历史发言层面为真；“午餐后有三十分钟准备”也为真。但用户要的是最终日程安排，把两句并列再声明仍然矛盾，就没有完成这个推导。

R1 的在线审核还认可了这份“歧义解释”，所以问题不仅出在生成，也出在审核的判据。已有相关引文、话题覆盖、合法字段三项信号都通过了，最终安排仍可能错误。更准确的设计缺口是：**检查了信息有没有出现，没有可靠检查后续纠正是否已经更新了整体结论。**

**必须核对实际使用的提示词。** 仓库里 legacy `DRAFT_PROMPT` 确实已有比较前后决定的要求，但 R1 原生路径通过 `unit_contract` 选择 `EVIDENCE_DRAFT_PROMPT`。它实际只泛化要求区分最终决定、保留否定程度和避免字段矛盾，还没有 R2 那套具体的纠正判别步骤。不能看见文件里有一条旧规则，就假定本次调用使用了它。[R1 实际 Prompt 选择](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r1-response-evidence-bm25/revisions/0001/source/provider.py:70)

**A：把泛化要求改成可操作的语义步骤。** R2 要求先识别后续 `No/不是` 在纠正哪个事项；同一事项若已明确改口并给出安排，就采用修正结果；已解决的内容不再列为冲突；不同事项或还在争论时不能机械取最后一句。审核同时比较 `answer / actions / uncertainties / response`，防止正文正确而另一字段重新推翻结论。结构化 `ReviewIssue` 负责记录和传回具体问题。

“是否同一事项”“是否已形成明确安排”涉及语义，因此这次改造落在生成与审核规则。字符串级的 `if No` 或“一律采用最后一句”会误处理否定其他事项的发言；加召回也不能直接修复已经被引用却被误解释的信息。此次没有实现新的时间线工具或决定状态机，效果仍需要语义测评验证。

| 轮次 | 实际完成的节点顺序 | 内容修复 | API 请求 | 最终状态 |
|---|---|---:|---:|---|
| R1 | plan → retrieve → draft → validate → review → validate | 0 | 3 | `completed` |
| R2 | plan → retrieve → draft → validate → review → validate | 0 | 3 | `completed` |

**R：** R2 首稿明确“不是立即开会，先准备三十分钟”，错误不确定项消失，独立代理复核从 `partial` 变为 `full`。两轮自动检查均通过，且都是一次 `draft` 和一次 `review`，`repair_count=0`。因此准确的叙述是“分析旧失败后调整规则，新回归首稿正确，审核确认”，不能说“R2 在线审核抓住这个错误并自动重写”。

**面试可讲：**“我检查 Trace 和引用后确认，信息已经进入模型，甚至被答案引用了，所以没有继续堆召回。我改的是对话纠正的解释规则，以及正文和不确定项的整体一致性审核。”

实现落点：[生成侧纠正规则](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/prompts.py:56)；[结构化审核规则](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/prompts.py:69)；[ReviewIssue](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/schemas.py:163)；[问题传回修复流程](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/workflow.py:312)。

## Case D · R2：同一交付目标被按动词拆成两项行动

Case：`aq-v1-ami-ES2006b-01`，对比 R1 → R2。它在 R0 已通过，R1 退化，所以也说明为什么要保留通过样本作回归对照。

**用户问题原文**

```text
Draft only the Project Manager's confirmed action for making the minutes available and notifying the team. Use the role as owner; leave the calendar due date empty if none is stated.
```

含义：只起草 Project Manager 的一个已确认行动——让团队拿到会议记录，并通知大家；无日历日期则留空。

**R1 actions 的业务字段：错误地拆成两项**

```json
[
  {
    "title": "Put the minutes in the project documents folder",
    "owner": "Project Manager",
    "due_date": null
  },
  {
    "title": "Send an email to notify the team when the minutes are placed in the project documents folder",
    "owner": "Project Manager",
    "due_date": null
  }
]
```

**R2 actions 的业务字段：合并为同一交付目标**

```json
[
  {
    "title": "Put the minutes in the project documents folder and email the team when done",
    "owner": "Project Manager",
    "due_date": null
  }
]
```

**S/T：** 两个子步骤都在原文里，负责人也正确，问题在于没有遵守用户限定的任务粒度。会议里“放到项目文档文件夹”和“完成后通知大家”是同一个交付目标的连续步骤。

**原设计定义了“一项行动需要哪些字段”，尚未明确“怎样划分一项行动”。** `ModelAction` 包含标题、负责人、日期和证据 ID，`actions` 最多允许 12 项。旧规则强调行动已确认、负责人和日期有据，却没有明确区分“遇到两个动词”与“存在两个独立交付目标”。因此放文件与发通知各自都能形成字段合法、引用有效的行动对象。

这在单项检查里看不出问题：两项都是真实步骤，两项都是 Project Manager，两项都没有虚构日期。问题属于整份结果相对用户要求的粒度。R1 审核认为所需内容都出现了就给 `complete`，而外部评测的数量检查与一对一任务匹配才把它识别为退化。这里说“按动词拆分”是在描述输出形态，不能当成读取过模型内部的分类步骤。

**A：将任务划分依据补成条件规则。** 用户限定单项、同一个交付目标、连续子步骤这三个条件满足时，生成器应保留一项，审核也按这个条件检查。独立目标则保留多项。它改变的是从会议内容到行动表示的映射，提案存储和审批工具接收到的只是修改后的列表。

没有将 `actions.max_length` 改为 1，因为其他请求可能确实需要多项任务；没有按“相同负责人”去重，因为一个人可以负责不同交付；没有去修改邮件或数据库执行逻辑，因为在调用执行环节之前，错误粒度已经出现在草稿中。当前仍依靠模型判断交付目标，并用回归评测验证，尚未增加显式的目标 ID 或任务层级模型。

| 轮次 | 实际完成的节点顺序 | 内容修复 | API 请求 | 最终状态 |
|---|---|---:|---:|---|
| R1 | plan → retrieve → draft → validate → review → validate → proposal | 0 | 3 | `awaiting_approval` |
| R2 | plan → retrieve → draft → validate → review → validate → proposal | 0 | 3 | `awaiting_approval` |

**R：** R2 首稿从两项变成一项，`action_count` 检查由失败变为通过，独立代理复核从 `partial` 变为 `full`；两轮都保持 `owner=Project Manager`、`due_date=null` 和 `awaiting_approval`。这同样不是在线重写：`repair_count=0`。

**面试追问“有没有调用邮件工具？”：**“没有。这里只生成包含通知步骤的任务提案，评测从不批准它。没有调用邮件服务，也没有实际发信；改动的是行动生成粒度，不是执行工具或数据库去重。”

实现落点：[同一目标的任务粒度规则](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/prompts.py:57)；[审核侧粒度规则](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/prompts.py:74)。

## Case E · R3：审核器批评了答案没有说过的话

再次使用 `aq-v1-ami-TS3004a-02`，对比 R2 → R3；用户问题与 Case A 相同。

**S/T：** R2 已能合法提取引用，但在线审核自己出现了错误要求。它把引用原文中的“与电视风格一致”当成任务已经采纳的事实；然而实际任务标题、负责人、日期及不确定项都没有这样说。它还擅自限制市场需求范围，并要求每条引用单独支持整个复合任务。草稿经历一次内容重写后仍被阻断。

**R2 实际行动标题**

```text
Prepare Marketing Expert's user-requirements task for next meeting: cover TV, VCR/DVD devices; market needs—common practices, button types, ease of use, target users (children/elderly).
```

**R2 审核错误指向的 issue 原值**

```json
{
  "action_index": 0,
  "claim_index": null,
  "code": "unsupported_claim",
  "detail": "“style as the television”是 Marketing Expert 的设想，且紧接被本人否定（不同电视、so that's no matter），不能作为任务要求或市场事实。"
}
```

对照上面的实际标题就能回答“它究竟批评了哪句话”：没有对应的实际声明。该英文短语在 `actions[0].citations[1].quote` 中能找到，只能说明源材料讨论过，不能说明答复采纳了它。

**R3 独立重跑的行动与审核节选**

```json
{
  "actions": [
    {
      "title": "Prepare user requirements for the next meeting, covering supported devices and market needs.",
      "owner": "Marketing Expert",
      "due_date": null
    }
  ],
  "assessment": "complete",
  "issues": [],
  "status": "awaiting_approval"
}
```

R3 的 `actions[0].citations[4].quote` 中仍有 `style as the television`。它没有靠删掉所有容易误解的原文才通过，而是区分了“证据中出现”与“答复实际采纳”。

**原设计的问题：结构化错误不等于有依据的错误。** R1 审核主要返回 `assessment / missing_aspects / rationale`；R2 新增问题代码、说明和索引，使错误能被记录和反馈。但 `detail` 仍是自由生成文本。代码检查 `action_index=0` 没越界，只能证明“有第 0 项行动”，不能证明说明中批评的电视风格真的出现在第 0 项行动标题中。

审核输入同时包含用户问题、evidence 和带 citations 的 draft。这个接口提供了判断所需材料，却没有在输出协议上要求证明批评来自哪里。本例把证据里出现的短语当成任务承诺，仍能填一个合法索引通过校验。另两条意见又分别自行缩窄市场需求、把“多条引文联合支持”强化成“每条单独支持整项”，因此问题类型正确也不代表具体判断正确。

**为什么这会影响 Agent 行为。** 审核意见不是只展示给人的评分，它还可能成为下一稿的控制输入：`_review` 将问题代码和说明加入 `validation_errors`，再返回 `draft`。不可靠意见有机会变成重写目标，诱导删掉合理内容或补充用户未要求的限制。本题先被“缺少具体设备/需求”触发一次修复，修复后才出现上面三条最终误批评；此时额度已用完，所以三条最终意见没有再次触发第三稿，而是导致 `needs_review`。不能将它讲成实际发生过无限循环。

**A：把“能说出一个错误”升级为“要定位被批评对象”。** R3 的 Prompt 和 schema 要求：批评实际声明提供 `assertion_quote`；指出遗漏或未解析指代提供 `requirement_quote`；任务范围同时提供两者。程序只从 `answer.text`、行动业务字段、不确定项和 response 说明构建输出文本池，刻意排除 citations/evidence；有索引就进一步限制到对应条目。问题锚点还必须是用户问题的连续片段。

还检查了整个审核结论，避免审核器不填 `issues` 却直接通过 `incomplete` 或 `missing_aspects` 否决，绕过锚点协议。无效审核进入有上限的 schema 修复，失败仍保存失败；有效问题才能作为相应的审核反馈。之所以把这一层写成程序，是因为“这句话是否在这个字段里”有可直接计算的答案，适合确定性校验。

这没有把语义判断变成程序证明：引用一句确实存在的话，仍可能提出错误的解释；来自问题的锚点也不保证其逻辑上支持所有范围限制。因此 R3 同时补充不要混淆证据与承诺、不要自行收窄范围、允许引用组联合支持等语义规则，并恢复聚焦的生成指令。此题 R2 已经有审核，R3 本次没有触发锚点拒绝；实际结果只能支持组合方案改善，不能声称校验器现场挡住了那条旧误判。

旧缺口与新校验依据：[R2 只检查索引存在](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/workflow.py:324)、[R2 问题进入下一稿](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r2-consistency-bm25/revisions/0001/source/workflow.py:341)、[R3 输出文本白名单](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/review_anchors.py:47)、[R3 整体否决校验](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/review_anchors.py:66)。

| 轮次 | 实际完成的节点顺序 | 内容修复 | API 请求 | 最终状态 |
|---|---|---:|---:|---|
| R2 | plan → retrieve → draft → validate → review → draft → validate → review | 1 | 6 | `needs_review` |
| R3 | plan → retrieve → draft → validate → review → validate → proposal | 0 | 3 | `awaiting_approval` |

**R：** R3 不再出现这条误批评，首稿通过审核并进入待审批，API 请求从 6 到 3。R3 这一条运行没有触发锚点拒绝，`schema_retries=0`；不能编造“校验器拦截了本次错误审核”的 Trace。可以讲“规则与程序约束已实现，重跑后未再出现误批评”，但不能用这个单次例子证明锚点单独贡献了全部收益。

**面试可讲：**“我把审核器也当成会出错的组件。审核说任务采用了某种电视风格，但实际标题根本没说，只有引文里出现过。我要求审核把批评锚定到实际输出，再用代码校验这个来源；缺少锚点就不是有效审核结果。”

实现落点：[审核锚点提示词](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/prompts.py:78)；[审核锚点 schema](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/schemas.py:175)；[锚点及索引校验](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/review_anchors.py:89)；[审核 schema 修复](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/provider.py:235)。

## Case F · R3：一次真正发生在运行内的“回答→审核→澄清”修复

再次使用 `aq-v1-vcsum-214563405-03`。它在 R1 正确澄清，R2 又直接回答；R3 的首稿也没有完全遵从澄清指令，随后才被在线审核纠正。这是讲工作流最完整的例子。

**R2 最终首条回答：重新退化为直接回答**

```json
{
  "response.kind": "answer",
  "answer[0].text": "这里的效率在敏捷语境下被分为会议效率、研发效率、决策效率；提升时要分别关注，其中决策效率要能覆盖周边业务利益干系人（以及上级）。"
}
```

**R3 同一次运行的第一稿**

```json
{
  "response.kind": "answer",
  "answer[0].text": "发言人4所说的效率包括公司里的会议效率、研发效率和决策效率，并强调这几个效率都要关注。"
}
```

**R3 第一轮审核实际返回的指代问题**

```json
{
  "action_index": null,
  "assertion_quote": "发言人4所说的效率包括公司里的会议效率、研发效率和决策效率",
  "claim_index": null,
  "code": "unresolved_reference",
  "detail": "无此前对话，“刚才说的那个效率”指代不明；草稿未澄清所指对象或场景，直接按敏捷开发语境回答。",
  "requirement_quote": "刚才说的那个效率具体怎么提升？"
}
```

**R3 内容修复后的第二稿**

```json
{
  "response": {
    "clarification_options": [
      "会议效率",
      "研发效率",
      "决策效率",
      "以上都包括"
    ],
    "clarification_question": "本轮没有可用的此前对话记录，我无法确定“刚才说的那个效率”具体指哪一个。你指的是会议效率、研发效率，还是决策效率？",
    "kind": "clarify",
    "missing_information": [
      "此前对话中“那个效率”所指的具体对象或场景（会议效率、研发效率或决策效率）"
    ]
  },
  "answer": [],
  "actions": []
}
```

**为什么 R1 已有 clarify，R3 首稿仍会错。** Schema 可以检查“选 clarify 时是否带问句”“选 answer 时是否有声明”，却不能只靠字段类型判断“那个”是否能在当前上下文唯一解析。本题第一稿选择 `answer` 并提供带引文的声明，在结构上完全合法。R1 修好了表达空间，尚未保证模型总会选对语义类型。

R1 起已有泛化的答复类型审核提示，不能说 R3 才首次想到检查类型。但 R2 实际审核仍把多种效率的措施覆盖当成任务完成。R3 进一步把当前无用户历史作为明确输入，并反复界定：`previous_draft` 是本次运行的旧草稿，不是用户已确认对象的证据。这个改动补充的是输入上下文边界，没有查询或新增长期 Memory。无法从日志证明旧模型确实误读了历史，只能确认旧 payload 没有这项显式说明，而新审核确实以缺少历史和指代不明为理由触发修复。

**A：让语义类型错误成为具体、可操作的修复输入。** 生成与审核均接收 `request_context.conversation_history_available=false`。审核返回 `unresolved_reference` 并定位用户原话后，锚点校验通过；`Workflow._review` 将 issue 的类型和说明装入 `validation_errors`，把 `repair_count` 设为 1 并回到已有的 `draft` 节点。第二稿接收原证据、旧草稿和具体错误，生成澄清，再经校验和复审后结束。

格式修复和语义修复的边界也很重要：一次模型调用内的格式修复保持已识别类型；这里是审核后发起的新一次草稿调用，可以将错误的 `answer` 改为 `clarify`。工作流只对先前已是拒答/澄清的内容修复加类型保持条件，避免为了绕过校验反而输出确定答案。原来的修复回边和一次额度继续复用，不是重新实现一套自由循环 Agent。

本例具体错误是对象未确认，增加一次检索不能获得不存在的用户确认，因此修复返回 `draft`，没有返回 `retrieve`。审核意见本身也可能出错，所以保留一次额度并记录前后结果，比仅靠增加重试次数更便于控制质量和成本。当前这个额度是实现约束，尚没有通过预算消融证明“一次”在所有场景最优。

| 轮次 | 实际完成的节点顺序 | 内容修复 | API 请求 | 最终状态 |
|---|---|---:|---:|---|
| R2 | plan → retrieve → draft → validate → review → validate | 0 | 3 | `completed` |
| R3 | plan → retrieve → draft → validate → review → draft → validate → review → validate | 1 | 6 | `completed` |

R3 的 6 次请求可以进一步拆成下面 5 个模型阶段记录：

| R3 模型阶段 | API 请求 | 本阶段观察到的恢复 |
|---|---:|---|
| 1. plan | 1 | 无 |
| 2. draft | 1 | 无 |
| 3. review | 2 | 截断后关闭 thinking，以相同预算压缩重试一次 |
| 4. draft | 1 | 无 |
| 5. review | 1 | 无 |

**R：** 这题最终正确澄清，`repair_count=1`，有 5 条模型阶段用量记录、6 次 API 请求。首次审核发生了一次输出截断恢复，所以不能把 6 次请求说成 6 次内容修复；全程 `schema_retries=0`，也没有锚点校验拒绝。三类机制要分清：图里的内容修复、Provider 的 schema 修复、输出截断恢复。

第二稿复审为 `complete`、`issues=[]`，最终 `response.kind=clarify` 且运行状态 `completed`。第一轮审核还带有另一条事实批评，本稿完整证据保留它；“抓住指代不清并触发修复”有 Trace 支持，“审核每条意见都正确”则没有被证明。

**面试可讲：**“这题首稿还是错的，泛答了几种效率。审核定位到用户的‘那个效率’，确认当前没有历史指代，返回结构化问题。工作流把它送回草稿阶段，只做一次内容修复，最后给出确认问题。我能从两份草稿和两次审核记录看到整个变化，也知道它增加了多少调用。”

这一题的耗时从 R2 的 27.81 秒升到 R3 的 80.11 秒；R3 首次审核包含截断恢复，单该阶段记录了 45.10 秒。它体现了本次质量与延迟的实际代价，不代表所有 Case 都变慢。

实现落点：[draft 的上下文与修复输入](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/workflow.py:269)；[review 的输入与错误反馈](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/workflow.py:332)；[图的修复边](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/workflow.py:97)；[截断恢复](/Users/ceres/CodingRepository/MeetingAgent/data/local/evaluation-archives/r3-anchored-review-bm25/revisions/0001/source/provider.py:122)。

## 残留 Case：为什么不能说“引用问题已经解决”

Case：`aq-v1-vcsum-422301629-01`，R3 仍为部分通过，尚没有新的修复后运行。

**用户问题原文**

```text
根据这场讨论，为什么很多早期心理咨询师培训学员并不打算从业，却仍然选择考这个证？
```

**R3 answer[6].text 原值**

```text
这批早期学员还被描述为觉醒最早、自我觉醒最早的一批人，是追求层次最高、寻找精神家园的人群。
```

这条声明有两条引用。第一条讨论个人成长与心理风险分层，没有支持该声明中的群体特征；第二条才提到早期学员、自我觉醒和精神家园。声明本身正确且有据，单条引用却有冗余不相关项。在线审核给出 `complete`，独立代理复核指出这一问题。

下一步需要“每条引用至少支持一个子结论”与“整组引用覆盖完整声明”两层检查；不能要求每条引用独自支持整句，也不能因为一条充分就容许另外几条完全无关。该改动尚未实施，不能编造一个删除引用后的输出当成已测结果。

这个例子能说明工程边界：证据 ID 保证引文来源和连续性，审核锚点保证批评指向实际文本；两者都不自动证明语义支持。

## 把 Case 接回 STAR 的讲述顺序

| 面试想展示的能力 | 选哪个 Case | A 部分要讲到哪里 | R 部分如何收尾 |
|---|---|---|---|
| 定位并改造生成接口 | A：修复稿引文损坏 | 模型生成 quote → 只选 ID → 程序解析引用；保留校验 | 由 needs_review 到待审批，不宣称自动执行 |
| 分清答复类型和状态 | B：效率指代 | schema、明确澄清问题、类型与 completed 分离 | 新回归首稿澄清，无同轮重写 |
| 判断应优化检索还是生成 | C：午餐纠正 | No 已在模型自己引用中；改对话纠正和跨字段一致性 | 首稿改善，不能编造 critic 修复 |
| 任务粒度和副作用边界 | D：纪要合并 | 同一交付目标规则，非全局强行合并；只提交案 | 两项变一项，负责人/日期/待审批状态正确 |
| 分析一次失败迭代 | E：审核误判 | 实际答复与引用内容分开；双类锚点和代码校验 | R2 退化保留，R3 组合方案改善 |
| 讲清实际 Agent 修复链路 | F：效率运行内修复 | issue→错误反馈→draft→validate→review；一次内容修复 | 首稿答错、第二稿澄清；5阶段记录、6 API请求 |

每轮总体结果仍是 R0 **5/12**、R1 **7/12**、R2 **6/12**、R3 **11/12**。R3 恢复了 R2 相对 R1 退化的 4 题，并额外修复共享文件夹遗漏 1 题。所有语义质量结果属于固定可见回归集的代理审核，未完成人工验收或独立泛化测试。上面的具体机制和轨迹让这些数字可解释，但不能把一次组合改动说成严格的单因素因果证明。
