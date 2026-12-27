# 书面分工里的账号，谁真的接下了任务

## 怎么用

导入[合成英文纪要](../../data/examples/studio-markers.md)。内容使用常见 Markdown 列表写法。会迹在普通文本和 Markdown 导入中检查一行内的明确分工标记，保留原文，继续沿用旧的聊天回执解析。字幕、录音、结构化说话人和明确的手工更改有各自的处理规则。

- **行动候选。** 列表中明确的单个前置账号、分隔符或承接词以及清楚的动作一起出现时，可以提示该账号。仍需复核承接人、工作范围和期限。出现账号不表示本人已经确认。
- **书面分工待核对。** 多人、群组、缺少承接依据、语气不明或 AI 也可能是说话人时，保留原话线索。可筛选类别，选择“核实分工”后负责人留空。需要时从原话提及的账号中手动选一个，或自行填写。多人名单与后面的工作内容有明确冒号分隔时，只把工作内容带入任务标题。确认前不落任务，待复核线索不参与批量创建。
- **决定与变化。** 原文写有决定标签但仍有未定、条件或提议语气时，标在待确认区域。技术文档有时使用大写 [SHOULD 等规范词](https://www.rfc-editor.org/rfc/rfc8174.html)，无法只据字面判断会议最终状态。已明确标为完成的部分写法转为变更记录，不能由此改变已批准的任务。标题、空项和过短内容可能不出现在建议区。

<img src="images/marker-choice.png" width="315" alt="两位被提及的人选均未填入负责人，工作内容和完整原话分别保留">

## 实验怎么计分

[固定输入规则](field-validation/marked-plan.md) · [跨来源选择](field-validation/independent-plan.md) · [全部计数](field-validation/written-actions.json)

先从原始文字独立找出带行动、待办或决定标记的行，按起始位置映射到当前工作台发言。判定可定位要求原段编号出现在行动候选或待复核区，同一行只计一次。明确单个前置提及的归属按原账号核对。用提及格式构造的是弱监督参照，既没有验证本人意图，也没有覆盖每句口语。不能声称这是所有任务的召回率。

[SCS 的公开会议记录](brief-history.md)共 870 份。宽松匹配发现 226 行以 AI 开头，196 行里有 @。更严格条件下 171 行进入分工对照。其余可能是普通技术讨论、内容过短或待确认文字。开发与复核都见过旧成绩，后续调整按同源回放解释。

| 分组及标记 | 标记数 | 旧版可定位 | 新版可定位 | 其中行动 | 其中仅待复核 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 开发，AI 后接提及 | 98 | 13 | 96 | 37 | 59 |
| 复核，AI 后接提及 | 73 | 13 | 72 | 22 | 50 |
| 开发，Todo | 74 | 40 | 74 | 6 | 68 |
| 复核，Todo | 39 | 19 | 39 | 2 | 37 |
| 复核，Action | 6 | 2 | 6 | 0 | 6 |

分工复核组出现了三个供追问的边界。第一版把两条没有列表符号的多人分工拆成了发言人与正文，又从正文里自动预填第一位账号。保留原标签并要求核对后，21 条多人提及的预填数从原版 3 条、第一版 2 条降至 0。另一条原文已标明完成，所以在变化区。开发组有一条缺少实际事项，一条带有完成标记。单个前置账号和分隔符的 105 条 AI 位置中，59 条能在候选中保留同名账号，其他不做明确承接人提示。复核区明显变长，不能用可定位数量代替审核成本。

## 两套独立档案

固定 [Node.js TSC](https://github.com/nodejs/TSC/tree/f79333a493cd0382d6f0bc12cf3686b40f31dcda/meetings) 和 [WebAssembly](https://github.com/WebAssembly/meetings/tree/13d4db304e02df2d1b745b5ecda39c756f75b92f) 的公开文件。按日期、取消通知和是否有正文或有效出席段落等条件保留 369 和 472 份资料。文件数不等于实际会议数。两个来源中符合本轮严格标记的行较少，不以文档总数充当分工分母。

| 行动或待办标记 | 原有定位 | 首次独立回放 | 修复回放 | 修复后行动 / 复核 |
| --- | ---: | ---: | ---: | ---: |
| Node.js 的 18 行 | 16 | 18 | 18 | 9 / 9 |
| WebAssembly 的 16 行 | 12 | 16 | 16 | 7 / 9 |
| 合计 34 行 | 28 | 34 | 34 | 16 / 18 |

第一版的 34 个可定位位置有 17 个行动和 17 个待核对。后续更谨慎地处理多人和未定内容后，1 个转入复核区。两组独立档案中未遇到符合正例条件的 AI 分工，不能用它们验证 SCS 的账号归属率。三套档案共有 78 条 AI 开头的普通对照，均未列为行动。对新档案中 3,557 个按文件配对的显式账号复查，旧版模型材料里匹配到 3,525 个。1.31.1 和本轮预览、TXT、JSON、Markdown 都没有匹配到这些原标记。[范围与旧副本提醒](account-redaction.md)仍适用。

## 一次明显的退步

另用[特意构造的语句](../../scripts/public_eval/marker_controls.py)观察每轮是否过度判断。已用于修正，不能当作独立评测。没有因命中更多而保留更激进的方案。

| 单独回归 | 1.31.1 | 第一版扩展 | 修复后 |
| --- | ---: | ---: | ---: |
| 30 条完成、疑问、占位或提议被列成新行动或决定 | 10 | 16 | 0 |
| 7 条多人或群组预填负责人 | 1 | 5 | 0 |
| 6 条明确分工保留了负责人 | 4 | 6 | 6 |

仍有边界。每条只分析当前行，无法确定另一段里是否撤回该指派。角色账号可能代表多人，词表外的动作会留在复核区。用户仍要查看原文和后续变化。候选与复核项不自动触发任务创建、对外发送或状态变更。

## 离线复现

验证公开计数可直接运行 `python -m scripts.public_eval.written_report`。若要重新计算，在独立研究目录中按[已有步骤](brief-history.md#复现与数据边界)准备 SCS 版本库。下面使用公开分支的完整历史和两个额外来源。脚本只读取特定版本的普通文本文件，检查 Git 文件标识，不执行档案里的代码或下载附件。

```bash
set -e
cache=data/local/studio-next-20261226
git init --bare "$cache/node_tsc"
git -C "$cache/node_tsc" fetch --depth=1 https://github.com/nodejs/TSC.git f79333a493cd0382d6f0bc12cf3686b40f31dcda
git init --bare "$cache/wasm_notes"
git -C "$cache/wasm_notes" fetch --depth=1 https://github.com/WebAssembly/meetings.git 13d4db304e02df2d1b745b5ecda39c756f75b92f
trial=$(mktemp -d)
for v in a88798e f1790de cbea9cf 2e17ab9; do
  mkdir -p "$trial/$v"
  git archive "$v" src | tar -x -C "$trial/$v"
done
run_minutes_check() {
  local revision="$1" module="$2"
  shift 2
  PYTHONPATH="$trial/$revision/src" .venv/bin/python -m "scripts.public_eval.$module" "$@"
}
run_minutes_check a88798e handwritten baseline both
run_minutes_check cbea9cf handwritten named both
run_minutes_check 2e17ab9 handwritten ready both
run_minutes_check a88798e independent_notes earlier privacy
run_minutes_check f1790de independent_notes account privacy
run_minutes_check 2e17ab9 independent_notes ready privacy
run_minutes_check f1790de independent_notes base events
run_minutes_check cbea9cf independent_notes mark events
run_minutes_check 2e17ab9 independent_notes ready events
run_minutes_check f1790de marker_controls baseline
run_minutes_check cbea9cf marker_controls named
run_minutes_check 2e17ab9 marker_controls final
.venv/bin/python -m scripts.public_eval.written_report --write
```

基线的 SCS 行位置检查与账号检查同批产生。两次遮盖修订未修改行动识别，旧组用 1.31.0 同批结果，新增来源的行动对照使用 1.31.1。如果前一轮已经生成 `baseline`，沿用即可。已有结果默认拒绝覆盖。重新分发原始资料须单独核对来源要求。
