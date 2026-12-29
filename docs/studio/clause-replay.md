# 第六批如何复算与复核

[实验结果](clause-study.md) · [研究方案](field-validation/clause-plan.md) · [版本选择条件](field-validation/clause-candidate.md) · [冻结文件清单](field-validation/clause-freeze.json)

## 仅用公开数字

在 1.68 的完整发布树运行。除首次安装依赖外，以下检查离线完成，无需模型、密钥或会议原文。

~~~bash
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
for module in clause_fit clause_regression clause_report clause_capacity clause_independent clause_refusals
do
    .venv/bin/python -B -m "scripts.public_eval.$module"
done
.venv/bin/python -B -m pytest -q tests/studio/test_clause_policy.py tests/studio/test_clause_protocol.py
~~~

- `clause_fit` 从历史数值特征重跑按组验证和整批留出，将选中的系数与产品逐项比对。需要 NumPy。原话、公司名、模型身份或会议标识不参与打分。
- `clause_regression` 恢复前五批口径，检查第四、五批单条与全量。不可把单条再加进全量分母。
- `clause_report` 从[主读和引用](field-validation/clause-readings.json)、[复读](field-validation/clause-secondary.json)及各服务的实际撤下记录重新计数。一个请求对应零到八个条目。位置从 1 开始。每项动作 0 表示显示，1 表示撤下，2 表示显示并提醒。相同窗口、原句和引用可共用一次判读，每次出现都按服务实际动作计入。保留空答、格式失败和整份退回的请求。检查两个基线、使用预算、冻结选择和交付回放。
- `clause_capacity` 按[预先登记的对照](field-validation/clause-capacity-plan.md)固定同层追加撤下量。无放回组合区间反映同一池内的随机选择。它与会议成组重抽的效果区间含义不同。
- `clause_refusals` 对照应用的失败状态和导航范围。格式错误里，合法但引用过多和完全无法解析分开计数。没有把回看算成一条新答案。
- `clause_independent` 比较[移除发言人](field-validation/clause-independent-plan.md)前后的复核，报告证据不足、读者分歧和三方一致的实际覆盖。不能把未决或超长放入正确分母。

这些检查可以发现样本丢失、版本或分母变化、错用旧票、额外调用和策略切换。摘要不能证明每项语义判断正确。公开文件不包含会议原文、模型首答、读者的自由文字理由和模型权重文件。

## 在来源许可范围内还原

1. 按[第五批](witness-replay.md)和[早期工作讨论](exchange-replay.md)准备历史去重资料、本机模型与[固定版本公开档案](https://github.com/audreyt/transcript/tree/1811451dd372195908cb6adfcd149307f58c4010)。本批材料只在 `data/local/clause-v1` 保存。目录会更新，复现从[已选公告 URL](field-validation/clause-sources.json)和[讨论对象标识](field-validation/clause-workshops.json)开始。若原始二进制变化，查找原快照或停止该次复现，不拿其他公司补位。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.clause_pdf --fetch
uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 \
  python -B -m scripts.public_eval.clause_pdf --reference
.venv/bin/python -B -m scripts.public_eval.clause_pdf --check
.venv/bin/python -B -m scripts.public_eval.clause_inputs
git diff --exit-code -- docs/studio/field-validation/clause-sample.json
~~~

2. 在[1.67 冻结的完整树](https://github.com/ceres0/MeetingAgent/commit/56dee6190305cc5a45d1d5ea5c0c2ff393dbe860)内按相同相对路径准备本机数据。环境变量 `modelpy` 是[本机推理解释器](exchange-replay.md)，`reader_dir` 为[列出的 q35 文件夹](field-validation/exchange-readers.json)的父目录。本机两个生成器每道题各一次，保留最初的缓存。对照时所有策略共用同一份原答。

~~~bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
    PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.clause_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.clause_wire --reader "$reader_dir"
~~~

3. 将输入、成组生成记录和复读结果在 1.68 树按同一相对位置备好。若无法复原相同首答或顺序，请单独登记新研究。不要把旧票套到新原句。以下恢复命令不显示发言。要从零进行一次另行登记的主读，使用冻结版的 `--display` 在本机生成匿名列表，保留每个位置的首次意见并用 `--seal` 绑定，之后才能查看复读或版本结果。另起的研究不得覆盖原归档。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.clause_wire --restore
.venv/bin/python -B -m scripts.public_eval.clause_wire --secondary
.venv/bin/python -B -m scripts.public_eval.clause_service --controls
work="$(mktemp -d)"
for v in 74f2b9bc6f9498035c90c1ad5027a4deee934bc2 d4a74fc70eeed97871b1147f20e18416a2e7986c 56dee6190305cc5a45d1d5ea5c0c2ff393dbe860
do
    mkdir "$work/$v"
    git archive "$v" src | tar -x -C "$work/$v"
    PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.clause_service
done
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.clause_service
chosen="$(.venv/bin/python -c 'from scripts.public_eval.clause_report import load, OUT; print(load(OUT)["selected"])')"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.clause_regression --shipping "$chosen"
.venv/bin/python -B -m scripts.public_eval.clause_report
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.clause_refusals --capture
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.clause_independent --capture data/local/inquiry-1227
git diff --exit-code -- docs/studio/field-validation
~~~

服务重放调用版本对应的真实准备、生成和核验流程。网关只回传原始答复，检查提示、输入和调用次数。对已存在的回放保留原耗时，避免把机器负载差异当作语义变化。原始推理的版本、数值精度和运行设备可能影响结果。完整复现历史回归还需早期本机输入及原始答复。以上命令不会下载模型，也不触碰工作台的会议库。

## 双人复核与裁决

本地命令先生成不含模型身份、研究意见、系统动作和统计结果的材料。两名读者各自用[离线复核页面](exchange-reader.html)打开同一份 `independent.json`，遵守[主类与子类约定](field-validation/cross-subtypes.md)。上下文用于理解，未引的段落不能为正确陈述补证。请妥善保管含原文的材料。使用两个独立输出后如出现分歧，只向第三人展示争议条目。第三人完成后才会得到重新计算的各策略结果。

~~~bash
.venv/bin/python -B -m scripts.public_eval.clause_human
.venv/bin/python -B -m scripts.public_eval.clause_human --ratings first.json second.json
.venv/bin/python -B -m scripts.public_eval.clause_human --ratings first.json second.json --adjudication third.json
~~~

无分歧时省略最后一步。如果只想先复核决策变化，三条命令均加 `--audit`，改用 `audit.json`。抽查保留全部新旧决定变化、隐藏复读不一致，以及最多各 12 条其他分歧与对照。只在已判读的子集内重算，不能外推总体效果。复核程序拒绝同一文件充当两名读者，无法认证读者身份。复核结果不改写研究标签。
