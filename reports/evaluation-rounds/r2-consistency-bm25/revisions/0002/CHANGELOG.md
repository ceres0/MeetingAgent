# 测评归档 r2-consistency-bm25 / 0002

执行状态：completed_with_failures；语义审核：agent_review_complete。

执行类型：real_model；fake 仅验证工程流程。

## 本轮改动

增加更正、矛盾、归属、类比、任务粒度的结构化审核和生成约束；沿用R1证据ID和答复类型。同12题和模型预算。

## 测评结果

计划 12 次，已记录 12 次，未运行 0 次，运行失败 1 次。
自动检查通过 8/12。

人工审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。
代理审核 12/12，严格完成 6/12（review_complete；未审核不能算成功）。

## 改进效果

严格完成7/12降至6/12；解决3题、退化4题，其中1次schema运行失败保留在分母，0次未运行。出现审核批评草稿未声称内容和澄清退化，未视为稳定改进。

对照文件状态：attached_unverified。

## 失败及待核验 Case

| Case | 策略 | 状态 | 类别 |
|---|---|---|---|
| aq-v1-ami-TS3004a-02 | bm25 | needs_review | agent_partial, automatic_check_not_passed, inappropriate_status |
| aq-v1-vcsum-975613836-03 | bm25 | failed | agent_fail, automatic_check_not_passed, inappropriate_status, missing_required_facts, runtime_failure |
| aq-v1-vcsum-214563405-03 | bm25 | completed | agent_fail, automatic_check_not_passed, inappropriate_status, missing_required_facts |
| aq-v1-vcsum-849390633-03 | bm25 | completed | agent_fail, automatic_check_not_passed, inappropriate_status, incorrect_claims, insufficient_citation_support, missing_required_facts, unsupported_claims |
| aq-v1-vcsum-422301629-01 | bm25 | completed | agent_partial, incorrect_claims, insufficient_citation_support, unsupported_claims |
| aq-v1-ami-ES2006b-02 | bm25 | completed | agent_partial, missing_required_facts |

完整会议、模型输出、审核理由与对照细节仅保存在本地私有归档。
源码快照状态：verified。
这是不可覆盖的版本；追加审核或恢复运行会创建下一版。
