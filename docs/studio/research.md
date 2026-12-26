# 会议助手产品调研与验收场景

调研日期为 2026-12-26。官方说明用来确认已提供的能力，开源社区的个案用来设计可复现的测试。没有把个案推断为腾讯会议或飞书缺少某项功能，也没有把功能对照当作用户效果研究。

## 参照产品

[腾讯会议智能回顾](https://meeting.tencent.com/support/topic/2228/index.html)把摘要、章节、时间轴与逐字稿放进同一回顾流程。[AI 小助手](https://meeting.tencent.com/support/topic/2082/)支持提问和基于会议内容的辅助操作。由此确定的基本体验是从要点回到上下文、从问题看到依据。

[飞书智能纪要帮助](https://www.feishu.cn/hc/zh-CN/articles/244959839578-在视频会议中使用智能纪要)介绍了纪要、待办、逐字稿、推送和权限控制。[飞书智能会议介绍](https://www.feishu.cn/content/article/7577317993749269689)还包含待办转任务和多场回顾。由此确定的基本体验是持续跟进，同时清楚地说明资料会发往何处。

## 从社区需求设计验收

| 来源 | 用户遇到的困难 | 本项目应通过的场景 | 范围 |
| --- | --- | --- | --- |
| [Meetily #226](https://github.com/Zackriya-Solutions/meetily/issues/226) | 不知道谁说了什么 | 说话人编号可整场改名，原标签可回看，已确认任务保留原负责人 | 使用已有说话人标注，未做声纹识别 |
| [Meetily #357](https://github.com/Zackriya-Solutions/meetily/issues/357) | 人名和术语错误传入摘要及行动 | 支持逐段校正，标明校正来源和版本，旧结论不静默沿用 | 处理转写，未接入通话中的音频 |
| [Meetily #393](https://github.com/Zackriya-Solutions/meetily/issues/393) | 断线重连后两份文件难整理 | 导入多段转写，合并出一份纪要，分别保留时间轴 | 不拼接原始音视频 |
| [Meetily #441](https://github.com/Zackriya-Solutions/meetily/issues/441) | 需要携带时间信息的完整转写 | 不经模型可导出文本，完整字幕可导出 VTT | 不猜缺失的结束时间 |
| [Meetily #878](https://github.com/Zackriya-Solutions/meetily/issues/878) | 不能确认摘要对应哪段录音 | 点击依据跳到发言，临时关联本地媒体后可定位播放 | 音视频留在当前浏览器 |

## 从声音回到原话

2026-12-27 增补。[腾讯会议录音导入](https://meeting.tencent.com/news/yyzwz20250820.html)和[飞书妙记重新识别说话人](https://www.feishu.cn/hc/zh-CN/articles/812241214493-在妙记中重新识别说话人)让会后处理也成为独立入口。参考 [sherpa-onnx 对切掉句首的反馈](https://github.com/k2-fsa/sherpa-onnx/issues/3035)、[长静音后定位偏移](https://github.com/SYSTRAN/faster-whisper/issues/125)和[静音区重复文字](https://github.com/SYSTRAN/faster-whisper/issues/436)，将听写错误、回听范围、噪声误输出和批次连续性分开验收。相关案例来自不同工具，不能推出某一商业产品的缺陷率。

## 优先解决的问题

1. 会末纠正的日期、负责人和范围常比开头讨论的候选更重要。将提议、条件、决定、已确认任务分开呈现，核对外部纪要时显示相关反证。
2. 下一次例会需要知道哪些承诺仍然有效。按项目、议题和任务状态生成有检索范围的会前简报，明确哪些是建议追问。
3. 一份转写可能来自会议平台，也可能来自人工。统一走可预览、可重放的导入协议，外部服务暂不可用时仍可完成本地流程。
4. 模型可能无法使用或回答不可靠。区分本地原文摘录和模型归纳，限制传给模型的范围，没有依据时应明确说明。只允许人工核对后创建本地任务。
