# 第七批复算、复现与盲审

[产品取舍和实测](anchor-study.md) · [研究登记](field-validation/anchor-plan.md) · [准入条件](field-validation/anchor-candidate.md) · [冻结清单](field-validation/anchor-freeze.json)

## 无需原会议信息的复算

建议在 1.70 完整发布树运行。首次安装需要缓存或软件源。检查不需要任何模型密钥、本机权重或会议文件。

~~~bash
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
for check in boundaries fit regression report comparison aliases diagnosis provenance
do
  .venv/bin/python -B -m "scripts.public_eval.anchor_$check"
done
.venv/bin/python -B -m pytest -q tests/studio/test_anchor_*.py tests/studio/test_assertion_router.py
~~~

1. `boundaries` 核对 160 个企业窗口的结束位置判定。以[复看记录](field-validation/anchor-source-qa.md)为准，不改动锁定的输入。
2. `fit` 离线复训。输入只包含[数值特征与原判](field-validation/anchor-training.json)，训练使用 NumPy。可用会议编号检查是否分在同一折，编号不传给分类器。模型源文件可由相同输入完整复算。打分时只需要 Python 标准库。
3. `regression` 连续恢复[第一次全量重放](field-validation/anchor-history.json)和[针对误拦的复核差异](field-validation/anchor-reassessment.json)。保持第一至第三批原单条、第四至第六批全量及原单条口径，重叠的口径不能相加。
4. `report` 核对两名 AI 读者、引用、状态、费用、预登记与实际交付的一致性。条目动作 0 是展示，1 是撤下，2 是提醒且仍展示。计漏检时 0 和 2 同等处理。每个问题在原模型上只取第一次输出，若含多条，分别保留引用和次序，按整份回答判定是否含可见风险。同一句在同一窗口和相同引用下共用一次判读，每次真实输出都计入。空答和格式失败仍进入请求分母。
5. `comparison` 复算同层同数量追加撤下的条件分布、单纯固定阈值、按会议与合并系列重抽的区间。区间统一为“参照错误率减待测错误率”，正值表示减少。已撤下后恢复的条目单独计数。别把一段的两个生成器和多条陈述当成相互独立的会议。
6. `aliases` 只看能完整反向恢复的匿名标签替换，单列改写中明示标签和实际动作改变的条目。`diagnosis` 区分二元证据判断和同一本机复读器的五分类任务，核对每个选项顺序的选择、领先差值与控制门槛。细分类不能改写主读。

7. `provenance` 复算后验转写敏感性和正文照录切片。按语句去掉空白、标点和形如“答复方说”的引文前缀，保留数字分隔符、运算符、限定与否定。检查是否能在一轮引文中连续匹配、仅在其他轮中连续匹配或无法连续匹配。这个近似区分不保证字面一致就归属正确。另列去掉跨页补充、观众插入、机构代号疑点窗口的结果，只用于诊断。

复算验证记录间的一致性和数值结果。它无法证明原话抽取、AI 判读与自然场景中的语义判断都正确。检查范围以固定快照为准。

## 有授权来源和原始快照的本地研究

[上一批的准备](clause-replay.md)包括固定公开档案、早期排重清单和原答记录。网站内容可能更新，请按原发布方开放和授权范围使用。以下步骤在需要时访问已登记源站。内容只在 `data/local/anchor-v1` 保存。查询使用已登记的[公告 URL](field-validation/anchor-sources.json)和[圆桌地址](field-validation/anchor-panels.json)，不搜索替补。HTML 页边广告、排版或脚本发生改变也会触发摘要不符，此时使用原始缓存或另开新研究。不执行网页脚本，不下载页面的媒体。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.anchor_pdf --fetch
uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 \
  python -B -m scripts.public_eval.anchor_pdf --reference
.venv/bin/python -B -m scripts.public_eval.anchor_pdf --check
.venv/bin/python -B -m scripts.public_eval.anchor_panels --fetch
.venv/bin/python -B -m scripts.public_eval.anchor_visits
.venv/bin/python -B -m scripts.public_eval.anchor_inputs
.venv/bin/python -B -m scripts.public_eval.anchor_boundaries --capture
.venv/bin/python -B -m scripts.public_eval.anchor_features
~~~

