# 复跑现场文件评测

较新的多轮测试可从[第十批](round-replay.md)开始，按三个层次复查来源、首答、盲读和发布条件。[第九批](scope-replay.md)与[第八批](balance-replay.md)保留原版对照。

第五批同一企业的两种首答按整份回放，参见[判读与复现](witness-replay.md)。包括主指标、完整请求、历史预算和用户主动逐条复核的成本。

## 不下载资料的检查

在完整的产品分支检出中运行。CI 只读公开清单和已汇总的数字，检查样本数、分组、配对、分母、改善幅度与中间试验的输入指纹。

```bash
uv sync --frozen --extra codex
.venv/bin/python -m scripts.public_eval.check_field
.venv/bin/python -m pytest -q tests/studio
```

## 可选真实资料回放

请先确认各发布站、数据集的适用条件。下载限于清单列出的原站文件和本地研究，重新分发需另行判断。默认不下载。加 `--fetch` 以匿名请求顺序获取，暂停至少 2.2 秒，不跟随重定向、不运行文件内的脚本。程序只接受已知域名、路径、文件大小及预期散列。新旧文件不一致时需要另建样本版本。旧资料按[首阶段步骤](reproduce.md)准备。

```bash
.venv/bin/python -m scripts.public_eval.bootstrap --fetch --sources qmsum vcsum mot press environment
.venv/bin/python -m scripts.public_eval.field_archive --fetch briefing earlier hk history
.venv/bin/python -m scripts.public_eval.field_archive briefing earlier hk history
```

