# v0.1 实际验收记录

日期：2026-09-10。平台：macOS arm64，Python 3.13.3。机器可读记录见 [verification.json](../reports/verification.json)，锁定依赖见 [uv.lock](../uv.lock)。

## 工程验收

| 检查 | 实际结果 |
| --- | --- |
| `pytest -q` | **75 passed**，3.41 秒；包含真实 spawn 双进程竞争测试 |
| `ruff check .` | All checks passed |
| `meeting-agent demo` | 成功；重建实例后审批完成，重复批准后仍为 2 项本地任务 |
| 独立边界审查与定向复验 | 配置异常脱敏、非 ASCII 认证头、事件游标溢出、provider 真实 HTTP 字段均已修复并复验 |
| 原始配置保护 | 未修改原 `.env`；生成源码/文档/报告扫描未发现实际密钥值 |
| OpenAPI | 已从 FastAPI 实例导出 [openapi.json](openapi.json) |
| 真实 HTTP 启动 | 离线服务在 127.0.0.1:8765 启动，`/health` 返回 ok，`/docs` 返回 HTTP 200 |

测试输出有一个上游 Starlette TestClient 对 AnyIO BlockingPortal 别名的弃用警告，不影响此次结果；没有为了消除提示屏蔽警告。

回归覆盖请求幂等、同 key 异输入冲突、跨工作区隔离、非法引用与字段、缺 owner、QA 无写入、拒绝/重复/反转审批、事务中途失败整体回滚、任务 commit 后 checkpoint 失败重放、最终 checkpoint 与业务展示对齐、模型错误与同 run retry、两个实例/进程竞争，以及 HTTP 序列化兼容。

工程测试使用受控模型触发分支，不是 LLM 准确率。实例重建、受控异常和进程竞争不等于已经测试所有时刻的 SIGKILL、断电或磁盘损坏。

## 检索诊断

固定 6 场合成会议、36 问；30 个有答案、6 个无答案。两策略同为最多 3 chunks、1800 原文字符，query 为原问题，不使用 LLM 规划或 gold 扩词。

| 指标 | Head | BM25 |
| --- | ---: | ---: |
| 有答案 Recall@3 | 70.00% | 96.67% |
| 全部必需证据齐全 | 18/30 | 29/30 |
| 决定变更新旧证据齐全 | 0/6 | 6/6 |
| 无答案检索返回空 | 0/6 | 1/6 |

报告：[retrieval-eval.json](../reports/retrieval-eval.json)。完整分母、源码摘要和 `rag-03` 失败分析见 [evaluation.md](evaluation.md)。此数据不支持“回答准确率 96.67%”或生产收益表述。

## 真实 DeepSeek 验收

最终运行使用现有 `.env` 的 `deepseek-v4-pro`、thinking enabled、reasoning_effort high；应用默认输出额度 8192。只发送仓库的合成示例，无旧项目会议数据，也没有批准真实模型的提案或发送外部通知。

| 样例 | 最终状态 | 本次时延 | 已知 input / output tokens |
| --- | --- | ---: | ---: |
| 最初建议与最终决定变更 | completed | 21.87 秒 | 1765 / 1593 |
| 两项确认行动、负责人、日期 | awaiting_approval | 36.12 秒 | 1761 / 2499 |
| 未讨论预算拒答 | insufficient_evidence | 6.96 秒 | 1747 / 418 |

**三例断言通过**；本轮每例两个模型调用，共六次，未发生网络/格式重试，响应均 stop。未计算费用，因为这里没有绑定经核实的价格和完整供应商账单。token 是响应报告的用量，包含模型计入 completion 的推理消耗。

这只是三个公开合成样例的兼容与业务 smoke：不是盲测、不是稳定性 SLA，也不构成延迟或准确率分布。断言主要检查状态、关键字段和关键词，语义仍需阅读引用与回答核对。

保留三份记录：

1. [最初报告](../reports/live-smoke-before-provider-fix.json)：三例内容断言通过，但发现 LC 输出参数改名及一次网络重试，用量部分未知。
2. [修正字段后的 4096 报告](../reports/live-smoke-budget-4096.json)：行动生成失败后停止，未继续花费调用预算；当时通用错误捕获没有足够细节证明具体异常类型。
3. [最终 8192 报告](../reports/live-smoke.json)：补齐 SDK 截断/用量处理后全部通过；不能把单次成功因果归结为提高额度。

这条过程本身是评测和可观测性改进的证据，详见 [开发复盘](development-retrospective.md)。失败报告没有删除或篡改为成功。

## 明确没有完成的范围

- 生产部署、真实用户流量、吞吐/并发 SLA；图执行当前单机串行。
- 真实脱敏会议的独立盲测、语义蕴含判分、embedding/hybrid/reranker 消融。
- 外部飞书/Jira/邮件等执行、远端幂等与对账。
- ASR、定制前端、长期对话记忆、后台队列、在线 checkpoint 迁移。
- GitHub Actions 已提供配置，但尚未在远程仓库执行；本机使用同类命令验证。

当前交付的是完整可运行且边界明确的 v0.1 个人项目。不要把后续路线写成已实现能力，也不要把 AI 协作生成的内容直接写成自己已经亲历的经历。
