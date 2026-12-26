# 找回一年前会议里的那句话

从[腾讯会议历史会议](https://meeting.tencent.com/support/topic/1791/index.html)和[飞书全局搜索](https://www.feishu.cn/hc/zh-CN/articles/360025112714-使用搜索功能)中可以看到两种常用入口。用户可以先找会议，也可以先输入知道的词。[Meetily 553](https://github.com/Zackriya-Solutions/meetily/issues/553)进一步提出需要直接核对原话。在会迹遇到的实际问题是，即使记得原词，第一页搜索结果也可能只有不相关的近期会议。

## 使用方法

按 Ctrl+K 或 ⌘K。默认“查原词”先检查所选范围内所有未归档会议，再按匹配场次分页。可调整项目、开始日期和结束日期，起止日期均包含在内。设置日期后，日期不明的会议不参加。会议标题、发言人和发言正文以当前版本为准，不检索会后笔记和历史旧词。任务从已加载的同范围清单单独提示，最多 5 条，不计为会议命中。

- 先列出完整会议名和完整议题名，其余提及按会议日期排序。同一个标题可能出现很多次，可进一步按日期或项目限定。输入工单号时，完整的 `ACTION-12` 不把 `ACTION-120` 当作同一编号。
- 点高亮摘录跳到原段。返回搜索时沿用刚才的查询、页码和筛选。搜索内容只跟随本页状态，不写入地址栏。若发言在跳转前已修改，提示重新查找。
- 记不准原话时切换到“相关线索”。这个模式仍按日期每次查 40 场，会显示本页覆盖数量。它提供词项相关内容，不能证明所问的事真的发生。选择全文原词模式可恢复全库精确查找。

<p>
<img src="images/archive-mobile.png" alt="窄屏按项目与日期筛选搜索结果并标出原词" width="310">
<img src="images/archive-match.png" alt="跳转到时间点和当前发言，可在原句旁返回结果" width="310">
</p>

演示使用合成记录。对录音而言，文本命中依赖自动识别和校正质量。

## 把旧版翻完再对比

按[事前约定](field-validation/archive-search-plan.md)将 20 个开源社区汇编导入临时数据库，保留 417 场、13,287 段。再从单独公开的 136 份记录读取 723 个实际议题标题。三个标题超过输入上限，取前 200 个字符。旧版按最近 40 场分页，所有这些议题都在后页。因此增加更有利于旧版的对照，假设用户翻完 11 页，只保留原词命中，按日期合并。关联来源不输入检索器。

每格为**目标排第一 / 找到目标会议 / 摘要内可读到目标原词**。旧版遍历列允许查阅全部 11 页，其他列只看首次请求最多 40 个结果。高亮只检查原词和原段的一致性。结果依据来自[已校验的配对数据](field-validation/archive-search.json)。

| 查询类型 | 旧版首屏 | 旧版翻完 | 先筛选再按日期 | 完整标题优先 |
| --- | --- | --- | --- | --- |
| 开发 343 个标题 | 0 / 0 / 0 | 300 / 343 / 343 | 300 / 342 / 342 | 307 / 343 / 343 |
| 复核 380 个标题 | 0 / 0 / 0 | 329 / 380 / 380 | 329 / 380 / 380 | 339 / 380 / 380 |
| 全库 417 个原文片段 | 39 / 40 / 11 | 399 / 417 / 345 | 399 / 417 / 417 | 399 / 417 / 417 |

- 日期造成偏差。旧版初次请求有 506 个标题得到空页，另 217 次也没有找到目标会议。首次命中为零并不说明旧版不能检索。调整了数据年份或归档范围后，旧版的比例会不同。
- 短标题容易排在后面。一个 6 字标题在 88 场会议出现，原来按日期排第 83。只有 1 场把这段文字作为完整议题名称。增加完整标题优先，保留其他所有提及。在 380 条复核标题中，只有 339 个不同输入。36 个输入各自对应多场。同一输入只给一个首位时最多命中 339 条。开发组对应上限是 326，仍有 19 条差距。这是已知标题对照，不能外推成自然提问的准确度。
- 部分正文太长。每场另取最长的非链接发言末尾最多 24 字。旧版即便翻完仍有 72 处关键词被截掉，其中 67 处是特意覆盖 344 字以上的发言。围绕命中位置截取并返回两个字符范围。最终 723 个标题、417 个片段的目标引文都能映射到当前原文。另造的 24 个不存在编号，未出现精确结果。
- 标题组、片段组、编号对照分开解释。片段来自被查正文，标题与另一份记载配对。开发和复核材料都在先前迭代中出现过。测量的是能否找到已知原话，并非是否理解字义，也没有测用户操作时长。

## 工单号截断与性能取舍

用 315 份 [W3C 正文](field-evaluation.md)独立建两个项目，按原网页正文提取 372 个项目内编号，对应 857 对会议与编号。直接子串和完整编号都能定位到这 857 对。按项目去重，给每个编号去掉最后一位后排除本来就存在的短编号，留下 50 个反例。子串匹配 50 个全都出错，返回 369 条。加入边界后均无原词命中。这个结果适用于测试的编号格式，不能保证所有组织的自定义编号。

**没有增加持久化全文副本。** 同一 SQLite 读事务中先核对工作区、项目和归档，再用原始内容、发言人标注与可能相关的校正值筛选。对候选重新生成当前版本，只有当前可见的文字和发言人可被返回。被覆盖的旧词可以触发核对，不会作为新版本依据。没有引入需要双写、回填和撤销同步的长期索引。代价是仍要线性扫描候选来源，常见短词和更大的库可能较慢。

复核标题的中位数为旧版第一页 24.73 毫秒、旧版走完 11 页 302.07 毫秒、当前原词搜索 10.04 毫秒。旧版每页同时算相关性，新版将原词与相关模式分开，运算量不同。正文片段另一次迭代出现过 1.82 秒单次耗时，复跑未稳定重现。保留各次中位数、P95 和最大值。均为同一台机器的本地函数时间，不含浏览器或网络。

另在同一批会议的最长段末尾做一次模拟校正，加入只存在于该场校正稿中的编号。在覆盖 0、100 和 417 场时分别查 16 个固定编号。这些人工标记只测检索路径和开销。文稿重建次数不包含筛选时读取的原文。

| 校正过的会议 | 旧候选筛选重建次数 | 新候选筛选重建次数 | 中位数，毫秒 | 两版命中 |
| --- | ---: | ---: | --- | ---: |
| 0 | 0 | 0 | 9.89 → 9.78 | 0 |
| 100 | 1,600 | 4 | 46.97 → 10.11 | 4 |
| 417 | 6,672 | 16 | 145.34 → 11.47 | 16 |

## 重做对照

`python -m scripts.public_eval.archive_report` 仅检查固定清单、配对分母、时间顺序统计及结果。重做需要按[年度材料说明](collections.md)和[技术记录说明](field-replay.md)先在独立目录准备公开数据。每轮只用临时库，测试结束后释放，不连接日常工作区。完整历史在公开的 `release/meeting-studio` 分支，示例按下列提交取产品实现，保留当前评测脚本。旧版走完 11 页较慢。

```bash
set -e
trial=$(mktemp -d)
for revision in a047108 fe87253 d6c90bb 20e8717 34acf25; do
  mkdir -p "$trial/$revision"
  git archive "$revision" src | tar -x -C "$trial/$revision"
done
run_archive_version() {
  local revision="$1" module="$2"
  shift 2
  PYTHONPATH="$trial/$revision/src" PYTHONHASHSEED=42 .venv/bin/python -m "scripts.public_eval.$module" "$@"
}
run_archive_version a047108 archive_search old dev absent test excerpt
run_archive_version a047108 archive_search pages dev test excerpt absent --walk
run_archive_version fe87253 archive_search first dev absent test excerpt
run_archive_version d6c90bb archive_search headings dev absent test excerpt
run_archive_version 20e8717 archive_search visible dev test excerpt absent --exact
run_archive_version 34acf25 archive_search filtered dev test excerpt absent --exact
run_archive_version d6c90bb receipt_lookup prefix
run_archive_version 20e8717 receipt_lookup identifier
run_archive_version 20e8717 archive_edits initial
run_archive_version 34acf25 archive_edits filtered
.venv/bin/python -m scripts.public_eval.archive_report --write
```
