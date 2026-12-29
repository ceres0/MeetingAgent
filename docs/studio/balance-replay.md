# 第八批 · 从匿名表复算，或在本机重新盲读

[验证报告](balance-study.md) · [候选策略](field-validation/balance-candidate.md) · [来源复核](field-validation/balance-source-qa.md) · [条件和文件清单](field-validation/balance-freeze.json) · [上批复算](anchor-replay.md)

## 快速复算

在完整的 1.72 发布树根目录执行。首次安装要有依赖源或本地缓存。复算本身只读代码和匿名数值，不需要模型密钥、权重或私人会议。

~~~bash
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
for step in boundaries fit regression report comparison aliases consistency provenance forums stability losses
do
  .venv/bin/python -B -m "scripts.public_eval.balance_$step"
done
.venv/bin/python -B -m pytest -q tests/studio/test_balance_*.py tests/studio/test_support_policy.py
~~~

1. `boundaries` 核对窗口位置和十个页末标记的完整性。原有双解析抽取和目视核对需要相应原件。
2. `fit` 从[七批数值表](field-validation/balance-training.json)重新训练并比较分组、整批留出、全量重训与发布代码。分组号不进入评分，输入不含原文。训练用 NumPy，产品评分只用 Python 标准库。早期未入选的试验保留[汇总](field-validation/balance-experiments.json)。正式参数可完整复算。恢复了哪些内容要单独看 `regression` 的完整服务重放。
3. `regression` 核对七批原始口径，包含初期未计分的请求位置。末四批原单条为重叠切片，不能再累加。 `report` 核对这次所有首答、出处、选项、重复项、版本、计数、预算和最终交付。动作 0 是展示，1 是撤下，2 是提醒后展示。未决、空答、格式失败单列，一条错误导致整答撤下时，其他正确内容的损失也要计入。
4. `comparison` 计算同层相同撤下量时的随机分布和固定排序，另按窗口或更保守的系列分组重抽。区间以参照减去被比较方案，正的漏检差值表示少漏，负的误拦差值表示误拦增加。条件随机比较只匹配审核量，不能推断产品整体效果。
5. `aliases` 对可以完全还原的说话人字母轮换及虚构姓名测试另报动作变化。 `consistency` 比较本地复读器能见背景与只能看引用时的差异，明确题型控制和解释限制。 `provenance` 对连续照录、错引和其他改述分层。 `forums` 区分双人、多方和有标题线索的真实论坛。上述切片不改变发布决定。
6. `stability` 逐次移除一个完整系列，计算漏检与误拦变化范围、主体和暗因的合计、分组胜负与多重比较校正。它不会改动事前选择。[诊断登记](field-validation/balance-stability.md)

7. `losses` 复算原有误拦是在早期就存在，还是来自多轮检查，另列所有新增动作。复核具体错误码要用原服务和本地原始材料。

公开复算能核对记录是否一致、计数是否正确，不能从数值表恢复原话或证明判读一定准确。

## 人工复核

直接用本机浏览器打开[离线盲读页](exchange-reader.html)。建议先做九道合成练习，覆盖说话人、行动方、引用缺失、虚构目的、范围、未回答问题和难判。先选择关键原话和主要分类，再查看解析。页面分别反馈首次分类和遗漏的关键引文。练习可以跳过，退出即清空，不产生评分文件。

正式判读时可以使用 **只看纪要引用**，再展开上下文理解代词和问题主题。切换视图不会更改判断依据。判为有依据时，不能勾选引文之外的段落。看到错误时可用其他段落定位错引。查看[分类说明](field-validation/cross-subtypes.md)和[语义判读口径](field-validation/exchange-reading.md)。切换候选恢复完整视图。每个人应使用单独的判读包，不查看模型和另一位的意见。

在本机有对应原件与答复时运行以下步骤。第一行生成两份匿名表，分别由不同读者独立完成。第二行核对双方的有效评分。若存在分歧，将新生成的裁决表交给第三人，再运行第三行。第三人只能看到争议和混入的对照，原先同判的项目保持不动。

~~~bash
.venv/bin/python -B -m scripts.public_eval.balance_human
.venv/bin/python -B -m scripts.public_eval.balance_human --ratings a.json b.json
.venv/bin/python -B -m scripts.public_eval.balance_human --ratings a.json b.json --adjudication c.json
~~~

