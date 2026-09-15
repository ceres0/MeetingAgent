# 测评归档 r2-consistency-bm25 / 0001

执行状态：completed_with_failures；语义审核：review_incomplete。

执行类型：real_model；fake 仅验证工程流程。

## 本轮改动

延续R1显式答复类型和证据ID引用；增加更正、矛盾、主体/接收者、类比和任务粒度审核issues，非空问题触发有界修复；加强最低充分回答。相同12题BM25/v2评分，检索算法与模型预算未变。

## 测评结果

计划 12 次，已记录 12 次，未运行 0 次，运行失败 1 次。
自动检查通过 8/12。

人工审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。
代理审核 0/12，严格完成 0/12（review_incomplete；未审核不能算成功）。

## 改进效果

本轮尚无已核验的改进效果结论；自动检查不代表语义质量。

对照文件状态：not_available。

## 失败及待核验 Case

| Case | 策略 | 状态 | 类别 |
|---|---|---|---|
| aq-v1-ami-TS3004a-02 | bm25 | needs_review | automatic_check_not_passed, semantic_review_pending |
| aq-v1-ami-IS1000d-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-849390633-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-975613836-03 | bm25 | failed | automatic_check_not_passed, runtime_failure, semantic_review_pending |
| aq-v1-vcsum-214563405-03 | bm25 | completed | automatic_check_not_passed, semantic_review_pending |
| aq-v1-vcsum-849390633-03 | bm25 | completed | automatic_check_not_passed, semantic_review_pending |
| aq-v1-ami-ES2006b-03 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-422301629-01 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-422301629-02 | bm25 | completed | semantic_review_pending |
| aq-v1-ami-ES2006b-01 | bm25 | awaiting_approval | semantic_review_pending |
| aq-v1-ami-ES2006b-02 | bm25 | completed | semantic_review_pending |
| aq-v1-vcsum-975613836-02 | bm25 | completed | semantic_review_pending |

完整会议、模型输出、审核理由与对照细节仅保存在本地私有归档。
源码快照状态：verified。
这是不可覆盖的版本；追加审核或恢复运行会创建下一版。
