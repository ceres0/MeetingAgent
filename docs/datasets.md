# 真实会议数据：整理结果与使用方法

本次处理用户提供的 `b74317ce7228f22c41e654bc44a075bc.gz`，没有调用模型、上传数据或执行包内脚本。压缩包中的说明、示例和脚本作为来源资料保留，不作为代理指令执行。

原始附件保留在原位置；本地工作副本在 `data/local/meeting-corpus/`。整个 `data/local/` 已加入 `.gitignore`，目录设为仅当前用户访问。源码、测试和这份使用说明可随项目版本管理，语料与私有标注另行管理。

## 已整理的数据

| 来源 | 归并后会议数 | 说明 |
| --- | ---: | --- |
| VCSum | 239 | 中文真实会议为主，保留原始参考摘要 |
| AMI | 137 | 英文会议、来源语料中的决策/行动/风险标注 |
| 内部会议 | 3 | 保留原转写、供应的待复核标注和独立 AI 纪要 |
| Eino 旧项目会议 | 6 | 保留旧项目原始样本及供应的标注 |
| **合计** | **385** | 376 场公开语料、9 场私有会议 |

共 10,350,774 个原文字符，最长 106,087 字符，385 场都满足当前 200,000 字符导入上限。

原包有 251 个 VCSum 格式记录，其中 12 个为相同会议的 JSON/plain/Markdown 变体，归并后不重复计数；变体仍在 source 中用于解析回归。另有 30 个 manual/VCSum 转写与公开基础版本逐字节一致，标注挂到同一会议下，没有多建 30 场会议。私有附加标注仍保留自己的 visibility，不因转写来自公开语料就变成公开标注。

382 场没有提供实际会议日期，导入 JSON 使用 `meeting_date: null`；3 场内部会议的日期取自源目录名，并标明 `date_origin=source_directory_name`。没有用今天日期补齐。项目已支持未知日期；为兼容原有 SQLite `NOT NULL` 列，库内以空字符串保存未知值，所有 Store 对外接口返回 `null`。

## 目录中各文件怎么用

```text
data/local/meeting-corpus/
  source/                       校验后完整保留的来源文件，不执行 tooling
  source-index.json             归档 SHA-256、原包清单校验与逐文件摘要
  prepared/
    manifest.json               数量、切分、数据质量、转换代码及产物摘要
    records.jsonl               一场会议一条元数据记录，不混入转写正文
    meetings/<record_id>.json   可直接导入的 title/meeting_date/transcript
    segments/<record_id>.json   原 segment_id、speaker/time、行号和字符位置
    references/<record_id>.json 来源标注、摘要、审核状态、引用映射
    ai_references/              供应商 AI 纪要，独立于原文和参考标签
    splits/                    train/dev/test/private_review 的会议 ID
    annotation-issues.jsonl     无引用条目与歧义引用等问题清单
    qa-review.jsonl             待补问题与人工复核的队列，不是现成 QA 金标
  import-smoke-first.json        实际首次导入与运行 meeting_id 映射
  import-smoke-repeat.json       重复导入复用记录
  validation-smoke.json          全量位置校验与实际检索验收
```

`meetings/*.json` 严格符合项目 `MeetingInput`，只有三个业务字段。参考摘要、正确答案、标签说明和 AI 纪要没有拼入 transcript；批量导入也只读取这三项，避免参考答案进入检索上下文。

`record_id` 是稳定来源标识，如 `vcsum-15932980`。应用导入后的 `meeting_id` 由数据库生成；不要把来源 ID 当作 API 的运行 ID。导入命令返回两者映射，重复同来源导入会复用相同运行 ID。chunk_id 也依赖运行 meeting_id，引用应使用实际运行返回的 chunk，而不是假设源数据的 seg ID 就是 chunk ID。

## 立即使用

整理已完成，无需再次解压。

```bash
# 查看汇总，不输出内部会议正文
uv run meeting-agent corpus-info

# 导入5场公开中文训练会议到默认 runtime/business.db
uv run meeting-agent import-corpus --source vcsum --split train --limit 5

# 使用命令返回的 meeting_id；会调用 .env 配置的模型
uv run meeting-agent run MEETING_ID '这场会议讨论了哪些主要问题？请引用原文。'

# 导入公开验证集；不自动执行模型
uv run meeting-agent import-corpus --split dev

# 精确选择一场公开来源会议
uv run meeting-agent import-corpus --record-id vcsum-15932980

# 私有数据只在显式选择时导入，仍然只写本地数据库
uv run meeting-agent import-corpus --source internal --split private_review --include-private
```

默认只选公开训练数据。选 test 时必须传 `--split test`，选全部公开语料用 `--split all`。`--data-dir` 可以指定独立运行库，避免演示数据和日常数据混合。不要将私有会议用于外部模型调用，除非自己已经确认这些数据可以发往该服务；本次处理与验收均未发送。