在[生成前的 1.69 完整快照](https://github.com/ceres0/MeetingAgent/commit/e48123e31ed01e70a335bd146c59d4d6057e608e)根目录备齐同一相对位置的输入、此前的首答和[本机推理解释器及权重](exchange-replay.md)。`modelpy` 为配置好的解释器，`reader_dir` 为 [q35 模型目录](field-validation/exchange-readers.json)的父目录。未准备好原始快照和本机模型时使用上方公开复算即可。

~~~bash
set -eu
export TRANSFORMERS_OFFLINE=1 HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
  PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.anchor_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.anchor_wire --reader "$reader_dir"
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.anchor_typeread --reader "$reader_dir"
~~~

另行预登记时，`anchor_wire --display` 在本机输出匿名打乱的待判顺序，包含隐藏重复和控制题。只有主读意见按 `--seal` 固定后，才可查看后面的复读与服务结果。复现既有研究时不要重建评分。只需在 1.70 树备齐同一份输入和分批原答缓存，运行 `--restore` 核对每条文本、模型、引文及打乱顺序。不同硬件、库或解码方式得到的首答可能不同，此时不得使用旧票。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.anchor_wire --restore
.venv/bin/python -B -m scripts.public_eval.anchor_wire --secondary
.venv/bin/python -B -m scripts.public_eval.anchor_typeread --seal
.venv/bin/python -B -m scripts.public_eval.anchor_service --controls
work="$(mktemp -d)"
for v in 74f2b9bc6f9498035c90c1ad5027a4deee934bc2 3b0bd791464bec8736402406991973d4883a7b3a e48123e31ed01e70a335bd146c59d4d6057e608e
do
  mkdir "$work/$v"
  git archive "$v" src | tar -x -C "$work/$v"
  PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.anchor_replay
  if [ "$v" != 74f2b9bc6f9498035c90c1ad5027a4deee934bc2 ]
  then
    PYTHONPATH="$work/$v/src" .venv/bin/python -B -m scripts.public_eval.anchor_aliases --capture
  fi
done
PYTHONPATH="$work/e48123e31ed01e70a335bd146c59d4d6057e608e/src" .venv/bin/python -B -m scripts.public_eval.anchor_regression --recheck
picked="$(.venv/bin/python -c 'from scripts.public_eval.anchor_report import load, OUT; print(load(OUT)["selected"])')"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.anchor_regression --shipping "$picked"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.anchor_replay
.venv/bin/python -B -m scripts.public_eval.anchor_report
.venv/bin/python -B -m scripts.public_eval.anchor_provenance --capture
git diff --exit-code -- docs/studio/field-validation
~~~

冻结的 `anchor_service.replay` 将同名的 `target` 同时传给 Python 的 `patch.multiple` 和被替换模块，首次运行在进入回放前失败。复现需从 1.70 的 `anchor_replay` 启动，它用 `patch.object` 单独绑定这个函数，退出恢复。其余参数、版本身份校验、调用和计时均使用原代码。

四个服务快照只调用返回同一原答的回放网关，核对输入、提示与调用次数。回放计时保留首次值。重复回放不应生成任何新回答。训练和核验使用不同于生成的解释器，未配置网络模型也可以运行。

## 两份独立盲评及第三人裁决

原文和首答只在本机提供。先用以下第一行生成 `review-one.json` 与 `review-two.json`，分别在[离线评分页](exchange-reader.html)打开。按[分类说明](field-validation/cross-subtypes.md)核对每一条的主张和实际引用。两份题的次序、重复位置和指纹不同。每个人的第一票进入比较，重复票单独检查。

~~~bash
.venv/bin/python -B -m scripts.public_eval.anchor_human
.venv/bin/python -B -m scripts.public_eval.anchor_human --ratings a.json b.json
.venv/bin/python -B -m scripts.public_eval.anchor_human --ratings a.json b.json --adjudication c.json
~~~

第二行如有争议，生成独立的 `resolve-*.json`，仅向第三人展示打乱的争议题和少量对照。原有同意项不被改判。无争议则跳过最后一行。若只抽查，三条命令都加 `--audit`，使用 `audit-one.json` 和 `audit-two.json`。抽查包含改变动作的样本、跨页问题和部分分歧与对照，只可就抽查本身下结论。工具校验指纹和引用，不能证明实际读者身份。任何新判读都不修改已登记标签。
