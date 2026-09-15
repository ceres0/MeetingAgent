# 测评归档 r0-calibrated-bm25-12 / 0001

执行状态：completed；语义审核：review_incomplete。

执行类型：historical_rescore；fake 仅验证工程流程。

## 本轮改动

历史同输入重评：抽取原72次中的12个BM25结果，以v2最低事实和可选背景规则重新审核；没有新增模型生成。原R0分数保持不变。

## 测评结果

计划 12 次，已记录 12 次，未运行 0 次，运行失败 0 次。
自动检查通过 11/12。

本轮仅重评历史输出：归档内 usage 和 latency 均复用旧生成记录。本轮新增生成调用 0 次、输入/输出 token 0，不计为新增 API 用量；历史实际记录保持原值。

人工审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。
代理审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。

## 改进效果

评分校准与实现改进分开记录；语义审核待完成。历史usage/latency仅复用，不重复计新API用量。

对照文件状态：not_available。

## 失败及待核验 Case

| Case | 策略 | 状态 | 类别 |
|---|---|---|---|
| aq-v1-ami-TS3004a-02 | bm25 | needs_review | automatic_check_not_passed, semantic_review_pending |
| aq-v1-ami-IS1000d-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-849390633-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-975613836-03 | bm25 | insufficient_evidence | semantic_review_pending |
| aq-v1-vcsum-214563405-03 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-849390633-03 | bm25 | completed | semantic_review_pending |
| aq-v1-ami-ES2006b-03 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-422301629-01 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-422301629-02 | bm25 | completed | semantic_review_pending |
| aq-v1-ami-ES2006b-01 | bm25 | awaiting_approval | semantic_review_pending |
| aq-v1-ami-ES2006b-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-975613836-02 | bm25 | completed | semantic_review_pending |

完整会议、模型输出、审核理由与对照细节仅保存在本地私有归档。
源码快照状态：verified。
这是不可覆盖的版本；追加审核或恢复运行会创建下一版。