判读包保存在 `data/local/balance-v1/`，完整材料为 `review-one.json` 和 `review-two.json`。小范围抽查时三行都加 `--audit`，分别使用 `audit-one.json` 与 `audit-two.json`。抽查包含新旧决策改变、跨页资料和部分争议与对照，不能据此估计总体正确率。导出文件只含标签、指纹与证据序号。工具不能证明操作人的身份。任何人工复核都与归档主读分开。

## 需要原件的本地复现

[试验快照](https://github.com/ceres0/MeetingAgent/commit/7fe1b09f0a09d10b3814f0da505340f03ffa2870)包含 1.71 的程序和登记清单。使用对应旧版公开资料与缓存，依次参照[第七批的准备](anchor-replay.md)。请遵守各发布方的访问约定与使用范围。网站内容可能变化，页面摘要不同需要原始快照或新的独立登记。不能拿更换过的会议或回答套用旧标签。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.balance_pdf --fetch
uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 \
  python -B -m scripts.public_eval.balance_pdf --reference
.venv/bin/python -B -m scripts.public_eval.balance_pdf --check
.venv/bin/python -B -m scripts.public_eval.balance_panels --fetch
.venv/bin/python -B -m scripts.public_eval.balance_inputs
.venv/bin/python -B -m scripts.public_eval.balance_boundaries --capture
.venv/bin/python -B -m scripts.public_eval.balance_features
~~~

本机生成要在上方 1.71 试验快照运行，并备齐[本地模型与运行环境](exchange-replay.md)。`modelpy` 为含 MLX 的本地 Python，`reader_dir` 为[复读器](field-validation/exchange-readers.json)的权重父目录。输入文件摘要、批次、模型和词元序列都要匹配，输入或环境不同可能无法精确复现。

~~~bash
set -eu
export TRANSFORMERS_OFFLINE=1 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
  PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.balance_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.balance_wire --reader "$reader_dir"
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.balance_context --reader "$reader_dir"
~~~

新研究的盲读顺序由 `balance_wire --display` 生成，含隐藏重复和独立对照。首次判读提交到 `balance_wire --seal` 后才可查看其他意见与产品动作。复现本研究时沿用已封存的首票，不要重建标签。以下在 1.72 的源码根目录，依赖已归档的本机原始问答与复读分数。先核对材料，再逐个版本运行，不会向模型供应商重新请求生成。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.balance_wire --restore
.venv/bin/python -B -m scripts.public_eval.balance_wire --secondary
.venv/bin/python -B -m scripts.public_eval.balance_context --seal
.venv/bin/python -B -m scripts.public_eval.balance_service --controls
work="$(mktemp -d)"
old=74f2b9bc6f9498035c90c1ad5027a4deee934bc2
prev=00da4e2fa812a053fbe87b393ed6d949b858c215
test_build=7fe1b09f0a09d10b3814f0da505340f03ffa2870
for v in "$old" "$prev" "$test_build"
do
  mkdir "$work/$v"
  git archive "$v" src | tar -x -C "$work/$v"
  if [ "$v" = "$old" ]
  then
    PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.balance_legacy
  else
    PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.balance_service
    PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.balance_aliases --capture
  fi
done
PYTHONPATH="$work/$test_build/src" .venv/bin/python -B -m scripts.public_eval.balance_regression --capture
selected="$(.venv/bin/python -c 'from scripts.public_eval.balance_report import load, OUT; print(load(OUT)["selected"])')"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.balance_regression --shipping "$selected"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.balance_service
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.balance_losses --capture
.venv/bin/python -B -m scripts.public_eval.balance_report
.venv/bin/python -B -m scripts.public_eval.balance_provenance --capture
.venv/bin/python -B -m scripts.public_eval.balance_forums --register
git diff --exit-code -- docs/studio/field-validation
~~~

1.56 还没有新的提示模块。首次从 `balance_service` 导入后续抽样代码时，回放在读取答案之前失败。`balance_legacy` 只提供三项已经封存的路径，核对 1.56 的版本、服务与守卫摘要，仍使用同一个冻结回放函数。其他三个版本直接运行该函数。

第八批交付后的全量测试发现，第七批模拟异常的单测通过当前包版本查旧表，未能进入预定的清理路径。[单测](../../tests/studio/test_anchor_provenance.py)只在模拟中指定 1.70.0，退出后恢复。核对第八批冻结清单时仅逆向移除这条测试设置，再比对全部原字节。生成快照、服务动作与准入判定均未改动。

计时字段保留首次回放值。读者、判读表和实际执行指纹分别记录。官方档案只含数字与来源指引，不含原话、个人笔记、生成回答、凭据或本机路径。
