# 测评归档 r1-response-evidence-bm25 / 0001

执行状态：completed；语义审核：review_incomplete。

执行类型：real_model；fake 仅验证工程流程。

## 本轮改动

新增显式response.kind和澄清问题；以证据ID确定提取原文引用；格式修复保持答复类型。固定12题BM25诊断，Flash/6000字符/8192输出额度，v2最低事实规则与历史对照一致。

## 测评结果

计划 12 次，已记录 12 次，未运行 0 次，运行失败 0 次。
自动检查通过 11/12。

人工审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。
代理审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。

## 改进效果

本轮尚无已核验的改进效果结论；自动检查不代表语义质量。

对照文件状态：not_available。

## 失败及待核验 Case

| Case | 策略 | 状态 | 类别 |
|---|---|---|---|
| aq-v1-ami-TS3004a-02 | bm25 | awaiting_approval | semantic_review_pending |
| aq-v1-ami-IS1000d-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-849390633-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-975613836-03 | bm25 | insufficient_evidence | semantic_review_pending |
| aq-v1-vcsum-214563405-03 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-849390633-03 | bm25 | completed | semantic_review_pending |
| aq-v1-ami-ES2006b-03 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-422301629-01 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-422301629-02 | bm25 | completed | semantic_review_pending |
| aq-v1-ami-ES2006b-01 | bm25 | awaiting_approval | automatic_check_not_passed, semantic_review_pending |
| aq-v1-ami-ES2006b-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-975613836-02 | bm25 | completed | semantic_review_pending |

完整会议、模型输出、审核理由与对照细节仅保存在本地私有归档。
源码快照状态：verified。
这是不可覆盖的版本；追加审核或恢复运行会创建下一版。
