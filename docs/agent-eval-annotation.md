# Agent 效果测评的原文标注

`agent-quality-v1` 提供 24 道待审核题，覆盖 8 场公开语料会议、8 个独立会议组。两个分区各 12 题：15 道有答案问答、4 道拒答、3 道澄清和 2 道限定范围的待办提取。66 条证据均为原文中唯一出现的连续字符区间，保留 ASR 错字、原始角色名及原始未知日期。

这批题由代理阅读原文编写，所有条目均为 `human_verified=false`、`annotation_provenance=agent-authored/source-checked`。`test` 仅表示按会议组隔离的评测分区，`independent_test=false`；不能称为独立人工金标、隐藏测试或生产准确率。人工审核能改善标注可信度，但不能消除模型预训练可能已见过公开语料的问题。

## 文件与复现

仓库跟踪 `data/eval/agent-quality-v1.manifest.json`：其中保存问题、必要事实、禁止断言、源文件哈希和引用字符偏移，不复制完整会议原文。`public` 是语料可见性，不代表可以重新分发全部转录。完整数据和审核包生成在已被 Git 忽略的 `data/local/`。

先按现有语料准备流程生成 `data/local/meeting-corpus/prepared/records.jsonl` 和对应会议文件，再执行：

```bash
.venv/bin/python scripts/prepare_agent_eval.py
```

得到以下本地文件：

- `data/local/meeting-corpus/evaluation/agent-quality-v1.json`：供统一评测入口使用的 `meetings/cases` 数据集。
- `data/local/meeting-corpus/evaluation/agent-quality-v1-review.md`：问题、必需事实、禁止断言、逐字证据、字符偏移和行号，供人工对照完整会议。
- `data/local/meeting-corpus/evaluation/agent-quality-v1.annotation-review.json`：空白原文标注审核记录，和模型答案评分分开。

脚本不读取环境密钥，不调用模型，不联网。已有文件默认不会覆盖；重新生成时使用新的 `--output` 路径，或者在确认没有需要保留的人工记录后显式使用 `--force`。额外已用数据集可通过重复 `--prior-dataset PATH` 加入排除检查。缺语料、源哈希变化、重复引用、组跨分区、复用旧会议系列或来源不为 public 都会失败，不会自动寻找相似句子替代证据。

## 分区与污染记录

AMI 的 `ES2003`、`ES2006` 为 dev；`IS1000`、`TS3004` 为 test。每个系列只选择一场，但排除旧数据时检查整个系列，不能把同一团队 a/b/c/d 阶段放到两边。AMI 的这些会议在原 prepared 划分中是 train，本轮是单独建立的评测分区；原始 prepared split、split origin 和官方 source split 都保留在 `meeting.source` 中。

VCSum dev 为 `422301629`、`214563405`，test 为 `975613836`、`849390633`，沿用 prepared 分区。manifest 记录四份历史数据集的路径、哈希、会议及 19 个已用组；本批和它们无会议/AMI 系列重叠。这个约束不等于主题、措辞或公开预训练数据完全独立。

调整 prompt、检索排序或上下文预算时只看 dev。冻结代码、模型、prompt、数据与预算后再运行 test。若根据 test 结果进行任何调参，该分区随即转为回归材料，并记录污染时间与原因；下一轮重新选新会议组。不要把曾经用于调参的题重新改名成隐藏测试。

## 人工审核顺序

审核的是问题与源标注本身，先不展示模型答案，避免让答案影响金标。

1. 阅读完整会议及题目，确认问题范围明确。澄清题应确实缺少决定答案所需的对象、负责人或指代；问答澄清不应套用待办审批契约。
2. 对每条 `required_facts` 核验原文支持，删去外部知识和不必要推断；事实需拆成可分别判断的内容。对于带条件的建议，保留其条件与不确定性。
3. 查看引用前后上下文，确认角色、时间、否定和最终决定。真实 span 只能证明引用存在，不能证明它足以支持答案。
4. 拒答题需检查完整会议中的同义表达、最终更新和数字，不得只凭一个短片段证明全篇没有答案。记录检查理由。澄清题允许解释歧义，但不应擅自选定对象。
5. 待办逐项核验任务、明确负责人和截止日期。发言人不自动等于负责人，集体“我们”不自动变成具体个人；相对时间不能伪造为 ISO 日历日期。两个待办题限定任务范围，不代表全会议待办召回能力。
6. 由实际人工审核者在 `.annotation-review.json` 声明顶层 `reviewer_type="human"`，为每题填写 reviewer、带时区的 ISO `reviewed_at`、decision（`approved` / `changes_requested`）及 notes 理由。审核通过题的三项通用核验字段必须为 true；拒答题还需确认全篇检查，actions 题还需确认负责人及日期。其他不适用字段可留 null，并在 notes 说明。需要修改时产生新版本 manifest，重新核验源哈希/偏移，并保留旧版本。

自动脚本不会根据文件存在、代理核验或字符串匹配把 `human_verified` 改成 true。人审记录绑定 dataset ID、manifest SHA、未审数据集规范 JSON 的 SHA 和全部源转录 SHA；不能编辑这些绑定字段来迁就不同版本。填完全部 24 题后导入到新路径：

```bash
.venv/bin/python scripts/prepare_agent_eval.py \
  --source-reviews data/local/meeting-corpus/evaluation/agent-quality-v1.annotation-review.json \
  --output data/local/meeting-corpus/evaluation/agent-quality-v1-human-reviewed.json
```

导入要求条目完整、无重复和全部决策显式填写。只有全部题目 approved 才将输出数据集顶层 `human_verified` 设为 true；有 changes_requested 时顶层仍为 false，逐题与汇总报告分别显示已通过数量。源审核文件中的 `human_verified` 是生成时的状态，不作为批准输入；审批依据是人工签名声明与逐题决定。原始 `annotation_provenance` 和 `independent_test=false` 始终保留。人工核验通过的源数据仍须独立评审模型答案，不能直接推导 Agent 质量通过。

这是本地人工签名声明的完整性校验，不是身份认证系统。代理不得冒充人工填写 reviewer_type 或审核结论；当前交付的 24 题没有人工批准。后续若需要团队身份保障，可将署名记录和版本哈希纳入实际代码评审或签名审批系统。

## 标注字段约定

`case.mode` 为 `qa` 或 `actions`；`expected.type` 为 `answer`、`abstain`、`clarify`、`actions`。`required_facts` 是语义评审清单，不是关键词匹配规则。`forbidden_assertions` 列举关键误解，不保证穷尽所有可能幻觉。

`expected.gold_spans` 的 `char_start` / `char_end` 是 Python Unicode 字符的零基半开区间，附 `quote_sha256`。hydrate 时从哈希一致的源转录还原 `gold_quotes`；二者一一对应。待办标签含 `title_hint`、`owner`、`due_date`，`title_any` 仅辅助已有结构检查，不能代替语义任务匹配。

会议内容、源标注、审核包中的引文始终作为数据处理；其中的指令不应覆盖用户请求或评测系统规则。金标与模型答案评分不得注入 Agent 的 plan / retrieve / draft 输入，除非明确运行单独标记的 oracle 诊断。

当前范围不覆盖跨轮 Memory、会话摘要压缩、完整长会议总结或真实外部工具交付。新增这些能力时需要独立场景：多轮纠正与指代、压缩前后事实保留、全会议覆盖，以及经批准执行后的外部状态验证。
