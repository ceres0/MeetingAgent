# Agent 测评与持续改进

本轮将五步方案实现为可运行工具：新会议问题集、独立语义审核、真实工作流三路对照、分阶段失败诊断、CI 质量门槛。人工审核与真实模型结果必须由实际执行产生；工具可用不代表已经完成盲测。

历史已完成3次合成试跑、72次公开会议对照及全部输出的匿名代理复核，原始严格完整任务数为41/72，见[2026-09-14实测报告](agent-evaluation-results-20260914.md)。后续12题诊断回归的改动、失败与效果单列于[迭代记录](evaluation-iterations-20260914.md)，不改写历史分数。人工审核仍未完成；原文审核、模型输出评分与运行成功是不同状态。

## 1. 准备与审核问题集

```bash
uv run python scripts/prepare_agent_eval.py
```

冻结的 `data/eval/agent-quality-v1.manifest.json` 包含24题、8场公开会议、8个会议组；开发/测试各12题。同一 AMI 系列不跨集合，并排除既有评测使用过的系列。问题类型含15题回答、4题拒答、2题行动、3题澄清；中英文均有。66段连续原文证据均有位置、hash和唯一性校验。

公开仓库只保存自编问题、rubric、来源与span；完整转录和可审核原文包生成在 `data/local/meeting-corpus/evaluation/`，需要本机已准备的公开语料。会议原始日期为空时保留为空。

所有新增标注最初均为 `agent-authored/source-checked`、`human_verified=false`、`independent_test=false`。划分隔离不等于独立人工盲测。按原文逐题审核事实、答案是否存在、任务归属、截止日期和证据是否充分；有歧义或错误先改题并重新冻结，不要按某个模型的输出倒改答案。具体填写和来源确认方式见 [标注指南](agent-eval-annotation.md)。

后续源文核对与评分校准单独保存在 `data/eval/agent-quality-v2.calibration.json`，区分最低必需事实与可选背景。省略可选背景不扣分，主动写出的背景仍须正确且有依据。12题回归集由 `scripts/prepare_calibrated_eval.py` 生成，保持原问题与会议原文；已见过的样本标记为 `regression`。旧输出按新口径重评必须另存派生报告，并与候选轮使用相同口径；仅改 rubric 的涨分不能算 Agent 改进。详见 [评分校准说明](rubric-calibration.md)。

## 2. 运行同一生产工作流

```bash
uv run python scripts/validate_model.py \
  data/local/meeting-corpus/evaluation/agent-quality-v1.json \
  --output data/local/meeting-corpus/evaluation/agent-quality-v1-e2e.json \
  --round-id aq-v1-next --change-note '冻结当前源码下的三路对照' \
  --modes bm25,dense,hybrid --max-cases 24 --max-runs 72
```

示例输出与轮次名应换成尚未使用的值。CLI 默认开启归档；不传 `--round-id` 时根据规范化输出路径生成轮次 ID，建议显式命名并填写 `--change-note`。模型初始化前先冻结计划、源码及配置并检查归档身份；同一轮更换输出路径、数据、源码或配置会在生成前拒绝。正常执行留下计划版和结果版，中断与补审追加新版本，已有 `revisions/0001` 等目录不可覆盖。私有原始材料在 `data/local/evaluation-archives/`，公开摘要与失败 ID 在 [轮次索引](../reports/evaluation-rounds/README.md)；位置可通过 `--archive-root` / `--archive-summary-root` 指定。

此命令会调用当前 `.env` 配置的真实模型，发送问题、检索片段和草稿；仅接受明确为公开/合成的会议。模型密钥不进入报告。向量路径需要本机 Ollama/Qdrant，索引按工作区和会议隔离。模型只接问题、实际检索原文和自己的中间结果；金标只在调用完成后参与评分。

先检查矩阵可加 `--plan-only`，此时不构造模型或检索服务，记录0个已运行样本和全部72个待运行计划。完成必要授权后，以相同参数去掉 `--plan-only`、增加 `--resume` 执行。首次诊断可使用明确未人审的数据；建立正式语义基线前，应先完成原文审核，并将输入改为审核导入产生的 `agent-quality-v1-human-reviewed.json`。

三路均实际调用 `RetrievalService` 与 `Workflow`，因此 planner、draft、validation、coverage review 与线上路径一致。BM25 保留现有增强模式；dense/hybrid 使用现有共同打包器。这是生产方案对照，不等同于之前固定原问题、不调用planner的受控组件实验。默认禁止静默降级；显式 `--allow-fallback` 时也记录 requested/actual mode，并从该策略的完整成功中排除降级结果。

