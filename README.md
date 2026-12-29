# 会迹 · Meeting Agent

**把会议里的决定和承诺，带到下一次会议。** 一套本地优先的中文会议助手。导入转写即可使用，支持校正发言人、带出处的问答、语义核对、行动审批和跨会议调查。模型服务按需开启。

[四步演练](docs/studio/tour.md) · [使用指南](docs/studio/guide.md) · [迭代与实测](docs/studio/iterations.md) · [调研依据](docs/studio/research.md) · [接入协议](docs/studio/connectors.md) · [复现实验](docs/studio/field-replay.md) · [版本记录](CHANGELOG.md)

![桌面工作台。可从决定和行动项的时间标记回看原话，右侧提供本场问答。](docs/studio/images/desktop.png)

## 1.62 · 怎样分清发言人和实际负责方

把“甲来送审，乙来审核”写成“甲审核乙”，两个名字和动作都能在原文找到。现在可以在 **对照多轮发言** 里核对这种关系。日常模式显示新发现的角色疑点，勾选 **扩大检查范围** 可做一次严格核对。检查不会代替人分配任务，也不追加生成请求。

| 第三批，90 个新会议组，252 次本地生成 | 主体或归属漏检 / 63 | 其中执行方或对象 / 34 | 全部漏检 / 151 | 误拦 / 76 |
| --- | ---: | ---: | ---: | ---: |
| 1.56 原默认 | 56 | 30 | 125 | 4 |
| 1.60 与 1.62 默认 | 27 | 17 | 70 | 5 |
| 1.61 未采用的拦截候选 | 25 | 17 | 66 | 6 |

主读总体漏检率由 82.78% 降至 46.36%，误拦增加 1.32 个百分点。新增收益来自 1.60 的核验。1.61 额外检出 4 条，但累计误拦增加 2.63 个百分点，未采用。1.62 与 1.60 三批逐条核对，保留同一撤下决策，新增 11 次提醒。这一批侧重角色归属，隐含因果只有 4 条且分歧大。另一位 AI 单独计算，1.62 对 1.56 误拦增幅达到 2.78 个百分点。实际使用仍需复核。

[读完整盲测和失败案例](docs/studio/owner-study.md) · [比较五种判读方式](docs/studio/field-scorecard.html) · [下载源码后离线复算](docs/studio/exchange-replay.md) · [合并检查](docs/studio/upgrade-check.md)

## 1.60 · 谁说了什么，因果关系从哪里来

