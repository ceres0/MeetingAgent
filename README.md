# 会迹 · Meeting Agent

**把会议里的决定和承诺，带到下一次会议。** 一套本地优先的中文会议助手。导入转写即可使用，支持校正发言人、带出处的问答、发布前核对、行动审批和跨会议跟进。模型服务按需开启。

[迭代案例与配对成绩](docs/studio/field-scorecard.html) · [按议题核对](docs/studio/outcomes.md) · [批量整理历史纪要](docs/studio/collections.md) · [录音转写与验证](docs/studio/speech.md) · [离线交互报告](docs/studio/scorecard.html) · [现场文件与失败回放](docs/studio/field-evaluation.md) · [首次大规模评测](docs/studio/real-evaluation.md) · [复现实验](docs/studio/reproduce.md) · [使用指南](docs/studio/guide.md) · [产品迭代与实测](docs/studio/iterations.md) · [调研依据](docs/studio/research.md) · [接入协议](docs/studio/connectors.md) · [版本记录](CHANGELOG.md)

![桌面工作台。可从决定和行动项的时间标记回看原话，右侧提供本场问答。](docs/studio/images/desktop.png)

## 直接运行

在仓库根目录使用 [uv](https://docs.astral.sh/uv/) 和 Python 3.11–3.14。首次安装需要下载依赖。页面由同一服务提供，使用产品无需安装 Node.js。

```bash
uv run --frozen meeting-agent studio --offline --data-dir runtime/studio
```

打开 [本机工作台](http://127.0.0.1:8000/)。空库首先展示只读合成会议，点击“保存示例”才写入本地库。已有数据的用户请先看[备份与恢复](docs/studio/guide.md#备份和恢复)，默认的 `runtime/studio` 演练路径与历史 `runtime` 数据分开。

**试用一场会。** 在右侧提问“谁负责整理灰度用户清单？”，点击回答的时间标记。切到“纪要核对”，填入示例草稿，检查周五全量发布的说法是否已被撤销。保存示例后，核对行动项并确认，打开“行动跟进”查看任务与历史。

**从录音开始。** 可选安装[本机语音模型](docs/studio/speech.md)，打开“导入会议 → 录音转写”，试听后点击开始。预览时间片段，导入后可在逐字稿中边听边改。无需云端密钥。

**试用分页资料。** “导入会议”里选“导入文件”，导入带文字层的 PDF。选“核对文字”按页补录，预览后再确认。在逐字稿点页码，或在问答依据中点“查看来源页”，可以回看导入时的文字。详见[使用限制](docs/studio/guide.md)。

**试用历史汇编。** 选择[周会纪要样例](data/examples/studio-collection.md)后点“按会议拆分”。从日期、行号与原文确认三场会议和一条延期通知。可分别勾选，提交前仍能修改。

**试用议题核对。** 导入[体验评审样例](data/examples/studio-topics.md)，问“议题1和议题2分别有什么结论？”。展开第一项复核前提，再对照刚刚获得的答案和来源。

**试用两场会。** 新建项目，依次导入[第一场 JSON](data/examples/studio-sample.json)和[第二场 VTT](data/examples/studio-followup.vtt)。先确认第一场的任务，给第二场填写会议日期 2026-12-26，再核对已有任务的进度。最后打开“会前简报”，查看下次需要追问的事项。

**试用分节问答。** 导入[带议程的门店周会](data/examples/studio-chapters.json)。点击第二节的“问本节”，输入“整理门店回访记录什么时候交？”。点引用查看原话如何把本周五改为下周一。切回“查整场”，确认需要满足的前置条件。导出 Markdown 时可以附分段导航。

![带章节的门店试点会议，右侧回答对应的时间标记可回看改期原话。](docs/studio/images/chapters.png)

## 真实资料暴露了什么

首阶段覆盖 **932 场去重公开会议、讨论、发布会和技术文字会议**，另测 6,892 个市议会议题片段。137 场角色扮演与合成回归分开。下载并用浏览器打开[交互报告](docs/studio/scorecard.html)可以离线切换指标和来源。

第一轮在 15 场学术组和委员会的 115 道留出问题上，前五处引用至少一条落在标注区间的从 **71 题增至 87 题**。可选本机语义增强为 88 题。首位命中分别为 52、60 和 67 题。用户仍需要回看上下文，位置命中不代表答案正确。

第二轮新取了 120 场技术文字会议。对两个版本提出的 82 段无标记候选做隐藏版本的助手复核，11 条试探性表态里仍在行动区的从 11 条降至 2 条，另有 3 条较明确的承诺也被降到复核区。完整记录包含数据重叠、退步、模型失败和待验证项目。详见[现场文件与失败回放](docs/studio/field-evaluation.md) · [首次大规模评测](docs/studio/real-evaluation.md)。

1.13 新增的 23 场独立领域发布会中，谨慎查证让 193 个构造的错会问题多拒答 29 个，但 203 道原问题里也少找回 16 道。可以在右侧切换“谨慎查证”，检查百分比、引号术语和版本号等是否出现在返回的依据中。

1.14 用额外 41 场、860 道中文提问检查长问题漏答，首条命中从 296 到 302，错会拒答维持 454/478。1.15 用 1,113 条真实原句构造 2,646 个单点改动，2,493 个能给出与原句一致的修订。真实改述、跨段拼接和未命中的原因见[分组评测](docs/studio/field-evaluation.md)。

1.16 对照了有无原提问两种情况。354 场里保留 4,472 个原问题时，误把提问放在回答首位的次数从 151 次降至 3 次。拿掉原问题检索，新增繁体组仍有 69/101 题未找到可展示依据。[查看条件与失败案例](docs/studio/field-evaluation.md)。

1.17 可以从文字版 PDF 直接导入。对 122 份中英文会议资料、1,780 页进行交叉检查。留出组的原问题在英文资料中有 731/782、中文有 363/410 首条落到对应答复。完整条件和误选文件见[分页评测](docs/studio/field-evaluation.md)。

1.18 用 315 份带正文的公开网页检查分工与登记。隐藏机器回执后，320 条有独立回执可核对的行动里，昵称匹配从 239 增到 313。实际使用中已有回执的项目会从批量建任务中排除，默认登记期限也不自动带入。详见[评测与复核负担](docs/studio/field-evaluation.md)。

1.19 把跨会登记记录带回同项目里的原任务。按日期回放上面 315 份文件，模拟审批与后续状态核对。能找到原任务的关闭事件从 144/253 增到 253/253，其中 118 次开放手动核对入口。不会把关闭直接当成完成。

## 能力与边界

| 场景 | 会迹如何处理 |
| --- | --- |
| 断线产生多份转写 | TXT、Markdown、SRT、WebVTT、JSON、文字版 PDF 和 Scribe HTML 可按顺序合并，保留各文件自己的时间轴。浏览器可临时关联本地音视频。 |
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
