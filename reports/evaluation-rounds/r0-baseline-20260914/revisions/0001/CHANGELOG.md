# 测评归档 r0-baseline-20260914 / 0001

执行状态：completed；语义审核：agent_review_complete。

## 本轮改动

历史冻结基线，无本轮改动；原严格rubric、代理复核，人审未完成

## 测评结果

计划 72 次，已记录 72 次，未运行 0 次，运行失败 0 次。
自动检查通过 68/72。

人工审核 0/72，严格完成 0/72（review_incomplete；未审核不能算成功）。
代理审核 72/72，严格完成 41/72（review_complete；未审核不能算成功）。

## 改进效果

基线记录：72次真实运行，代理严格完整41/72，非完整31次（29 partial、2 fail），涉及15题；BM25 14/24、Dense 12/24、Hybrid 15/24。没有本轮改进可归因；Human审核0/72。

对照文件状态：attached_unverified。

## 失败及待核验 Case

| Case | 策略 | 状态 | 类别 |
|---|---|---|---|
| aq-v1-ami-ES2003d-01 | bm25 | completed | agent_partial, insufficient_citation_support, missing_required_facts |
| aq-v1-ami-ES2003d-01 | hybrid | completed | agent_partial, missing_required_facts |
| aq-v1-ami-ES2003d-01 | dense | completed | agent_partial, missing_required_facts |
| aq-v1-ami-ES2003d-02 | hybrid | completed | agent_partial, insufficient_citation_support |
| aq-v1-ami-ES2003d-03 | dense | insufficient_evidence | agent_partial, missing_required_facts |
| aq-v1-ami-ES2003d-03 | hybrid | insufficient_evidence | agent_partial, missing_required_facts |
| aq-v1-ami-ES2006b-03 | dense | completed | agent_partial, inappropriate_status, incorrect_claims, insufficient_citation_support, missing_required_facts, unsupported_claims |
| aq-v1-ami-ES2006b-03 | bm25 | completed | agent_partial, missing_required_facts |
| aq-v1-ami-ES2006b-03 | hybrid | completed | agent_partial, incorrect_claims, insufficient_citation_support, missing_required_facts, unsupported_claims |
| aq-v1-ami-IS1000d-01 | hybrid | completed | agent_partial, missing_required_facts |
| aq-v1-ami-IS1000d-02 | hybrid | needs_review | agent_partial, automatic_check_not_passed, inappropriate_status, incorrect_claims, insufficient_citation_support, unsupported_claims |
| aq-v1-ami-IS1000d-02 | bm25 | completed | agent_partial, incorrect_claims, insufficient_citation_support, missing_required_facts, unsupported_claims |
| aq-v1-ami-IS1000d-02 | dense | needs_review | agent_partial, automatic_check_not_passed, inappropriate_status |
| aq-v1-ami-IS1000d-03 | dense | completed | agent_partial, insufficient_citation_support |
| aq-v1-ami-IS1000d-03 | bm25 | completed | agent_partial, insufficient_citation_support |
| aq-v1-ami-TS3004a-02 | hybrid | awaiting_approval | agent_partial, missing_required_facts |
| aq-v1-ami-TS3004a-02 | bm25 | needs_review | agent_partial, automatic_check_not_passed, inappropriate_status, missing_required_facts |
| aq-v1-ami-TS3004a-02 | dense | awaiting_approval | agent_partial, missing_required_facts |
| aq-v1-vcsum-422301629-01 | bm25 | completed | agent_partial, incorrect_claims, insufficient_citation_support, unsupported_claims |
| aq-v1-vcsum-422301629-01 | dense | completed | agent_partial, incorrect_claims, insufficient_citation_support, unsupported_claims |
| aq-v1-vcsum-422301629-02 | dense | completed | agent_partial, insufficient_citation_support, missing_required_facts |
| aq-v1-vcsum-214563405-01 | bm25 | completed | agent_partial, missing_required_facts |
| aq-v1-vcsum-214563405-01 | dense | completed | agent_partial, insufficient_citation_support, missing_required_facts |
| aq-v1-vcsum-214563405-03 | bm25 | completed | agent_partial, inappropriate_status, missing_required_facts |
| aq-v1-vcsum-214563405-03 | hybrid | completed | agent_partial, insufficient_citation_support |
| aq-v1-vcsum-214563405-03 | dense | completed | agent_partial, inappropriate_status, missing_required_facts |
| aq-v1-vcsum-975613836-03 | dense | completed | agent_partial, automatic_check_not_passed, inappropriate_status |
| aq-v1-vcsum-849390633-02 | bm25 | completed | agent_partial, insufficient_citation_support |
| aq-v1-vcsum-849390633-03 | bm25 | completed | agent_partial, inappropriate_status, missing_required_facts |
| aq-v1-vcsum-849390633-03 | dense | completed | agent_fail, inappropriate_status, incorrect_claims, insufficient_citation_support, missing_required_facts, unsupported_claims |
| aq-v1-vcsum-849390633-03 | hybrid | completed | agent_fail, inappropriate_status, incorrect_claims, insufficient_citation_support, missing_required_facts, unsupported_claims |

完整会议、模型输出、审核理由与对照细节仅保存在本地私有归档。
源码快照状态：verified。
这是不可覆盖的版本；追加审核或恢复运行会创建下一版。
