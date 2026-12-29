# 第五批复算及独立判读

[产品决定和完整结果](witness-study.md) · [预登记](field-validation/witness-plan.md) · [冻结的依赖清单](field-validation/witness-freeze.json)

## 只检查公开记录

以下步骤无需会议原文、模型权重或 API 密钥。在 1.66 完整发布树根目录中运行。第一步安装依赖需要本地缓存或正常软件源。

~~~bash
uv sync --frozen --extra codex
for module in witness_report witness_stress witness_assisted witness_triage witness_numbers field_scorecard
do
  .venv/bin/python -B -m "scripts.public_eval.$module"
done
.venv/bin/python -B -m pytest -q tests/studio/test_claim_witness.py tests/studio/test_witness_protocol.py tests/studio/test_source_receipt.py
~~~

程序首先核对封存的策略、抽样与引文结构。再用每次请求的条目顺序和共用标签重建记录，复算误拦、漏检、整答保留、配对区间、判读稳定性、来源回看与人工负担。0 表示展示，1 表示撤下，2 表示展示并提醒。每条投票的位置从 1 开始。同一条的引用可含多段，计一次。只有题目里要求的行动、目的或后果得到实质回答时，才计入“有依据且回应”。判读依据见[归属与因果规范](field-validation/cross-subtypes.md)。

这些公开检查可以发现缺项、变更和分母错误，不能独立证明每项语义结论正确。源文件、模型回复、读者注释和权重均留在本机。

## 可选复现

1. 参照[前四批](link-replay.md)准备历史排重资料、样本、首答文件及本机推理环境。只在原发布机构许可范围内研究。优先使用原先的目录快照与记录，站点后续更新会改变文件或分页顺序。以下抓取只面向[登记的公告](field-validation/witness-pdf.json)，不搜索替补样本。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.witness_pdf --fetch
uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 \
  python -B -m scripts.public_eval.witness_pdf --reference
.venv/bin/python -B -m scripts.public_eval.witness_pdf --check
.venv/bin/python -B -m scripts.public_eval.witness_inputs
~~~

2. 首次生成和读取依赖于[1.65 的完整封存树](https://github.com/ceres0/MeetingAgent/commit/3a1246f895644fc6aedfeec746e92f817360b464)。在该树中按原相对路径准备本机输入和权重，模型解释器与复读权重父目录分别使用 `modelpy` 和 `reader_dir`。同一题各生成一次，贪心解码，单次最多 210 个输出词元。缓存不替换已有首答。复读只做成对的选项打分。

~~~bash
set -eu
export TRANSFORMERS_OFFLINE=1 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
  PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.witness_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.witness_wire --reader "$reader_dir"
~~~

3. 将本机 `data/local/witness-v1` 的输入、成组缓存和复读记录放到 1.66 树同名位置。运行 `witness_restore`，只有内容、引文、显示次序、隐藏复读位置和控制题全部吻合才能复原服务请求。更换推理库或硬件可能导致同一题出现不同答案。若不一致，另建版本重新判读，不可套用旧票。可选的第三模型复现使用项目配置的推断模型父目录 `nli_dir`。

~~~bash
.venv/bin/python -B -m scripts.public_eval.witness_restore
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.witness_triage --capture "$nli_dir"
~~~

## 原程序对照

在含完整发布历史的 1.66 工作树中运行。1.66.1 只更新演练展示与版本标识。下列服务回放明确选取 [1.66.0](https://github.com/ceres0/MeetingAgent/commit/c18272fd32644ecfb999dbccb022e88008afac28) 的应用代码，避免把网页补丁当作新的语义实验。各版本均由 Git 对象导出独立应用代码。评测脚本和公开账本使用 1.66 的版本。保守对照只在 1.65 离线进程临时关闭新增撤下。重放网关检查输入、系统指令和调用次数，不访问推理服务。无原始首答时只运行公开检查。

~~~bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
work=$(mktemp -d)
.venv/bin/python -B -m scripts.public_eval.witness_service --controls
for v in 74f2b9b c8d2ef4 3a1246f c18272f
do
  mkdir "$work/$v"
  git archive "$v" src | tar -xf - -C "$work/$v"
  PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.witness_service --history
  PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.witness_service
done
.venv/bin/python -B -m scripts.public_eval.witness_report --release
PYTHONPATH="$work/c18272f/src" .venv/bin/python -B -m scripts.public_eval.witness_assisted --capture
.venv/bin/python -B -m scripts.public_eval.witness_numbers --capture
~~~

`--history` 对前三批沿用当时的单条口径。第四、五批另外逐条核对同一份原答的保留顺序、引文、重复项和整份退回。第五批先在 1.65 封存全部得分，再按[准入顺序](../../scripts/public_eval/witness_gate.py)核对 1.66。发布时间只记录首次回放的实测耗时。最后两项为主结果之外的诊断，前者按当前界面可操作条件调用只读句子复核，后者使用临时 SQLite 和真实任务队列重放数字核验失败。不会自动采纳候选内容。临时导出目录保留在 `$work`。

## 两人独立复核与第三人裁决

准备好已核对的首答后，材料只写入本机 `data/local/witness-v1`。可以选完整包、抽查包或专项复核包。均不含先前评分、模型标识与策略决定。

| 入口 | 本机文件 | 适用范围 |
| --- | --- | --- |
| `python -m scripts.public_eval.exchange_human --witness` | `independent.json` | 256 个不同陈述，完整判读 |
| `python -m scripts.public_eval.exchange_human --witness --audit` | `audit.json` | 19 条分歧及对照的有限抽查 |
| `python -m scripts.public_eval.witness_human` | `triage.json` | 32 条涉及决策变化、分歧和对照的专项复核 |

在[离线判读页](exchange-reader.html)导入同一个包，两位评审互不查看对方的判断并分别导出。用下列命令核对完整包或专项包。类别、依据、子类不同或所选证据没有交集时，程序输出另一个匿名材料包。第三位评审只看这批争议材料，独立填写并导出。外部判读不会回写原始 AI 标签。

~~~bash
.venv/bin/python -B -m scripts.public_eval.exchange_human --witness --ratings a.json b.json
.venv/bin/python -B -m scripts.public_eval.exchange_human --witness --ratings a.json b.json --adjudication c.json
.venv/bin/python -B -m scripts.public_eval.witness_human --ratings first.json second.json
.venv/bin/python -B -m scripts.public_eval.witness_human --ratings first.json second.json --adjudication third.json
~~~

没有分歧时跳过裁决。若选择 19 条抽查，完整包两条命令均加 `--audit`。系统校验材料摘要、不同文件、票数、引文范围与子类，不认证实际人员身份。抽查只对被选条目计算。不得混入其余未复核条目，也不能据此推断真实用户总体准确率。