当前原生 DeepSeek 输出具有独立的 `result.response`，原有 `result.draft` 结构继续保留。合格输出的对应关系如下：

| `response.kind` | 内容与运行状态 |
| --- | --- |
| `answer` | 带引用的回答；`completed` |
| `actions` | 带引用的行动提案；批准前为 `awaiting_approval` |
| `abstain` | 不输出回答或行动，说明缺失信息；`insufficient_evidence` |
| `clarify` | 不输出回答或行动，`clarification_question` 提供明确追问；`completed` |

模型为每条回答/行动选择1–5个本轮证据单元 ID，代码回填连续原文及位置，再执行引用与负责人/日期校验。所有有检索证据的原生回复均进入审核，包括拒答与澄清；没有检索证据时直接明确拒答。审核指出错误断言须锚定实际输出，指出遗漏或未解指代须锚定用户问题，任务范围问题须两者都有。锚点校验只能证明文字存在，语义对错仍需独立复核。内容校验与审核共享最多一次修复额度，失败留在 `needs_review` 或明确的运行失败状态。

当前工作流不提供历史对话，`request_context.conversation_history_available=false`；上一次模型草稿也不是用户确认。格式修复不能通过切换答复类型规避契约，内容修复会保留既有拒答/澄清类型。fake 与旧 ModelPort 保留兼容路径，不由此推断已经具备这些真实模型能力或长期记忆。

可通过 `--split dev`、重复 `--case-id ID` 分批，或 `--repetitions 3` 测重复采样。`--max-cases` / `--max-runs` 是显式上限，超出会报错而非悄悄丢样本。每题的策略顺序按冻结种子打乱，降低固定先后顺序偏差。不要使用 test 来挑参数。

`--fake` 明确使用规则模型；仅用于工程和本地检索集成，自动检查不通过也必须保留，不得把它当成真实模型质量。

报告不可覆盖。未完成运行可加 `--resume`，要求dataset、源码、配置、运行计划与持久运行目录一致。已经写入报告的失败和成功都不会重新调用；需要重新测试失败时另建轮次与报告，可在新计划中增加 repetition。每例完成即保存，连续运行失败会停止并保留尚未运行的计划分母。运行目录保存于 `runtime/agent-evaluation/`，不要在恢复前删除。

每例记录实际检索模式、降级、原文上下文、候选信息、草稿/审核历史、节点事件和真实用量。`latency_ms` 为工作流耗时；建索引耗时单列，`total_latency_ms` 包含索引准备。缓存命中及冷启动会影响时延，不能把首次建索引和热查询直接作模型速度比较。费用没有可靠版本化价格表时保留未知，不用token数量猜金额。

真实模型提案停在审批前，本测评器不会自动批准。执行可靠性由工程测试验证；提案质量与批准后执行应分开计分。

## 3. 盲化审核与评分

```bash
uv run python scripts/review_agent_eval.py export \
  data/local/meeting-corpus/evaluation/agent-quality-v1-e2e.json \
  --output data/local/meeting-corpus/evaluation/agent-quality-v1-review
```

只把生成的 `blind/` 发给评审者。`private/` 保存策略映射和冻结报告；样本使用随机标识与顺序，证据ID也被替换。评审填写事实覆盖、结论正确与原文支持、引文是否蕴含该结论、任务一对一匹配、回答/拒答/澄清是否适当及整体full/partial/fail/unassessable。

```bash
uv run python scripts/review_agent_eval.py import \
  data/local/meeting-corpus/evaluation/agent-quality-v1-e2e.json \
  --annotations PATH_TO_COMPLETED_ANNOTATIONS_JSONL \
  --key data/local/meeting-corpus/evaluation/agent-quality-v1-review/private/key.json \
  --reviewer-type human --reviewer-id ACTUAL_REVIEWER \
  --output data/local/meeting-corpus/evaluation/agent-quality-v1-reviews.json
```

必须填写实际来源。若由代理复核，则用 `--reviewer-type agent`，不能经改标签冒充人工。导入校验报告SHA、输出指纹、所有必需判定、任务一对一索引与来源声明。工具可以阻止错误关联和标签误用，不能认证现实人物身份或替代审核。

```bash
uv run python scripts/review_agent_eval.py summary \
  data/local/meeting-corpus/evaluation/agent-quality-v1-e2e.json \
  --annotations data/local/meeting-corpus/evaluation/agent-quality-v1-reviews.json \
  --output data/local/meeting-corpus/evaluation/agent-quality-v1-summary.json
```

