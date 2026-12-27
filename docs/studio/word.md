# 1.33 · 把问答表带回会议原文

[使用手册](guide.md) · [接口](connectors.md#word-文件接入) · [计数](field-validation/word-reading.json) · [对照口径](field-validation/word-protocol.md)

[Teams 的下载说明](https://support.microsoft.com/en-us/teams/meetings/start-stop-and-download-live-transcripts-in-microsoft-teams-meetings)列出 DOCX 与 VTT 两种转写格式。只接收字幕会让拿到 Word 的同事先处理文件。这个版本直接接收 Word 正文，支持显示带时间的转写标题。没有直接入会，也没有拿真实 Teams 导出验证所有版本。

1.34 支持[按标题或列表编号选择问答](forum.md)。原表配对照常使用，附录可以在 Markdown 导出时主动勾选。

## 一分钟试用

1. 选“导入会议 → 导入文件”，选无密码、无宏的 DOCX。点“核对正文”，在段落和各张表间切换，查找与本次决定有关的原话。遇到短链接文档，先确认是否有真正的逐字稿。工作台不会下载录音。
2. 普通纪要保持默认。只有“林悦 0:03”“Alex Wu 00:06:32”这样的段首确实表示姓名和录音位置时，再勾选按时间识别。至少两处，时间不得倒退。独立标题指向下一段，表格处中止关联。遇到混合版式可回退，不根据日期、冒号和表头猜人。
3. 预览并核实文件顺序、发言人、日期。确认后保存的是提取的段落、非空单元格、文件名和位置。可以在逐字稿校正显示文字，点击出处回看导入原文。Word 的段号按正文顶层段落顺序计，包含空段，表格单列。格号按每行实际单元格的顺序计，合并单元格不展开。这些位置与 Word 的打印页码无关。
4. 首行明确标作“问题”和“答复”或 Question、Answer 的等宽表格，可以在纪要里搜索和筛选问答。打开整行便于看回复前后的限定。试着输入原问题，或者问 `“内部测试组开放报名”的答复是什么？`。引文需要在提问栏连续出现。相同问题出现多次、答复为空或标作待补时，系统保留问题出处供核对。
5. TXT 和带证据的 Markdown 保留 Word 位置。通用 JSON 导出校正后的发言与时间，跨工具往返会失去段落与格号。导出前按需设置专名遮盖，逐段检查。普通正文可能包含真实人名。

## 先看两条不同的失败

**有正文，仍然会丢表。** 公开来源清单有 32 个候选。1 个读取超过最初的 8 MiB 采集预算后停止，没有用后续 403 推断内容。其余 31 份都在产品的 8 MB 内，含 3 份短链接文档，3 份均提示“未获取链接中的会议”。[原始清单和指纹](field-validation/word-files.json)不包含文档正文。

| 来源 | 文档 | 含表 | 顶层非空段落 | 非空表格行 | 非空单元格 |
|---|---:|---:|---:|---:|---:|
| 英国教区议会 2024 开发 | 10 | 8 | 981 | 215 | 1,090 |
| 同一机构 2025 复核 | 11 | 10 | 1,102 | 254 | 1,346 |
| 澳大利亚 PRG 摘要 | 5 | 0 | 307 | 0 | 0 |
| 澳大利亚农业研讨会逐字稿和配套问答 | 2 | 1 | 278 | 24 | 72 |
| 美国费城短链接 | 3 | 0 | 9 | 0 | 0 |

1.32 无 DOCX 入口。额外建立只读 `Document.paragraphs` 的对照，完整保留 12/31 份内容，去除空白后有 254,891 个字符。独立参考还按原顺序读取实际单元格。新路径经过文件转换、预览、保存、重复提交、重新读取，5,185 个非空位置逐一对齐，288,431 个字符与参考一致，较只读段落多 33,540 个。引用拆成 5,220 段，能拼回原位置。没有默认推定发言人与录音时间。只验证与独立阅读库的文字和顺序一致，未验证排版和隐藏内容的所有变化。

**表有文字，检索仍会复述问题。** [初版](https://github.com/ceres0/MeetingAgent/commit/b3f1432)中一格一段保住了原文，但逐字输入真实表格里的 23 个问题，20 个没有返回答复，另 3 个把问题本身排在第一。自动分章还切断 2 行，提问列有 31 个句子被列为待确认。修复后先看同一文件、同一张表、同一行的明确答复列。只在第一行有唯一问题列和答复列、行宽一致且没有合并的表格生效。列名被校正后不再依赖原表头。部分回答过长时显示前几条并可打开整行。

| 检查 | 逐格文本 | 识别整行 | 加入明确引文 |
|---|---:|---:|---:|
| 原问题首条落在答案第一段 | 0/23 | 23/23 | 23/23 |
| 限定在答案所在章节 | 0/23 | 23/23 | 23/23 |
| 中文问法引述中间 8 词 | 0/23 | 0/23 | 23/23 |
| 英文问法引述中间 8 词 | 0/23 | 0/23 | 23/23 |
| 引文被添加不存在的数字仍给出摘录，越少越好 | 23/23 | 23/23 | 0/23 |

跨行拆分和来自提问列的 31 条待确认项均降到 0。有答复文字只说明同一行里有记录，不代表问题已经解决。后 3 行是基于同一张表的构造检查。这 23 个问题只来自一个公开问答文件，不反映其他模板、自由改述或回答正确率。重复提问、跨文件同题、空栏、改过的表头等另做合成回归。**新的失败**是另一个部门的 4 个 Word 问答文件全都没有表格。必须另外评估标题和列表能否可靠界定回答。

## 限制与人工处理

解析参考 [WordprocessingML 的正文结构](https://learn.microsoft.com/en-us/office/open-xml/word/structure-of-a-wordprocessingml-document)。只读取固定的正文、内容类型和可选样式文件，不启动 Office，不解包到磁盘，不访问链接或执行域指令。正文里能看见的链接文字和域显示结果仍可能保留。自动编号、图片、文本框、脚注、页眉页脚和批注不能作为证据。删除修订与识别到的隐藏文字会跳过，未决修订中的插入内容可能保留。复杂样式、特殊编码和兼容内容请与原件比对。嵌套表格、受保护文档或旧二进制格式可先另存为简化 DOCX 或纯文本。

## 如何复现

纯离线核对汇总只需 `uv run python -m scripts.public_eval.word_report`。真实回放先在项目根目录安装开发依赖，使用单独的参考环境。参考阅读器不接受业务上传，只接收固定指纹的资料。下载命令只补缺失文件。站点若更新、限制访问或文件大小改变，请保留原始失败，不替换清单。按[现场回放说明](field-replay.md)取得完整版本历史。以下为 POSIX 终端命令。

```bash
uv sync
uv venv --python 3.12 data/local/word-check
ref="$PWD/data/local/word-check/bin/python"
uv pip install --python "$ref" python-docx==1.2.0 lxml==6.2.1
.venv/bin/python -m scripts.public_eval.word_archive --fetch
baseline=$(mktemp -d)
git archive b3f1432 src | tar -xf - -C "$baseline"
PYTHONPATH="$baseline/src" .venv/bin/python -m scripts.public_eval.word_eval "$ref" --label initial
PYTHONPATH="$baseline/src" .venv/bin/python -m scripts.public_eval.word_queries "$ref" --label initial
.venv/bin/python -m scripts.public_eval.word_eval "$ref"
.venv/bin/python -m scripts.public_eval.word_queries "$ref" --label paired
.venv/bin/python -m scripts.public_eval.word_queries "$ref"
node scripts/studio_browser.mjs --public-word
```

浏览器先走合成的手机和桌面操作，再用真实表格导入、逐行查看、刷新、问答、定位。真实资料不截图。汇总重建还需要[带单位量值的复跑](typed-evidence.md#如何复现)。本地明细存放在忽略目录。