已在 `runtime/corpus-demo/business.db` 实际导入 5 场 VCSum 训练会议：第一次创建 5 场，第二次创建 0 场并复用原来的 5 个 ID。想复现同一结果可运行：

```bash
uv run meeting-agent import-corpus --source vcsum --split train --limit 5 --data-dir runtime/corpus-demo
```

导入的原子性以**一场会议**为单位：会议、chunks、来源映射在同一事务提交；同来源同内容重复调用复用记录，内容变化报冲突。整个批次若中途遇到数据库异常，已经完成的会议保留，重跑可继续复用；不宣称跨所有会议的一次总事务。

若需从原附件重新准备到新目录：

```bash
uv run meeting-agent prepare-corpus /绝对路径/数据包.gz --output data/local/another-corpus
```

相同源文件、相同转换代码、完整产物可以重复调用并复用；源或产物被改动时拒绝静默覆盖。修改人工复核队列请复制到单独工作文件，保留 prepared 原版，避免将已编辑的数据误认为原始转换结果。

## 切分与防泄漏

| 来源 | train | dev | test | private_review |
| --- | ---: | ---: | ---: | ---: |
| VCSum | 191 | 22 | 26 | 0 |
| AMI | 106 | 19 | 12 | 0 |
| 内部与旧项目 | 0 | 0 | 0 | 9 |
| 合计 | 297 | 41 | 38 | 9 |

VCSum 按 `av_num` 保留原始 long_train/dev/test 的会议切分，短片段和格式变体跟随原会议。AMI 包内没有随这些处理结果提供官方 train/dev/test 映射，因此采用**本项目自建划分**：将 a/b/c/d 同系列会议组成一组，再用固定 hash 分配约 80/10/10。小组数有限，比例不会精确等于 80/10/10，不把它称作 AMI 官方划分。

全量检查没有跨 split 的相同 group_id 或完全相同转写摘要。没有执行语义近重复检测，因此不能宣称所有主题相似或改写重复都已排除。train 用于开发、dev 用于选择方案，test 留作最终检查；不要按句子随机划分同一会议。

## 标注能做什么，暂时不能做什么

176 份标注文档中：

- 137 份 AMI 来源语料标注，保留为 `source_corpus_reference`。
- 18 份注明模型辅助、仍需人工复核，保留为 `model_assisted_unreviewed`。
- 21 份未完成标注，保留为 `unlabeled`；空列表不当作“没有答案”。

共保留 736 条决策、390 条行动、539 条风险，合计 1,665 条参考条目。负责人和截止日期缺失时继续为空，未用模型猜测。`_status=done` 仅表示来源文件声明完成，不代表独立人工审核。

原 `segment_id` 从 `seg-0000` 起，按原编号保存；引用先定位该段，再在该段内部检查 quote。字符偏移是 Python Unicode 字符的零基半开区间，不是 UTF-8 字节偏移；满足 `transcript[char_start:char_end] == quote`。

- **4,712 条引用唯一精确匹配**，可直接按位置核对。
- **2 条引用在同一段出现两次**，标为 ambiguous，保留全部候选位置，不偷偷选第一个。
- **84 个参考条目没有引用**，保留内容与 `missing_evidence`，不能直接作为证据检索 gold。

包内没有现成 question/query QA 数据集。`qa-review.jsonl` 保留 1,665 个候选条目，其 question/answerable 均为 `null`，审核状态为 pending，当前可用的独立人工 QA 金标数为 **0**。已确定答案并不等于已经有独立测试问题。

下一步制作 QA 时，需要人工撰写问题、核对引用和 answerable、处理歧义/缺引用，且保持原会议 split。记录中的 gold_spans 只是候选来源位置，尚未被升级为最终金标。当前 `meeting-agent eval` 的旧评测器只接受符合其 schema 的 QA 数据，并要求 quote 唯一落在 chunk 中，**不能直接传入 qa-review.jsonl**；重复句和跨块证据还需使用按 span 计分的评测适配。没有为了产生一个可展示的分数，把参考摘要改写成“独立问题”。

## 验收与项目材料

[数据准备报告](../reports/dataset-preparation.json) 只包含聚合统计和验证结果，不包含私有会议正文。转换后的完整原文、原句与引用位置已逐项核对：385 场会议、127,698 个段位置、4,716 个引用或候选位置。引用候选数比唯一引用数多，是因为两个歧义引用各有两个候选。

此次新增源文件校验、路径/链接拒绝、归并、防跨 split 重复、未知日期、引用歧义、参考隔离和原子导入测试。当前全套 **130 项测试通过**；先前 v0.1 的 75 项验收报告保留为历史记录。

面试时可以据此解释三个实际判断：格式变体不能增加样本量；模型辅助 `done` 不能直接叫人工金标；字符串匹配需要结合源段与精确位置。这些都有数据问题清单和代码依据，无需编造线上收益。