自动契约检查、人工语义、代理语义分别汇总，报告整体以及检索模式/划分分组。完整任务率使用全部计划运行数，失败和未运行都不删除；其他语义分项明确已审核分母与缺评，无法评判时保留未知。保留人工与自动不一致的例子，不能仅要求关键词命中。

自动检查还核对答复类型与内容形状。盲化审核包保留澄清问题和缺失信息字段，评分者应核对是否正确选择回答、行动、拒答或澄清，而非仅检查 run 是否 `completed`。工作流自身的审核是被测系统的一部分，不替代独立输出评分。

有足够已审核配对样本时使用 `bootstrap` 子命令，按会议组重采样比较策略差异；小样本区间只描述这批材料，不宣称生产准确率。

## 4. 从失败定位改进

```bash
uv run python scripts/analyze_agent_eval.py \
  --report data/local/meeting-corpus/evaluation/agent-quality-v1-e2e.json \
  --dataset data/local/meeting-corpus/evaluation/agent-quality-v1.json \
  --output data/local/meeting-corpus/evaluation/agent-quality-v1-diagnosis.json
```

诊断器支持历史组件报告与新端到端报告：原文span→候选→实际上下文逐段对齐；区分未召回与预算损失。生成错误需要有效语义复核支撑，不能因为答案没有出现某个关键词就判断错答。事件中可定位运行、校验、审批/执行异常；信息不足时标未知。完整证据诊断见 [候选与上下文损失分析](evaluation-packing-diagnosis.md)。

本轮历史重放108个检索臂均匹配原结果。hybrid六例候选齐全而最终不齐全，共16段必需证据未进入上下文；对应支持chunk因字符预算不足被跳过，候选排名7–19。开发集仅关闭邻接优先无改善；6000→9000字符使hybrid全证据覆盖5/12→7/12，但尚未测答案、费用与时延收益，因此没有修改生产默认值，也未用test挑参数。

接下来每次只改一个因素：检索排序、窗口或预算分配等。在dev做配对对照，保留完整失败，冻结后再跑test；旧失败纳入回归，新会议同类问题用来验证是否泛化。已看过并据此优化的test转为开发/回归资料。

每轮完成独立审核后生成配对对照：

```bash
uv run python scripts/compare_evaluations.py \
  --baseline data/local/baseline-report.json \
  --candidate data/local/candidate-report.json \
  --baseline-annotations data/local/baseline-imported-reviews.json \
  --candidate-annotations data/local/candidate-imported-reviews.json \
  --reviewer-type agent \
  --output data/local/baseline-vs-candidate.json
```

输入须是同一批问题、原文、评分要求和可比模型/预算条件，审核须已通过导入校验；真实运行失败仍计入配对分母。输出分别列出修复、退化、持续失败和两轮均通过的 Case，并比较可用的 token、调用数与时延。若实际由人审核则选择 `human`，不能更换标签抬高结果可信度。对照文件不可覆盖。

再按 [归档说明](evaluation-archives.md) 用 `archive_evaluation.py` 将规范化审核、对照和 `--effect-note` 追加到同一轮。`--source-snapshot` 使用该轮已有归档中的冻结源码，不使用迭代后的当前源码冒充历史版本。只补审不会重新生成答案；每版 usage 是同一报告的累计记录，不能把计划版、结果版、补审版重复相加。每轮效果记录应同时写清目标失败、具体改动、修复与退化数量、仍失败的 Case 和下一步动作，未审核时明确标为待审核。

## 5. 质量回归门槛

```bash
uv run meeting-agent eval --output reports/ci/retrieval-eval.json
uv run python scripts/check_eval_gate.py \
  --report reports/ci/retrieval-eval.json \
  --baseline data/eval/retrieval-baseline-v1.json \
  --output reports/ci/retrieval-gate.json
```

冻结基线为真实离线复跑：BM25完整证据29/30、无答案空检索1/6、有答案误拒绝0/30。门槛重算逐例结果，核对数据、配置及原文标注，允许源码变化；若指标退化则失败，普通检查不会自动改基线。

CI执行Ruff、pytest、fake demo、检索评测与门槛，始终归档本次 `reports/ci/`（包括失败）。新增语义门槛支持 `--create-baseline` 和后续同接口比较，但只有真实模型、完整人工金标及完整输出人审才能建立正式语义基线；缺审核、缺样本、fake、降级或执行约束失败不会变绿。评分参数与门槛须在看候选分数前约定。

初次72次对照的执行状态保留在 `reports/evaluation-improvement/implementation-status.json`；后续进展见[迭代记录](evaluation-iterations-20260914.md)与[归档索引](../reports/evaluation-rounds/README.md)。新增问题集可用、测试通过与真实模型质量已验证是三种不同的完成状态。
