# 第十一批复算 · 版本、标签和成本

[结果与边界](turns-study.md) · [取样](field-validation/turns-source-qa.md) · [候选及退出条件](field-validation/turns-candidate.md) · [冻结清单](field-validation/turns-freeze.json)

## 只有发布源码时

以下在完整 1.78 源码根目录运行，可从归档复核决策、逐批约束、成本分母和交互页。首次安装需要软件源或本地缓存。复算不下载模型，不需要原始发言、个人身份、本机路径或密钥。

~~~sh
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for part in panels boundaries features fit encoder regression report queue slices length exhaustive cost diagnostics
do
  .venv/bin/python -B -m "scripts.public_eval.turns_$part"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

- `features` 逐行核对前九批数值与第十批新增材料，`fit` 通过匿名数值重拟合两个视角、留出折和分类阈值。主读的标注仍需要独立审阅。无法从公开计数反推每句话是否被正确标注。
- `regression` 还原 2,962 次旧请求的历史结果，`report` 根据冻结的门槛重新作出选择，再核对真实交付版回放。旧版身份单独核对，判读、动作和服务输入摘要互相绑定。第十批的原核验器在对照旧摘要前只还原了登记继任版本所需的两个调用点，旧票和判读未改。
- `queue` 在相同配额下比较两种分配，`slices` 逐组核对分母。试算页中的代价权重仅辅助讨论，不会更改任何上线选择。
- `diagnostics` 计算分歧边界、代号改判、三方同判和逐组剔除诊断，`encoder` 保留读不到的样本。`length` 核算短前缀、完整首答和两者之间的格式转移。
- `exhaustive` 是事后补充的对照检查。原始采集程序计数时提前保存了排序函数，覆盖穷举开关。比较自然回答时原[计数文件](field-validation/turns-fees-candidate.json)的穷举一列实际是普通执行。新程序避开该包装器，在生效的排序函数内检查每次阈值，单独记录请求和处理量，核对动作不变。原始记录仍保留。`cost` 的同机交替计时不使用原计数器。

## 独立判读

在有完整首答与本地缓存的环境执行。前两份问题各有 183 条不同模型改述与 16 个隐藏重复，分别打乱顺序。第三人只在判读者出现实质性分歧时阅读争议和穿插对照。可以在[本机证据复核表](exchange-reader.html)打开一份独立表，依[标签说明](field-validation/exchange-reading.md)和[子类口径](field-validation/cross-subtypes.md)判读。没有正式人工裁决前不得当作人工结果。

~~~sh
.venv/bin/python -B -m scripts.public_eval.turns_human
.venv/bin/python -B -m scripts.public_eval.turns_human --ratings first.json second.json
.venv/bin/python -B -m scripts.public_eval.turns_human --ratings first.json second.json --adjudication third.json
~~~

三行均追加 `--audit` 可改做困难项抽查。本机表单含原话，存放在 `data/local/turns-v1`。诊断样本有选择偏差。主读和试验作者不是独立的两名评审，隐藏复读也只检验同一次判读的稳定性。

## 具有相同的材料、模型和版本历史时

参照[上一批](round-replay.md)准备历史数据和两套生成器。要复核生成，请使用[1.77 登记版](https://github.com/ceres0/MeetingAgent/commit/eb5d3d64e4409a781637ff2043d899a55676a37a)及已固定的网页缓存。网页可能发生变化，必须符合访问约定。不能在原记录中替换页面或沿用不同首答的票。输入、输出词元序列、代号、引用次序或开发折变更都需要另一项试验。

~~~sh
set -eu
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
"$modelpy" -B -m scripts.public_eval.turns_inputs "$reader_dir"
.venv/bin/python -B -m scripts.public_eval.turns_boundaries --capture
.venv/bin/python -B -m scripts.public_eval.turns_wire --probe
for size in small large
do
  "$modelpy" -B -m scripts.public_eval.turns_wire --generate "$size"
done
~~~

`modelpy` 是包含本机 MLX 模型运行库的 Python 路径，`reader_dir` 下存放[复读器文件](field-validation/exchange-readers.json)。新试验须先锁定程序和门槛，再用 `turns_wire --display` 导出乱序材料，提交主读后使用 `turns_wire --seal` 封存。此后才查看模型票和产品动作。两种答案顺序都读一次，额外用可逆代号变化重读。中文编码器以 CPU 批量 8 条执行，使用[登记模型](../../../scripts/public_eval/enterprise_nli.py)和 Torch 2.8.0、Transformers 4.57.6、Tokenizers 0.22.2、Safetensors 0.8.0。独立采集时间不能代替已有记录。归档复查优先使用前面的无正文步骤。

~~~sh
"$modelpy" -B -m scripts.public_eval.turns_wire --reader "$reader_dir"
"$modelpy" -B -m scripts.public_eval.turns_diagnostics --reader "$reader_dir"
"$encoderpy" -B -m scripts.public_eval.turns_encoder --capture
~~~

已有首答和判读时，在完整 1.78 仓库中，用各版本自身的产品代码，调用当前仓库里的评测脚本。前十批的原始缓存须仍可读取。完整计时在没有原计时收据的独立工作副本中执行 `turns_cost --measure`，已有收据不覆盖。

~~~sh
set -eu
unset PYTHONPATH
.venv/bin/python -B -m scripts.public_eval.turns_wire --restore
.venv/bin/python -B -m scripts.public_eval.turns_wire --secondary
.venv/bin/python -B -m scripts.public_eval.turns_diagnostics --seal
.venv/bin/python -B -m scripts.public_eval.turns_service --controls
root="$(mktemp -d)"
first=74f2b9bc6f9498035c90c1ad5027a4deee934bc2
last=78fbcf011715960f7b357569e37acc7586a542ac
study=eb5d3d64e4409a781637ff2043d899a55676a37a
for v in "$first" "$last" "$study"
do
  mkdir "$root/$v"
  git archive "$v" src | tar -x -C "$root/$v"
  PYTHONPATH="$root/$v/src" .venv/bin/python -B -m scripts.public_eval.turns_service
done
for part in queue exhaustive regression
do
  PYTHONPATH="$root/$study/src" .venv/bin/python -B -m "scripts.public_eval.turns_$part" --capture
done
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.turns_regression --shipping previous
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.turns_service
.venv/bin/python -B -m scripts.public_eval.turns_report
git diff --exit-code -- docs/studio/field-validation
~~~
