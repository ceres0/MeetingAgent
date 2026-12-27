# 1.34.1 · 标题里写了谁

**旧记录也适用。** 1.34.0 及更早版本把 `### 姓名：` 这样的独立标题保留为普通文字。标题和正文重复的称呼都可能进入发送预览及遮盖副本。升级后刷新页面，重新生成有关副本并通读。旧文件、已发出的内容、未遮盖导出与常规复制不会自动修改。涉及账号的早期范围另见[账号处理说明](account-redaction.md)。

## 从一次错误的预览出发

原先保护发言人字段时，独立标题不会被当作发言人。拿合成的 `### 蓝弦：` 加下一段“蓝弦会检查草稿”就能看见问题。会议中还有“问”“我”这样的单字。把单字在全文替换，会使“我想问一下”难读。

- 识别二至六级、冒号结尾、独占一行的短标题。作为遮盖候选，不用它推断任务归属，也不生成可恢复的负责人。校正前的标题和现有文字都检查。
- 单字、纯数字和部分字段名称只保护标题本身。其他较长标签会在本次材料里查找完整称呼。遇到同一来源已有至少四个三级标题和两个不同标签时，还检查少数没写冒号的三级标题。不会跨会沿用。
- 经过额外遮盖的人工专名、联系方式、链接和账号各自保留已有逻辑。模型发送前仍要核对所选文字。不要假定简称、拆开拼写、人名片段、职务、地址或未识别的说话人已消失。

## 数据与结果

固定 [CC0 公开逐字稿快照](https://github.com/audreyt/transcript/tree/1811451dd372195908cb6adfcd149307f58c4010)。只用根目录带日期、标题包含“會議”的 Markdown 文件。455 个候选排除 3 个采访等其他类型和 10 个发言标记或中文正文不足的文件。去除标题与空白进行内容去重，并检查索引中是否同时出现同一条记录的两个译本。剩 442 份、约 933 万字符。2018 年及以前 165 份用来开发，随后年份 277 份同档案回放。材料的标签包含职务、代称、单字和真实称呼，不能解读为参与人数。

用 `format=text` 恢复旧导入路径，对照 [1.34.0](https://github.com/ceres0/MeetingAgent/commit/eeb0fe4) 和修订版。[原始计数](field-validation/heading-mask.json)包含两组的输入指纹及中间版。全程不调用在线模型。实际纪要预览使用只提供元数据、不提供请求方法的本机夹具，确认展示内容和待发送文字分段逐条一致。

| 检查对象 | 旧实现仍出现 | 修订后仍出现 | 口径 |
|---|---:|---:|---|
| 原标题位置 | 95,062 | 0 | 冒号结尾的三级标签位置 |
| 其他三级标题 | 3 | 0 | 同一文件已有重复的冒号标签 |
| 遮盖预览文字 | 7,997 | 0 | 同一文件内去重、至少两字符的完整标签 |
| TXT / JSON | 各 7,997 | 各 0 | 同上，两种副本分别计 |
| Markdown | 605 | 0 | 摘要、分章导航、引用原文和议题同时开启 |

完整标签比对统一全半角和大小写。8,042 个按文件去重的原始标签中，有 44 个单字，其余再合并同一文件中规范化后相同的拼法，得到 7,997 个检查项。这些只是**已知标签的字面检查**，即使全部命中也无法验证匿名性。标题一旦漏识别，正文中的人名未必受保护。只出现一次的普通正文人名仍需额外遮盖。

**代价。** 106,474 个非目标标题片段里，旧版遮盖了 1,195 个片段中的部分文字。把所有标题标签延伸到全文时为 5,701 个，收窄单字后为 5,509 个，覆盖缺冒号标题后为 5,511 个，较全文替换少 190 个。这是发生变化的片段数，包含有意保护的身份和链接。没有逐句标注误伤率。还复查了之前的 870 份 SCS、841 份其他英文会议和 649 份中文技术资料，未发现已知的显式账号或链接残留。

## 如何复现

默认只核对已公开的分母和聚合结果。重新准备材料时在可信终端执行下列命令，固定版本代码由 `git archive` 提供。若当前源码不是 1.34.1，复跑本轮请先选对应版本。档案只读取 Git 对象，不检出、不运行档案内脚本，不上传任何原文。

```bash
uv run python -m scripts.public_eval.heading_report
cache=data/local/studio-next-20261226/open-transcripts
git clone --no-checkout https://github.com/audreyt/transcript.git "$cache"
.venv/bin/python -m scripts.public_eval.heading_archive
old=$(mktemp -d)
git archive eeb0fe4 src | tar -xf - -C "$old"
PYTHONPATH="$old/src" .venv/bin/python -m scripts.public_eval.heading_mask initial
PYTHONPATH="$old/src" .venv/bin/python -m scripts.public_eval.heading_preflight initial
.venv/bin/python -m scripts.public_eval.heading_mask literal
.venv/bin/python -m scripts.public_eval.heading_mask final
.venv/bin/python -m scripts.public_eval.heading_preflight final
.venv/bin/python -m scripts.public_eval.heading_report --write
```

已有数据时跳过克隆，读取器始终按固定提交取文件。合成测试另外覆盖 3 种工具的准备阶段、修改前的标题和跨会隔离。
