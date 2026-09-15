# 检索证据损失诊断（2026-09-14）

历史 Hybrid 的 **20/24 候选证据齐全，进入最终上下文后为 14/24**，已经定位到六个具体问题、16 段丢失的标注证据。逐次重放表明，支持这些证据的 chunk 在被考虑时都因**剩余字符预算不足**被跳过；这不等于已经证明增加预算是最佳生产策略。

分析输入为 `reports/hybrid-retrieval-cpu-v1.json` 和本机原始 fixture `data/local/meeting-corpus/evaluation/hybrid-qa-v1.json`。先核验 transcript SHA256，用报告中的 runtime meeting ID 重建 source chunk，再用原文字符区间并集计算覆盖。108 个检索臂的重放结果均与历史报告和当前 `pack_context` 一致，之后才记录预算拒绝原因。窗口合并后的新 ID、跨 chunk 的证据和不连续区间均按原文位置处理。

完整机器报告：[`packing-diagnosis.json`](../reports/evaluation-improvement/packing-diagnosis.json)。其中保留每个问题/模式的 source span、候选完成排名、实际缺失区间、每次候选选择前剩余预算、邻接片段占用和未知项。默认不把会议原文加入版本控制；需要阅读原文时，可用下方命令生成带引用的本地报告。

## 六例损失

以下均为 Hybrid，统一预算 6000 字符、最多 6 个窗口。排名指覆盖该证据所需的最晚候选排名；跨 chunk 的证据可能需要多个候选。

| 问题 | 分组 | 最终字符 / 窗口 | 丢失 span 数 | 证据所需排名 | 选中邻接字符 |
|---|---|---:|---:|---|---:|
| hqa-dev-ami-ES2005d-01 | dev | 5972 / 5 | 4 | 10、13、17 | 1747 |
| hqa-dev-ami-TS3010c-01 | dev | 5924 / 5 | 2 | 7、12 | 1640 |
| hqa-dev-vcsum-203146017-02 | dev | 5587 / 5 | 4 | 10 | 0 |
| hqa-dev-vcsum-205917058-02 | dev | 5694 / 6 | 3 | 10 | 0 |
| hqa-test-ami-ES2012d-02 | test | 5960 / 5 | 2 | 12、13 | 0 |
| hqa-test-ami-TS3005c-01 | test | 5903 / 5 | 1 | 19 | 0 |

例如 ES2005d 第 2 段证据位于原文 `[10192,10266)`，支持 chunk 排第 13，长度 894 字符。它在打包优先队列排第 14，被考虑时只剩 28 字符，因此跳过。第 4 段证据跨两个 chunk，不能只凭其中一个片段命中就算完整覆盖。

六例中四例没有选中邻接片段。因此不能笼统地将损失归因于“邻接挤占”。预算不足是这次选择过程中的直接拒绝原因；上游排名、整块选择策略和预算共同决定哪些内容先进入上下文。该结果没有评价回答是否正确，也没有证明未标注的其他片段不能回答问题。

## 已运行的开发集实验

只对历史 **dev** 做两项预先固定、无需 gold 排序的通用对照。候选排序和问题保持原样，标注只在选择完成后评分。历史 test 只做重放诊断，没有运行这两项对照。

| 检索模式 | 原策略：6000 字符 | 保留时间锚点，关闭邻接优先 | 预算提高到 9000 字符 |
|---|---:|---:|---:|
| BM25（controlled） | 6/12 | 6/12 | 7/12 |
| Dense | 3/12 | 3/12 | 6/12 |
| Hybrid | 5/12 | 5/12 | 7/12 |

分母是 dev 中 12 个有答案问题，数值是**最终上下文找齐标注证据的问题数**。Hybrid 关闭邻接优先没有恢复任何丢失 span；增加预算恢复了 8 个 span，让两题从证据不全变成齐全。后者尚未测真实模型回答、token 与时延，不能直接称为 Agent 效果提升。

## 下一轮实验优先级

1. 在端到端入口比较 6000 与 9000 字符，冻结模型、prompt、候选和问题；测人工审核的任务成功率、无依据断言、token 和端到端时延。将预算增加的收益与成本一起判断。9000 是本轮固定消融点，不是已经选定的最佳值。
2. 在开发集考察通用重排或按问题方面分配预算，目标是让当前排第 7–19 的必要片段有机会进入上下文。若引入 reranker，记录其模型版本和额外时延。不得按 gold span 提前排序后报告为检索收益。
3. 再研究整块打包与相关句窗口；保留原文位置和必要邻接语境，回归跨段数字修正、指代和否定。当前证据不支持先把“关闭邻接”作为默认修复。
4. 这些历史题已被检查，应作为开发或回归材料；新的生产选择必须在独立、未用于调整的人工核验 holdout 上验证。现有 fixture 是 agent-authored/source-checked，不能称为独立人工金标。

以上只生成诊断和开发集离线对照，未修改生产检索或默认上下文策略。

## 运行与归因边界

```bash
PYTHONPATH=src .venv/bin/python scripts/analyze_agent_eval.py \
  --report reports/hybrid-retrieval-cpu-v1.json \
  --dataset data/local/meeting-corpus/evaluation/hybrid-qa-v1.json \
  --output reports/evaluation-improvement/packing-diagnosis.json

# 含原文的详细版本放在被 gitignore 排除的本地目录。
PYTHONPATH=src .venv/bin/python scripts/analyze_agent_eval.py \
  --report reports/hybrid-retrieval-cpu-v1.json \
  --dataset data/local/meeting-corpus/evaluation/hybrid-qa-v1.json \
  --include-quotes \
  --output data/local/meeting-corpus/evaluation/packing-diagnosis-with-quotes.json
```

同一命令支持新 `schema_version=2` 端到端报告。若使用已经导入的语义审核 JSON，可加 `--annotations PATH`：验证原报告摘要、输出指纹和审核来源后，才将人工确认的缺漏与完整上下文结合，标记 `generation_omission`。不修改原始报告。

Python 入口为 `diagnose_case(row, transcript=..., chunks=..., semantic_review=...)` 和 `analyze_report(report, dataset, annotations=...)`。标签分为 `provider`、`runtime`、`retrieval_missing`、`context_loss`、`generation_omission`、`validation`、`review`、`execution`；它们可以同时出现。没有候选遥测、原文版本不符、重复引用无法定位、没有人工语义审核时保留 `unknowns`，不把关键词未命中或模型自评直接当作事实错误。

测试覆盖跨窗口证据合并、区间缺口、重复引用、来源版本/范围错配、事件回放、人工审核来源与过期指纹、预算拒绝归因、test 不运行消融，以及 gold 变化不影响打包决策。
