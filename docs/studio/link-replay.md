# 第四批 · 如何复算和复核

这一批检验业务活动中的做法、目的和结果。题目和前三轮有区别。见[预登记](field-validation/link-plan.md)、[技术选择](field-validation/link-candidate.md)、[提问兼容记录](field-validation/link-eligibility.md)、[完整结果](link-study.md)。下面的命令默认从发布版本的受信任工作树运行。

## 一、无需原文的检查

首次用 `uv sync --frozen` 安装依赖。公开仓库只含匿名判断、发言序号、输入摘要、数字特征、控制试验的类别和服务动作。不需要密钥。

```bash
.venv/bin/python -m scripts.public_eval.link_report
.venv/bin/python -m scripts.public_eval.link_history
.venv/bin/python -m scripts.public_eval.field_scorecard
uv run --frozen --extra speech --group speech-eval python -m scripts.public_eval.link_fit
```

最后一步需要 NumPy，复算分组折号、两种训练样本、54 项参数组合和发布系数。允许不同平台浮点运算的舍入误差，判断计数必须相同。仅重训前两轮的数值记录，不用第三或第四轮。公开表不能独立证明每一条语义标签正确。

## 二、恢复本机原始材料

先按[前三轮复算](exchange-replay.md)准备排重使用的公开归档、原始模型输出和 `test-pack.json`、两份不同目录的 `cross-pack.json`。本轮讨论来自同一固定 CC0 档案中从未参与早前试验的十份[行业活动候选](field-validation/link-discussions.json)。另需 [300 份公开业绩说明会公告](field-validation/link-pdf.json)。仅按已登记的来源地址和使用条件取回，禁止把原稿、逐字稿缓存或模型放入提交。目录内容会变化，重新搜索无法保证得到相同文件。

```bash
set -eu
.venv/bin/python -m scripts.public_eval.link_pdf --fetch
uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 \
  python -m scripts.public_eval.link_pdf --reference
.venv/bin/python -m scripts.public_eval.link_pdf --check
.venv/bin/python -m scripts.public_eval.link_inputs
```

本机输入位于 `data/local/link-v1/link.json`。若要重做许可内的目录检索，另需历史目录快照。复验时不要覆盖或改写首次请求清单。相同公司、文件、会议组和文本重合分别核对。两问两答要在两个解析器得到同页的相邻一致段落，不能把跳过的发言补成自然上下文。

## 三、按封存版本生成

