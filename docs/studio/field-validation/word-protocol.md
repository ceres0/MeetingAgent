# Word 原件评测口径

在执行正文对照前按下载目录固定本轮划分。已查看各目录大致段落数、表格尺寸、部分匿名标题形状和问答表头，属于已知版式的工程回放。版本 1.32 无 DOCX 入口。参照路径额外提供一个只提取顶层段落的常见实现，不能代表其他产品，也不等同于用户在 Word 里全选复制。

- [Surlingham 2024](https://surlingham-pc.gov.uk/meetings/council-meetings-2024/) 的 10 份用于开发。[2025](https://surlingham-pc.gov.uk/meetings/council-meetings-2025/) 的 11 份用于同机构跨年度复核。
- [澳大利亚 PRG](https://www.ndis.gov.au/reference-groups/participant-reference-group) 的 5 份会议摘要与[澳大利亚农业部门](https://www.agriculture.gov.au/agriculture-land/farm-food-drought/climatechange/adaptation-strategies/webinars)的 1 份研讨会逐字稿、1 份配套问答用于跨机构复核。问答和逐字稿按文件计，不能折算为两场独立会议。
- [费城委员会](https://www.phila.gov/documents/air-pollution-control-board-meeting-minutes/) 的 4 个候选作为边界检查。3 份有短文本和录制链接，期望明确提示缺失逐字稿。另 1 个首次读取超过 8 MiB 后停止，未留原件与指纹，不纳入可解析率或内容分母。应用限制取十进制 8 MB。
- 公开[地址及完整性指纹](word-files.json)，不分发原件、正文或其中的链接目标。32 个候选中核对 31 个。每次读取先核对字节数与 SHA-256，不跟随文档内部资源。下载失败或源站替换后停止并报告。

以独立阅读库 [python-docx 1.2.0](https://python-docx.readthedocs.io/en/latest/api/document.html) 的正文顺序为参考。用顶层段落和逐行物理单元格作位置键，横向合并只算一次，跳过全空白内容。按段落或单元格分别去空白后保留标点、大小写和数字，核对文本、所在位置与顺序。另从应用保存后读回的引用片段拼回检查，避免只验证解包。对照只读 `Document.paragraphs` 的遗漏量、完整文档数、表格行与正文单元格保留情况，以及错误推定的发言人和时间。内容一致只能说明与该阅读库在这些文件上相符，无法证明 Word 排版、自动编号、图片或口头发言人识别正确。没有证据说明本批是 Teams 直接导出。

问答表的 23 个非表头行另设检索检查，按行使用原问题检验能否到达同一行答案首条引用，保留空回答和重复问题的分母。对照普通逐格文本与结构化结果，不以相似度推断回答正确性。无真实证据的说话人版式、隐藏内容及异常文档只做构造回归并分开报告。