其余可分别选择 `hk2`、`fed`、`ir`、`i18n`。第一轮由 [protocol](field-validation/protocol.md)约束，第二轮按[角色与日期](field-validation/second-pass.md)补充。另取较早的[统计局国民经济答记者问](https://www.stats.gov.cn/sj/sjjd/)目录第 39 至 61 个索引页，排除旧缓存中的文件。以实际发布日期识别 2020 至 2022 年的 23 份文章。繁体追加资料保持相同标题条件，取每月其余星期二，截止 2026-12-24。实际文件以清单为准。

## 在同一评测器下切换产品版本

不要在一轮中途修改产品。先从公开历史提取指定版本的 `src`，评测代码保留当前检出的版本。下例需完整 Git 历史，使用方便复制的 bash。数据与逐场结果写入被忽略的 `data/local/`，不使用产品工作区。每个名字只用一次，以免覆盖结果。

```bash
export PYTHONHASHSEED=0
trial=$(mktemp -d)
studio_source() {
  mkdir -p "$trial/$1"
  git archive "$1" src | tar -x -C "$trial/$1"
  export PYTHONPATH="$trial/$1/src"
  frozen=$(.venv/bin/python -c 'from scripts.public_eval.score import fingerprint; print(fingerprint())')
  echo "$1 $frozen"
}
qa=(briefing-dev briefing-test briefing-later stats-train stats-dev stats-test environment mot-dev mot-test vcsum-dev vcsum-test)
extra=(earlier-test recovered-test hk-dev hk-test)
studio_source 353ee87
.venv/bin/python -m scripts.public_eval.field_qa --run old --sets "${qa[@]}" "${extra[@]}" --frozen "$frozen"
studio_source acab63d
.venv/bin/python -m scripts.public_eval.field_qa --run first --sets "${qa[@]}" "${extra[@]}" --frozen "$frozen"
.venv/bin/python -m scripts.public_eval.field_qa --run first --compare old --sets "${qa[@]}"
studio_source 726b983
.venv/bin/python -m scripts.public_eval.field_qa --run split --sets "${qa[@]}" "${extra[@]}" --frozen "$frozen"
.venv/bin/python -m scripts.public_eval.field_qa --run split --compare old --sets "${qa[@]}" "${extra[@]}"
```

`first/qa.json` 对应 [qa-first](field-validation/qa-first.json)，`split/qa.json` 对应 [qa-split](field-validation/qa-split.json)。[qa-extended](field-validation/qa-extended.json)只对照追加的四个分组，可直接使用 `field_qa.report("old","first",["earlier-test","recovered-test","hk-dev","hk-test"])` 得到。逐场重采样使用固定种子。时间和原文不写入汇总。

### 量值与跨段检查

```bash
samples=(stats-train stats-dev stats-test environment briefing-dev briefing-test briefing-later earlier-test history-test hk-test)
number_run() {
  .venv/bin/python -m scripts.public_eval.field_numbers --run "$1" --sets "${samples[@]}" --frozen "$frozen"
  .venv/bin/python -m scripts.public_eval.cross_numbers --run "$1" --sets "${samples[@]}" --frozen "$frozen"
  .venv/bin/python -m scripts.public_eval.cross_numbers --whole --run "$1" --sets "${samples[@]}" --frozen "$frozen"
}
studio_source acab63d
number_run first
studio_source 726b983
.venv/bin/python -m scripts.public_eval.natural_numbers --run split --frozen "$frozen"
release=$(git log -1 --format=%H --fixed-strings --grep='(1.15.0)')
studio_source "$release"
number_run values
.venv/bin/python -m scripts.public_eval.natural_numbers --run values --frozen "$frozen"
.venv/bin/python -m scripts.public_eval.number_report --baseline first --references split --candidate values
unset PYTHONPATH
```

比较 `data/local/studio-next-20261226/runs/values/numbers.json` 和[发布快照](field-validation/numbers.json)。版本指纹应相同。开发中间方案只保存[计数和输入指纹](field-validation/number-trials.json)，不将它们当成独立发布。最早脚本中的 `false_alarm` 字段按“未换数字的拼接被拦截”解释，正式报告改名为 `unchanged_value_blocked`。跨主题连句可能改变了语义，不能直接判为误报。

## 连问和原提问回放

在上述 `studio_source` 函数可用的同一终端执行。追加香港政府公报采用相同星期二索引，选择含“傳媒”和“談話全文”或“答問”的其他部门访谈。只从公开原页提取中文问答。

```bash
.venv/bin/python -m scripts.public_eval.field_archive --fetch hk2 media
parts=("${qa[@]}" "${extra[@]}" extra-test hk2-test history-test media-dev media-test)
run_parts() {
  .venv/bin/python -m scripts.public_eval.field_qa --run "$1" --sets "${parts[@]}" --frozen "$frozen"
  .venv/bin/python -m scripts.public_eval.field_dialogue --run "$1" --frozen "$frozen"
}
studio_source c31d2bd
before="$frozen"
run_parts previous
release=$(git log -1 --format=%H --fixed-strings --grep='(1.16.0)')
studio_source "$release"
run_parts compound
.venv/bin/python -m scripts.public_eval.field_qa --run compound --sets "${parts[@]}" --compare previous --against-code "$before"
.venv/bin/python -m scripts.public_eval.dialogue_report --baseline previous --candidate compound
unset PYTHONPATH
```

`compound/qa.json` 和 `compound/dialogue.json` 对应两个输入设置。前者删除所有问题，后者保留匿名问题和发言。末尾小问按最后一个满足长度要求的问号分句抽取，每场缺答对照从所有题目中按稳定散列取一题，去掉整段参考回答，保留后续其他人的发言。

## PDF 交叉校验

在受信任的本机环境里，使用 1.17.0 版本代码和独立的可选 PDFium 环境。重复执行会核对已有参考文字，不能替换成不同内容。原文件、参考文字和明细都在被忽略的目录，公开报告只有计数与签名。

```bash
.venv/bin/python -m scripts.public_eval.field_archive --fetch ir fed
uv run --no-project --with pypdfium2==5.13.0 python -IB scripts/public_eval/pdf_reference.py --split dev
uv run --no-project --with pypdfium2==5.13.0 python -IB scripts/public_eval/pdf_reference.py --split test
release=$(git log -1 --format=%H --fixed-strings --grep='(1.17.0)')
studio_source "$release"
.venv/bin/python -m scripts.public_eval.pdf_study --run input_pdf --splits dev test --frozen "$frozen"
for split in dev test; do
  .venv/bin/python -m scripts.public_eval.pdf_questions --run input_pdf --split "$split" --frozen "$frozen"
done
.venv/bin/python -m scripts.public_eval.pdf_abstention --run input_pdf --frozen "$frozen"
.venv/bin/python -m scripts.public_eval.pdf_report --run input_pdf
unset PYTHONPATH
```

结果 `input_pdf/pdf.json` 对应[发布快照](field-validation/pdf.json)。每页文字保留统计使用归一化字母、汉字、数字的五元组多重集，分母为独立参考文本。页眉处理或两种引擎输出差异会影响值。明确的答复开头按页、标记和角色数量匹配。续行选取标记后非终止行的下一行，用最多 14 个有意义字符定位。开发中间版本只保留汇总。可选浏览器实测为 `node scripts/studio_browser.mjs --public-pdf`，需已有 Playwright 浏览器和上述原件，不抓取真实资料的截图。

## 技术纪要、失败重试和额外复核

使用[历史语料步骤](reproduce.md)准备 ICSI、Debian、OpenDev 和 QMSum 的旧组，使用上一节中的 `studio_source` 函数。

```bash
.venv/bin/python -m scripts.public_eval.field_archive --fetch i18n apa
run_receipts() {
  for team in i18n apa; do
    .venv/bin/python -m scripts.public_eval.receipt_study --team "$team" --run "$1" --splits dev test later --frozen "$frozen"
  done
  .venv/bin/python -m scripts.public_eval.followup_transfer --run "$1" --frozen "$frozen"
}
studio_source 027df8d
run_receipts earlier
release=$(git log -1 --format=%H --fixed-strings --grep='(1.18.0)')
studio_source "$release"
run_receipts filings
.venv/bin/python -m scripts.public_eval.receipt_html --run filings --frozen "$frozen"
.venv/bin/python -m scripts.public_eval.receipt_report --baseline earlier --candidate filings
unset PYTHONPATH
```

对照 `filings/receipts.json` 和[统计快照](field-validation/receipts.json)。输入变体用独立的段落读取器，完整导入再通过产品 HTML 适配器，按原始段落坐标检查证据。旧格式重试走单例核对。可以额外运行 `node scripts/studio_browser.mjs --public-scribe` 检查两个实际文件，公开资料只读回执，不审批生成任务。

## 跨会议时间线

准备 `i18n` 与 `apa` 两组原页。对 1.18.0、1.18.1 和 1.19.0 分别执行。命令在临时库里模拟批准明确登记项，完全离线，结束后检查所有任务状态版本仍为 1。

```bash
for v in 1.18.0 1.18.1 1.19.0; do
  revision=$(git log -1 --format=%H --fixed-strings --grep="($v)")
  studio_source "$revision"
  .venv/bin/python -m scripts.public_eval.receipt_history --run "history_${v//./_}" --frozen "$frozen"
done
unset PYTHONPATH
```

核对每份 `chronology.json` 的 `selection`、`observations` 与[各版记录](field-validation/chronology.json)对应。前两版运行时后加的分层诊断字段可忽略，独立的草稿选择、证据标记和重复批次数不能变。

## 后续复现入口

- [中文会后线索、分层取样与本机模型对照](spoken-work.md#如何复现)。
- [发言标题和旁注对照](heading-sources.md#如何复现)。
- [旧转写中的姓名式标题保护](heading-privacy.md#如何复现)。
- [标题与列表问答、移除原回复和旧版预览指纹](forum.md#如何复现)。
- [DOCX 主文档、单元格及配套桌面与移动流程](word.md#如何复现)和[日期及量值缺失提示](typed-evidence.md#如何复现)。

- [本机语音与匿名发言人对照](speech.md#如何复现)及[口头承诺](spoken.md)。
- [年度纪要拆分](collections.md)、[议题定位与遮盖](outcomes.md)、[工作流强制退出](recovery.md)。
- [同一场录音的三种输入、查询与位置回放](recording-qa.md#如何复现)。下载仓库后可单独运行该页的无数据检查命令。
- [历史材料的原词、编号和当前校正查找](archive-search.md#重做对照)，以及[会前简报、历史补查和多议题共享范围](brief-history.md#复现与数据边界)。
