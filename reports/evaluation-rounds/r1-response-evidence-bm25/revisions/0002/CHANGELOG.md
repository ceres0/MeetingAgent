# 测评归档 r1-response-evidence-bm25 / 0002

执行状态：completed；语义审核：agent_review_complete。

执行类型：real_model；fake 仅验证工程流程。

## 本轮改动

新增显式response.kind和澄清问题；模型选择证据ID，程序确定提取原文；格式修复保持答复类型。12题BM25固定诊断、同v2评分。

## 测评结果

计划 12 次，已记录 12 次，未运行 0 次，运行失败 0 次。
自动检查通过 11/12。

人工审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。
代理审核 12/12，严格完成 7/12（review_complete；未审核不能算成功）。

## 改进效果

严格完成由同口径历史对照5/12到7/12；解决5题、退化3题。澄清和引用复制改善，但新增任务拆分、类比归属与提交对象错误，午餐更正仍失败。仅诊断，不是生产提升证明。

对照文件状态：attached_unverified。

## 失败及待核验 Case

| Case | 策略 | 状态 | 类别 |
|---|---|---|---|
| aq-v1-ami-ES2006b-03 | bm25 | completed | agent_partial, inappropriate_status, missing_required_facts |
| aq-v1-vcsum-422301629-01 | bm25 | completed | agent_partial, incorrect_claims, insufficient_citation_support, unsupported_claims |
| aq-v1-vcsum-422301629-02 | bm25 | completed | agent_partial, incorrect_claims, insufficient_citation_support, unsupported_claims |
| aq-v1-ami-ES2006b-01 | bm25 | awaiting_approval | agent_partial, automatic_check_not_passed |
| aq-v1-ami-ES2006b-02 | bm25 | completed | agent_partial, incorrect_claims, insufficient_citation_support, missing_required_facts, unsupported_claims |

完整会议、模型输出、审核理由与对照细节仅保存在本地私有归档。
源码快照状态：verified。
这是不可覆盖的版本；追加审核或恢复运行会创建下一版。