生成需要[前三轮环境说明](exchange-replay.md)中的 Apple Silicon 和相同本机权重。下文的 `modelpy` 指已装好依赖的解释器绝对路径，`reader_dir` 指独立复读模型父目录。切到 [72eb484 的独立完整工作树](https://github.com/ceres0/MeetingAgent/commit/72eb484a1b1a85e158b1850ba9a8c5464d61b8ca)，按相同的相对位置放好输入和权重。先前 [b1365f9](https://github.com/ceres0/MeetingAgent/commit/b1365f9) 的评测意图检查没有识别初稿题目，没有开始首批推理。保留两个封存文件，不将兼容性检查写成一次模型失败。核验阶段不改变生成协议。

```bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
  PYTHONPATH=src "$modelpy" -m scripts.public_eval.link_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -m scripts.public_eval.link_wire --reader "$reader_dir"
```

这里的 `cross-*-prior*.json` 沿用批处理文件前缀，实际输出都在 `link-v1`。把该目录连同分批文件和汇总文件放回发布工作树对应位置。仅在相同样本和相同答案上使用旧标签。不同机器可能因推理库、批顺序和浮点误差出现不同答案。若任何输出或引文改变，请另建试验并重新判读。

```bash
.venv/bin/python -m scripts.public_eval.link_wire --restore
.venv/bin/python -m scripts.public_eval.link_verify_reader
```

第一条命令验证首次回答的指纹、样本顺序和服务请求。第二条逐项核对自然样本及控制样本的复读票、选项次序和输入摘要，不用新机器的耗时覆盖原始记录。只做公开复算可以跳过两项。

## 四、原版本服务回放

在发布工作树运行。保留完整的 Git 历史。使用不含可编辑安装的干净源码导出，让 Python 只用对应的应用程序。第四批历史回放分别用最初、当前、候选和实际交付四个版本，所有模型答复由已封存的本地响应代替。可选 NLI 仍需真实本地运行。

```bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for v in 74f2b9b 0c1b18e 72eb484
do
  mkdir -p "data/local/replay/$v"
  git archive "$v" src | tar -xf - -C "data/local/replay/$v"
done

.venv/bin/python -m scripts.public_eval.link_reliability --prepare
base=data/local/replay/74f2b9b/src
PYTHONPATH="$base" .venv/bin/python -B -m scripts.public_eval.link_legacy --history
PYTHONPATH="$base" .venv/bin/python -B -m scripts.public_eval.link_legacy --controls
PYTHONPATH="$base" "$modelpy" -m scripts.public_eval.link_legacy --nli data/local/inquiry-1227
for src in data/local/replay/0c1b18e/src data/local/replay/72eb484/src src
do
  PYTHONPATH="$src" .venv/bin/python -B -m scripts.public_eval.link_service --history
  PYTHONPATH="$src" .venv/bin/python -B -m scripts.public_eval.link_service --controls
  PYTHONPATH="$src" "$modelpy" -m scripts.public_eval.link_service --nli data/local/inquiry-1227
done
.venv/bin/python -m scripts.public_eval.link_report --capture
.venv/bin/python -m scripts.public_eval.link_report --release
```

1.56 的原始包没有后来的多轮意图和核验模块。直接加载新评测脚本在进入评分前就会失败。最终用 `link_legacy` 在干净的 [74f2b9b](https://github.com/ceres0/MeetingAgent/commit/74f2b9bc6f9498035c90c1ad5027a4deee934bc2) 导出上运行。入口校验旧版两份核心文件，并拒绝包含后期提示或核验器的目录。模型调用、输出状态与原系统指令均在同一套服务重放逻辑中检查。初期临时补入提示模块的目录没有参与计数。

若要从旧首答重新提取训练向量，用以下单独的临时目录。它保留原 1.62 服务的核验文件，只加入离线统计所需的特征与系数模块。已完成的 1.62 重放目录保持原样。

```bash
work=$(mktemp -d)
git archive 0c1b18e src | tar -xf - -C "$work"
git archive 72eb484 src/meeting_agent/studio/joint_evidence.py \
  src/meeting_agent/studio/joint_weights.py | tar -xf - -C "$work"
PYTHONPATH="$work/src" uv run --frozen --extra speech --group speech-eval \
  python -B -m scripts.public_eval.link_fit --extract
```

训练向量的抽取还需首轮开发组的本地原始输出、`dev-pack.json` 与匿名主读。若只要检查是否能重训与动作是否一致，使用第一节的公开数字版。

## 五、独立判读和裁决

仅在本地生成和使用原话判读包。每位读者独立打开[离线判读页](exchange-reader.html)，按时间顺序看问题、发言和原始引文，提交主类、证据依据及发言号。细分记录下的“发言人换了”和“执行方换了”要区分。对因果应区别隐含手段、明确新增原因、方向和条件。系统只检查文件与材料指纹是否一致，无法认证读者身份或替代人的判断。

```bash
.venv/bin/python -m scripts.public_eval.exchange_human --link
.venv/bin/python -m scripts.public_eval.exchange_human --link --ratings a.json b.json
.venv/bin/python -m scripts.public_eval.exchange_human --link --ratings a.json b.json --adjudication c.json
```

第一步输出本机 `independent.json`。有分歧时，第二步生成不含原投票的 `disputed-*.json`，由第三位独立读者在相同页面判读，最后一步合并。没有分歧时不必走第三步。投票文件不能相同。角色或因果细分不同、判断依据不同、证据完全无交集也会进入争议。复核不覆盖研究主标签。

时间有限时，在上述三条命令都加 `--audit`。使用 `audit.json` 进行最多 32 条的短抽查。取最多 16 条会影响策略比较的分歧、8 条其他分歧、8 条一致对照。按独立散列混排，结果只报告选中记录，不用于估计总体准确率。第二批和第三批也可将 `--link` 换为 `--cross` 或 `--owner`，全量细分可加 `--detailed`。旧版独立包仍用原来的主类和证据格式。
