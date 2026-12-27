# 真实资料有问题时，如何保住盲测

[事前方案](field-validation/council-plan.md) · [版式问题的处置记录](field-validation/council-layout-plan.md) · [有效输入](field-validation/council-layout.json) · [各批输入回查](field-validation/source-trace.json) · [复跑](blind-replay.md)

## 一次应计入结果的采集失败

从[联合国数字图书馆](https://digitallibrary.un.org/)找出 [87 份公开中文逐字记录](field-validation/council-selection.json)。其中含其他语言发言的正式中文译文，不能代表全部为中文原声的日常会议。固定会议编号及[文件指纹](field-validation/council-archive.json)后下载，2 份找不到完整句，21 份候补，64 份各一处发言进入初次生成。按文档分配模型，每份原提示与压缩提示各一次。

首次取句参考了[第 9717 次会议的双栏版面](https://digitallibrary.un.org/record/4062174/files/S_PV.9717-ZH.pdf)，这份排版样例不在评测中。最初读到八份隐藏列时，有五份原话明显断裂。在打开任何分数前，回查[第 9919 次会议第 18 页](https://digitallibrary.un.org/record/4083197/files/S_PV.9919-ZH.pdf#page=18)，发现新版式有单栏正文。把单栏剪成左右两边后，换行时接上了下一行的半句话。单看句号、字符数和页眉编号都无法发现这个问题。

| 核对项 | 首次采集 | 修复版 |
|---|---:|---:|
| 原文可在所在页连续找到 | 33/64 | 64/64 |
| 可评的两版输出 | 66/128 | 128/128 |
| 需要隔离的损坏输入对应输出 | 62 | 0 |
| 带原定语气线索的片段 | 32 | 34 |
| 改换文件或页码 | 0 | 0 |

1. [先提交处置约定](https://github.com/ceres0/MeetingAgent/commit/83c0a3e)。对全部 64 个片段检查完整页面上的连续子串。PDFium 取全宽正文及中央、两边文字，另用 PDFMiner 读取字符坐标，独立判断是否存在栏间空白。样本范围止于本页，不允许把跨栏、跨页的碎片拼成句子。
2. [检查结果](https://github.com/ceres0/MeetingAgent/commit/3cacd9f)中，2024 年 33 份均能在两个解析器中复现，保留原始模型输出、分配身份、解码顺序和[首次判读](field-validation/council-first-reading.json)。两列初次返回的完整摘要受保护。2025 年 31 份均无法复现，作为取句失败隔离。仍按相同会议、页码和生成模型，用全栏正文选取另一处连续原句，两个解析器都必须逐字支持。只为这 31 份重做 62 条模型生成。复核时核验原有 66 条返回值与计时未变。没有按回答好坏替换文件。
3. [全量回查](https://github.com/ceres0/MeetingAgent/commit/37e6808)扩大到本轮所有语义组。225 处按固定原始行号核对，95 处企业问答由 PDFium 在原页独立核对，64 处联合国发言另有 PDFMiner 校验。只略去空白后，384 处全部能连续找到。正文可定位不等于片段能代表整场会议，日期和文号不同也不能证明所有参会者独立。

年度与版式在这批数据上完全重合。以下分别报告不受影响的首次样本和处理过版式问题的补救样本。后者不计作全新盲测。首次 62 条损坏输出不作为改述误读或正确样本，其中无效输入按端到端的请求失败来算。
