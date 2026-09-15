# 每轮测评归档

每个实验使用独立 `round_id`。归档记录冻结输入、运行结果、失败 Case、改动说明和改进效果；未完成、未审核或运行失败也必须留下记录。归档不会把自动检查或代理判断变成人工验收。

当前归档模块适用于 `schema_version=2` 的 Agent 端到端测评报告。本轮真实 Agent 测评通过 `validate_model.py` 的归档入口接入；这不代表所有历史工具已自动覆盖。检索评测与检索 CI 继续保留各自的原有报告/构件，不能直接把它们作为本模块的端到端报告导入。

## 存放位置

| 位置 | 内容 |
|---|---|
| `data/local/evaluation-archives/<round_id>/revisions/0001/` | 完整报告、会议数据、模型输出、配置、指定源码快照、审核、失败理由及对照材料；保持本地，不提交 |
| `reports/evaluation-rounds/<round_id>/revisions/0001/` | 可提交的 `manifest.json`、`CHANGELOG.md`；仅摘要、Case ID、失败类别与 hash |
| `reports/evaluation-rounds/<round_id>/latest.json` | 最新版本指针 |
| `reports/evaluation-rounds/README.md` | 全部轮次索引 |

版本目录不可覆盖。相同输入重复归档返回原版本；恢复运行或补充审核创建下一版本。数据集、配置、源码声明 hash 或测评计划改变必须使用新 `round_id`。公开索引可以更新，已封存版本保持不变。

Runner 在任何模型工厂或生成调用之前先冻结计划并归档，验证该轮输入身份，再恢复执行。因此正常运行会留下计划版和结果版，中断恢复可追加更多阶段版本。每个 runner 轮次使用不可覆盖的私有 `producer-origin.json` 绑定规范化报告路径，同一轮换输出路径会提前拒绝。手动导入且没有 runner origin 的历史轮次只能补充归档/审核；若要生成新结果，应使用新 `round_id`。

## 归档一次运行

在项目根目录执行：

```bash
PYTHONPATH=src .venv/bin/python scripts/archive_evaluation.py \
  --report data/local/current-evaluation.json \
  --dataset data/local/current-dataset.json \
  --round-id r1-response-contract \
  --source-snapshot data/local/evaluation-staging/r1/source \
  --change-note '增加显式答复类型与原文引用提取；检索设置保持冻结' \
  --effect-note '执行已结束，等待独立语义复核；尚不能认定模型质量提升'
```

`--source-snapshot` 必须指向运行前冻结的源码目录，默认只选报告 `source_sha256` 中的文件，逐项验证 hash。可用多个 `--source-file` 显式增加 `.py`、`.yml`、`.yaml` 文件。不会扫描整个工作区，不读取 `.env`、数据库、密钥或无关文件。若历史源码不可恢复，省略快照并保留 `unavailable`；不能拿当前源码冒充历史版本。

执行中断时同样归档现有报告；`--failure-reason` 将本次尝试标记为 `failed`，具体错误仅留私有目录。没有报告的启动失败由调用方先保存有效的计划报告。`planned`、`partial`、`failed`、`completed_with_failures` 与 `completed` 分开记录；执行完成不等于审核通过。

## 追加审核与对照

```bash
PYTHONPATH=src .venv/bin/python scripts/archive_evaluation.py \
  --report data/local/current-evaluation.json \
  --dataset data/local/current-dataset.json \
  --round-id r1-response-contract \
  --source-snapshot data/local/evaluation-staging/r1/source \
  --annotations data/local/current-imported-annotations.json \
  --comparison data/local/r0-r1-comparison.json \
  --change-note '增加显式答复类型与原文引用提取；检索设置保持冻结' \
  --effect-note '填写同一评分口径下的配对结果、修复/退化数量及剩余失败；说明审核来源和局限'
```

审核文件必须已经通过 `review_agent_eval.py import` 导入规范化，且匹配精确的报告与输出指纹。工具重新计算语义摘要，拒绝过期或来源不一致的审核。额外 `--review-summary` 只是保存材料，不能覆盖重新计算的分数。

归档同时冻结用于计算本版摘要的评分实现，记录 `scoring_source_sha256`。历史基线使用当时的评分实现导入；如果以后用新评分器复算，应创建独立版本，说明口径变化，不能改写原版本。已有历史基线见 [R0 归档](../reports/evaluation-rounds/r0-baseline-20260914/README.md)。

只重评旧输出时，报告应声明 `provenance.historical_rescore_only=true`。归档将执行类型记为 `historical_rescore`，明确 usage/latency 复用历史生成数据，本轮新增生成调用及输入/输出 token 均为 0；旧用量和耗时仍按原值留存，不能重复计入新的 API 消耗。普通评测的新增调用数不由归档工具猜测，未提供的值保持未知。

每版的 usage/latency 都是该报告的累计生成记录，`usage_aggregation_scope=cumulative_for_report`；不能把计划版、结果版、补审版的相同用量相加。归档本身不调用生成模型，`archive_operation_generation_calls=0`。这个字段描述归档操作，与报告里实际历史生成用量是不同范围。

模型 raw 响应或额外诊断可通过多个 `--attachment NAME=PATH` 附加。只接受明确指定的 `.json`、`.jsonl`、`.md` 文件，始终存于私有归档。附件内容、配置 URL、会议原文、问题、模型回答与审核理由均不进入公开摘要。`--change-note`、`--effect-note` 是调用者明确选择公开的文字，应写变更和结果，不放原文或凭证。

## 每轮记录口径

1. 改动前冻结输入、配置、源码与计划；记录版本和待修复的 Case ID。
2. 保存完整分母，包括未运行和运行失败；记录自动、工程、人工及代理指标，禁止混用。
3. 失败队列分别标出运行失败、自动检查未通过、待审核、事实遗漏、错误断言、无依据断言、引用不足和状态错误。待审核不是已证明的产品缺陷。
4. 在相同评分口径与相同样本上记录修复、退化、未改变的 Case，另列耗时和 token。改变 rubric 后的分数不能直接作为模型改进。
5. 追加审核/对照版本，写清效果结论和剩余失败。对照文件默认标记 `attached_unverified`；归档工具验证文件关联和保存过程，不认证实验设计或宣称显著提升。

Python API 返回 `round_id`、`revision_id`、`status`、`review_status`、`archive_dir`、`summary_dir`、`manifest_path`、`summary_path`、`created`。归档失败应由调用方显式报错，不应影响已保存的测评报告，也不能静默伪装成归档成功。