点击问答引用，再点 **对照多轮发言**。可以选择几处依据，输入自己写的一句纪要。系统在当前工作台核对发言人、执行者、前提以及原因和结果。未引用的原话单独标记，可以加入本次对照。改动不会写回原纪要，核对本身不调用生成模型。见[使用示例](docs/studio/guide.md#怎样核对跨轮改述)。

| 第二批，115 个新会议组，286 次本地生成 | 漏检 / 134 | 误拦 / 106 | 其中隐含因果漏检 / 15 | 主体与归属漏检 / 26 |
| --- | ---: | ---: | ---: | ---: |
| 1.56 原默认 | 100 | 6 | 12 | 19 |
| 1.58 首轮迭代 | 95 | 6 | 12 | 19 |
| 1.60 默认 | 68 | 7 | 8 | 17 |

主读的漏检率从 74.63% 降到 50.75%，误拦增加 0.94 个百分点。试验基于公开团队交流、行业组织座谈和连续企业问答。提醒仍算放行。另一位 AI 独立复读时，误拦增幅为 4.41 个百分点。没有独立人类金标。真实内部会议和动作审批需要另外验证。

[交互结果](docs/studio/field-scorecard.html) · [第一轮](docs/studio/exchange-study.md) · [同答与固定策略对照](docs/studio/cross-study.md) · [从匿名数据复训](docs/studio/exchange-replay.md) · [升级检查](docs/studio/upgrade-check.md)

## 1.56 · 单段改写的三种复核方式

默认沿用 1.51 的撤下边界，新增疑点保留在原话旁。单引文问答或本机压缩可勾选“本次平衡复核（试验）”或“本次严格复核”。改变选项后需更新发送预览。三种模式都不追加生成请求。

| 沪市 89 家新企业，338 份首次回答 | 漏检 / 78 | 误拦 / 222 | 正确短稿 / 338 |
| --- | ---: | ---: | ---: |
| 默认 | 64 | 5 | 168 |
| 平衡（固定单档） | 58 | 8 | 165 |
| 严格 | 46 | 25 | 148 |

平衡复核在两批独立企业问答中分别少漏 3 条和 6 条，误拦增幅分别为 0.85、1.35 个百分点。沪市组 8 条主体错位仍漏了 7 条，11 条因果与条件错误仍漏了 10 条。全部为 AI 判读，反序复读分歧较大，误拦增幅的区间上界超过 2 个百分点。自主候选没有稳定超过固定策略，未切换默认。

[三轮对照与失败案例](docs/studio/market-study.md) · [交互看板](docs/studio/field-scorecard.html) · [复算与独立判读](docs/studio/semantic-replay.md) · [升级与回退](docs/studio/upgrade-check.md)

## 1.51 · 让助手选择哪些改写必须回查

单引文问答和本机压缩会按证据核对数量、时间、所属指标和动作关系。比如金额与净利指标都能唯一对应，改写却丢了报表归属，系统会自动撤下并指出原文。只有弱疑点时保留草稿和提醒。需要更严格的检查可勾选“本次严格复核”。不会新增生成请求。[使用说明](docs/studio/local-rewrite.md)

| 当时的独立复验，63 家企业 | 漏检 / 33 | 误拦 / 79 | 正确短稿 / 126 |
| --- | ---: | ---: | ---: |
| 1.47 默认 | 23 | 6 | 53 |
| 1.51 默认自动复核 | 20 | 6 | 53 |
| 旧版固定分数门槛 5 | 18 | 7 | 52 |
| 1.51 全面严格 | 17 | 8 | 51 |

另有 14 条难判。自动模式相对 1.47 默认少漏 3 条，来自 2 家企业。漏检率降幅的 95% 配对区间包含零。固定分数策略在这批少漏更多，也在误拦预算内。前两批 204 家和 69 家企业的候选均未通过，当时没有切换默认。不同批次没有合并计算。[三批盲测](docs/studio/route-study.md) · [分流设计](docs/studio/route-design.md) · [复算](docs/studio/route-replay.md) · [交互对照](docs/studio/field-scorecard.html)

## 1.47 · 旧版为何只提醒

“工厂规划业务包括总装、维修与巡检”如果被压缩成“工厂业务包括总装、维修与巡检”，清单完全保留，时态却变了。1.47 默认保留草稿并在复制时带上提醒，可以勾选“本次严格复核”，只对这次请求撤下可疑改写。

| 124 家新企业，248 条首次回答 | 漏检 / 32 | 误拦 / 185 | 正确短稿 / 248 |
| --- | ---: | ---: | ---: |
| 1.43 | 27 | 10 | 132 |
| 1.47 默认提醒 | 27 | 9 | 133 |
| 1.47 严格复核 | 18 | 17 | 125 |

另有 31 条难判。可见提醒仍算放行。严格模式少漏 9 条，误拦增加 7 条，超出预设容忍度，故只按次开启。数据来自公开业绩说明会和调研活动的单段企业答复，每段由两款本地模型各生成一次，AI 隐去模型身份初判并另作隔离复读。不能据此估计内部会议的准确率。[主盲测和独立长答复组](docs/studio/enterprise-study.md) · [从旧企业组 6 条漏检到首轮迁移失败](docs/studio/enterprise-development.md) · [离线复算](docs/studio/enterprise-replay.md)

## 1.43 · 一段话被改写后，原意还在吗

点击引用打开“原文依据”。启用本地模型后，可以只压缩选中的一段，直接查看省掉、替换或新增的字词。原话与改写并列，待核对的原因随复制保留。使用合成会议即可[走一遍离线演练](docs/studio/tour.md#选用本机模型)，不需要云端密钥。[使用与边界](docs/studio/local-rewrite.md)

| 实际问题 | 配对结果 | 如何理解 |
|---|---|---|
| 1.43 修正后改善了多少 | 72 份新材料上，相对 1.42 漏检 24/34 → 23/34，误拦 5/88 → 3/88 | [变化区间均包含零](docs/studio/relation-retest.md)。企业组 6 条风险仍全部漏过。 |
| 只加关系规则有用吗 | 1.39 至 1.41 独立组风险放行 19/25 → 18/25，正确改述被拦 4/86 → 6/86 | [同等代价下反而多一次错误](docs/studio/blind-study.md)。不能用开发回放证明普遍改善。 |
| 改提示能否得到更多忠实短稿 | 同一批 64 份新输入，正确压缩且放行 33 → 38 | [7 份改善、2 份退步](docs/studio/paired-compression.md)，不确定区间包含零。默认保留普通提问。 |
| 自主选择到底值不值 | 限一条引文时自动模式 160/192，两种固定策略为 118 和 146 | [方向选择实验](docs/studio/tool-value.md)使用构造问法和真实会议。允许查两条时，固定查首尾就能覆盖全部目标。 |

1.43 增加对称呼与说话人、时间角色、带正负号的变化率和并列指标的核对。后续试验覆盖[取句版式变化](docs/studio/council-proof.md)、[二次生成的成本](docs/studio/support-study.md)与[修正后独立验收](docs/studio/relation-retest.md)。最终 456 条输入均能回到原始行或页码。材料包括公开中文纪要、整理发言、活动记录及部分译文。判读是单一 AI 初标，结果仅适用于各自样本。

[按问题查看迭代](docs/studio/field-scorecard.html) · [复跑这些实验](docs/studio/blind-replay.md) · [检查材料来源](docs/studio/field-validation/source-trace.json)

## 下次开会前可以先查什么

打开「跨会调查」，选择项目，直接使用“核对未完成的承诺”。系统按本地任务、原始分工和后续记录选择下一步。没有关联任务时查找承诺线索。点开调查过程可以看每步所查的依据和仍然缺少的信息。另可按完整登记号或工单号追查，整个调查过程只读。

- [看一次跨会调查与工具选择实验](docs/studio/inquiry.md)。在 329 项模拟审批中，两种策略都找到了 246 项有后续通知的任务，动态选择把工具步骤从 1,645 减到 1,106。文档读取次数未减少。
- [核对模型回答里的语气和责任方](docs/studio/claim-checks.md)。同一处引用也会支持相反的字面读法。可疑说法撤下并显示原话入口，仍需人工核对。
- [按编号回查与匿名阅读试验](docs/studio/reader.md)。区分直接展示的原话、需要回看的卡片和真人处理时间。[复跑步骤](docs/studio/inquiry-replay.md)汇总模型选择、成本和失败案例。

## 先体验，再导入自己的会议

没有现成材料时，在仓库根目录使用 [uv](https://docs.astral.sh/uv/) 启动独立演练。首次会安装依赖。

```bash
uv run --frozen meeting-agent studio-tour
```

打开[演练首页](http://127.0.0.1:8002/)。在 15 场合成门店周会中，核对两家店的数字、逐处修订转写、核实跨周承诺和准备下一次评审。[查看演练步骤和界面](docs/studio/tour.md)。临时演练只在本机运行，正常停止服务后清除练习库。请勿导入真实资料。

## 启动日常工作台

在仓库根目录使用 [uv](https://docs.astral.sh/uv/) 和 Python 3.11–3.14。首次安装需要下载依赖。页面由同一服务提供，使用产品无需安装 Node.js。

```bash
uv run --frozen meeting-agent studio --offline --data-dir runtime/studio
```

打开 [本机工作台](http://127.0.0.1:8000/)。空库首先展示只读合成会议，点击“保存示例”才写入本地库。已有数据的用户请先看[备份与恢复](docs/studio/guide.md#备份和恢复)，默认的 `runtime/studio` 演练路径与历史 `runtime` 数据分开。

**试用一场会。** 在右侧提问“谁负责整理灰度用户清单？”，点击回答的时间标记。切到“纪要核对”，填入示例草稿，检查周五全量发布的说法是否已被撤销。保存示例后，核对行动项并确认，打开“行动跟进”查看任务与历史。

**复听回答。** 提问“用户灰度开放的比例是 70% 还是 80%？”，查看摘录中没有出现的数字，再点“用原问题谨慎查证”。从带时间标记的引用中切换依据，临时关联一份对应的本地录音后可复听原句。

**从录音开始。** 可选安装[本机语音模型](docs/studio/speech.md)，打开“导入会议 → 录音转写”，试听后点击开始。预览时间片段，导入后可在逐字稿中边听边改。无需云端密钥。

**修改重复的错词。** 打开“逐字稿 → 逐处校词”，填入原词和新词，可按来源和同段其他关键词缩小范围。逐处复听、勾选，再核对所有更改。详见[选择、撤销与实测](docs/studio/terms.md)。

**复核会后分工。** 粘贴[四句会后跟进示例](docs/studio/spoken-work.md)。点“核对整段”查看上下文，确认后再拟为行动。没达成承诺的提示可暂缓、恢复，不参与批量创建。

**试用标题式转写。** 将[带发言标题的示例](docs/studio/heading-sources.md)粘贴到导入框，预览时选择“按标题预览发言”。点引用里的行号可查看原标题、上下文与旁注。

**试用 Word 问答。** 在“导入文件”中选择 DOCX，核对段落和表格后保存。明确分列的问题和答复可以直接筛选，从引用展开整行。问题写在标题或编号里时可[先选配对、保存后停用或恢复](docs/studio/forum.md)。只含录制链接的文件不会自动取得录音。参看[Word 入口与边界](docs/studio/word.md)。

**试用分页资料。** “导入会议”里选“导入文件”，导入带文字层的 PDF。选“核对文字”按页补录，预览后再确认。在逐字稿点页码，或在问答依据中点“查看来源页”，可以回看导入时的文字。详见[使用限制](docs/studio/guide.md)。

**查历史原话。** 使用 Ctrl+K 或 ⌘K，按项目和日期限定范围，点关键词依据返回逐字稿。记不清原词时选择相关线索。详见[417 场会议的检索对照](docs/studio/archive-search.md)。

**试用历史汇编。** 选择[周会纪要样例](data/examples/studio-collection.md)后点“按会议拆分”。从日期、行号与原文确认三场会议和一条延期通知。可分别勾选，提交前仍能修改。

**核对书面分工。** 导入[英文列表样例](data/examples/studio-markers.md)，筛选“多人或群组”，手动选择负责人后再确认。查看[误识别和复核量](docs/studio/marked-minutes.md)。

**试用议题核对。** 导入[体验评审样例](data/examples/studio-topics.md)，问“议题1和议题2分别有什么结论？”。展开第一项复核前提，再对照刚刚获得的答案和来源。

**准备下一次讨论。** 在“会前简报”输入完整议题名，或输入 GitHub 工单号（组织/仓库#编号）。可以从同一项目补查历史记录，查看较早和最近的有日期依据。在简报中也可单独[核对早期任务](docs/studio/earlier-tasks.md)。不会访问外部链接或更改工单。详见[会前查阅范围和多议题回放](docs/studio/brief-history.md)。

**试用两场会。** 新建项目，依次导入[第一场 JSON](data/examples/studio-sample.json)和[第二场 VTT](data/examples/studio-followup.vtt)。先确认第一场的任务，给第二场填写会议日期 2026-12-26，再核对已有任务的进度。最后打开“会前简报”，查看下次需要追问的事项。

**试用分节问答。** 导入[带议程的门店周会](data/examples/studio-chapters.json)。点击第二节的“问本节”，输入“整理门店回访记录什么时候交？”。点引用查看原话如何把本周五改为下周一。切回“查整场”，确认需要满足的前置条件。导出 Markdown 时可以附分段导航。

![带章节的门店试点会议，右侧回答对应的时间标记可回看改期原话。](docs/studio/images/chapters.png)

## 真实资料暴露了什么

| 真实工作中的问题 | 对照结果 | 产品取舍 |
| --- | --- | --- |
| [同一工单跨周讨论](docs/studio/brief-history.md) | 870 份去重社区记录。以链接构造查询，复核的 258 个重复编号中，最早和最新两端都有出处由 4 增至 258。 | 先给出两端原话，遗漏的中间位置需要再查。不能证明事项已解决。 |
| [提问和回答混在一起](docs/studio/field-evaluation.md) | 354 场共 4,472 道定向问题，首条引用指向原问题的次数从 151 降至 3。 | 拆开追问并定位接续答复。只有提问时提醒继续核对。 |
| [Word 文档里的问答](docs/studio/word.md) | 31 份原件保留 5,185 个非空位置。1 张表里 23 个原问题首条命中答复从 0 到 23。 | 按原表头和整行配对。无表格的自由问答需另外判断。 |
| [数字没出现在回答中](docs/studio/typed-evidence.md) | 480 个问题，默认首条命中保持 453，谨慎模式由 316 变成 314。 | 展示完整量值和日期的缺口，保留可展开的相关线索。 |
| [文字版 PDF 被拆散](docs/studio/field-evaluation.md) | 122 份、1,780 页。中文留出组对比逐行粘贴，首条落入答复从 84/410 到 363/410。 | 还原段落并保留原页。扫描件仍需先识别文字。 |
| [录音里谁说了这句话](docs/studio/field-validation/speaker-plan.md) | 英文匿名说话人建议在开发组 38/40 符合参考，复核只有 28/71，不确定计错。 | 未采用自动标注。可复听并手动勾选同一人的多段发言。 |
| [跨场次追踪进度](docs/studio/field-evaluation.md) | 回放 315 份公开技术纪要，253 条可定位的后续状态中，能关联原任务的从 144 到 253。 | 其中 118 次允许人工核对。模拟审批，未自动修改真实任务。 |
| [回答能否带人听到相关讨论](docs/studio/recording-qa.md) | 18 场完整录音、94 个人工问题。英文专用转写上，候选排序前五在开发组多命中 3 题，复核组仍为 29/49。 | 保留首条和原顺序，用户需要时再看其他时间点。 |

这些数据来自不同的实验，有重复材料。引用落在参考范围不能证明回答正确。下载仓库后可以在浏览器直接打开[迭代案例与配对成绩](docs/studio/field-scorecard.html)或[首阶段交互报告](docs/studio/scorecard.html)。[首阶段评测](docs/studio/real-evaluation.md)与[后续现场文件回放](docs/studio/field-evaluation.md)记录样本、未解决的失败和适用条件。

## 能力与边界

**旧版导出提醒。** 1.34.0 及以前可能保留 [Markdown 独立标题里的姓名](docs/studio/heading-privacy.md)。1.31.0 及以前的遮盖预览和副本可能保留正文中的 @账号。升级后请为此类资料重新生成副本并通读。查看[处理范围和已知限制](docs/studio/account-redaction.md)。

| 场景 | 会迹如何处理 |
| --- | --- |
| 断线产生多份转写 | TXT、Markdown、SRT、WebVTT、JSON、DOCX、文字版 PDF 和 Scribe HTML 可按顺序合并，保留各文件自己的时间轴。浏览器可临时关联本地音视频。 |
| 跳到别的议题 | 显式议程优先，缺少议程时在本机估计边界。可在单节提问或回到全文查看后续更正。 |
| 说话人或术语有误 | 逐段修正或批量改名，保留原话及版本。重新计算本地摘录，旧模型结果退出当前视图。 |
| 外部纪要可能写错 | 按行查看前后更正、提议、条件、负责人、日期和不足依据。逐项选择是否采纳，导出修订稿及核对记录。 |
| 任务跟进容易重复 | 批准前预览，批量写入同一 SQLite 事务。同项目后续会议提到既有任务时，先核对再更新，保留两场来源。 |
| 下次开会前要找历史 | 按项目和议题汇集带引用的发言、项目决定、未完成与受阻任务、建议追问，列明实际查阅范围。 |
| 要逐次控制模型能看到的内容 | 浏览器默认用发言人代称，可按次补充遮盖词。预览后更改内容或模型需要重新核对，长会分段和合并沿用已审阅的材料。 |
| 资料要带走 | 提供 Markdown、TXT、JSON、VTT、日历 ICS、整库备份与恢复。分享稿默认不附会后笔记与逐条引用全文。可在本机另存遮盖副本。 |

本地模式使用原文提取、保守的中文规则和词项检索，可处理自己的转写。它有语义边界，尤其是口语省略和跨段指代。也可在本机加载经过指纹核验的 MiniLM 或 E5 重排候选。接通可选的 Bohrium 或 MiMo 服务后，可以先预览发送内容再进行语义归纳、问答和核对。模型结果进入核对流程，不能自行创建或交付任务。详见[模型和数据边界](docs/studio/guide.md#模型与数据范围)。

当前针对单机、单服务进程。未自动加入腾讯会议或飞书，没有内置声纹认人、个人账号或团队角色权限。原有飞书任务适配器仅支持单向创建与回执核对，没有做真实租户联调。无外部账号时可用转写导入、本地任务和日历文件完成流程。

## 如何验证

```bash
uv sync --frozen --extra codex
uv run --extra codex python scripts/check_studio_release.py
uv run --extra codex ruff check .
uv run --extra codex python -m scripts.public_eval.timed_report
uv run --extra codex python -m scripts.public_eval.term_report
uv run --extra codex python -m scripts.public_eval.archive_report
uv run --extra codex python -m scripts.public_eval.brief_report
uv run --extra codex python -m scripts.public_eval.backlog_report
uv run --extra codex python -m scripts.public_eval.account_report
uv run --extra codex python -m scripts.public_eval.written_report
uv run --extra codex python -m scripts.public_eval.field_scorecard
uv run --extra codex python scripts/run_refactor_offline.py --all --output reports/ci/regression.json
uv run --extra codex python scripts/evaluate_studio_actions.py --baseline docs/studio/validation/actions-0.6.0.json
uv run --extra codex python scripts/benchmark_studio_library.py
```

浏览器回归另需 Node.js 24。命令启动临时服务和数据库，走合成会议，不使用开发者的真实会议或网关密钥。

```bash
npm ci --ignore-scripts
npx playwright install chromium
npm run lint
npm run format:check
npm test
```

[首版发布验收](docs/studio/iterations.md)区分了开发集、真实模型调用、浏览器自动化和待验证的真实用户体验。固定 40 个合成场景的行动逐场匹配从 29 个提升到 40 个。在 30 场会议的同库对照中，列表请求的未压缩 JSON 总量下降 92.52%。这两项数据均有限定条件。

## 开发入口

- 新工作台使用 [FastAPI 路由与 Agent 工具](src/meeting_agent/studio/api.py)及[免构建前端](src/meeting_agent/web/studio/main.js)。版本由 Python 包统一提供给服务和界面。
- 原有证据协议、任务审批、LangGraph 工作流、检索评测和共享链接仍可用。[高级工作台](http://127.0.0.1:8000/classic)与[旧版指南](docs/product-workbench.md)保留原入口。
- [在线 API](http://127.0.0.1:8000/docs)和[冻结 OpenAPI](docs/openapi.json)描述当前接口。后续会议平台先转成统一来源事件，再走预览与确认。
