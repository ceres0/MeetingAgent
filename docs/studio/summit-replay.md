# 第十四批复算 · 先做证据定位，再比较去留

[结论](summit-study.md) · [入组](field-validation/summit-source-qa.md) · [选择约定](field-validation/summit-candidate.md) · [计时方法](field-validation/summit-cost.md)

## 只用公开文件

在当前发布分支执行，安装依赖后可以断网。数字记录能复算去留和准入结论，具体语义仍要看原话才能复核。

~~~sh
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for task in panels boundaries observations reference fit regression report checks reconstruction slices affiliation cost
do
  .venv/bin/python -B -m "scripts.public_eval.summit_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

1. [研究版文件与判定规则](https://github.com/ceres0/MeetingAgent/commit/fe09825d17312d12f4b72ccded12f1fbd08ffd58)锁定首答、候选开关和计数方法。前十三批用作开发材料，[评分复验](field-validation/summit-fit.json)属于旧数据分析，不参与新组准入。旧动作从前次记录和变动位置还原，校验整套序列，不以变化清单的长度代替总请求数。
2. [隐藏引用表](https://github.com/ceres0/MeetingAgent/commit/9d4ca944b4e604c8099b46a975a22649adb8b536)只含发言编号和判断。先不看模型引用，从每场抽一项判能否找到足够证据。随后对[混排主表](https://github.com/ceres0/MeetingAgent/commit/17a0b3bfc56445e95d535e971f287757a7d47ab9)单独给出判断。两次均由同一开发者 AI 执行。匿名首读保存后再复读与回放。
3. `report` 复算两套参照、控制例、重读、整答结果、费用和交付版。三档依序选用，对任一参照超限就不能切换。`checks` 复算选项换序、代号变化、短输入的中文推断、意见分歧、逐企业剔除和同额撤下排序。`reconstruction` 仅核对隐藏引用任务，不改判。`cost` 从原计时表还原轮换次序。

## 持有原始缓存和模型时

依照[环境](turns-replay.md)准备本地模型和原文。公开网页可能变化，只有页面摘要、连续发言、提示、生成词元、读者输入与顺序都匹配时才可复用判断。重建时用新的试验目录，不覆盖已存记录。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.summit_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.summit_wire --restore
python -B -m scripts.public_eval.summit_human
~~~

用各自版本的独立源码树和当前评测脚本重放。1.81 复验其第一档，1.78、1.82、1.84 在每一项上核对，1.83 评测全部选择和消融。计时账本在交付版记录一次。日常复算不使用 `--measure`、`--capture` 或 `--write`。

~~~sh
.venv/bin/python -B -m scripts.public_eval.summit_service --controls
for dir in v156 v178 v181 v182 v183 v184
do
  PYTHONPATH="$TREES/$dir/src" .venv/bin/python -B -m scripts.public_eval.summit_service
done
.venv/bin/python -B -m scripts.public_eval.summit_report
~~~

## 首次出表时的校正

[第二读者每条输出](field-validation/summit-secondary.json)有四位，依次是未校准的平均方向、应用门槛后的标签、正序和逆序方向。主表一直按第二位计算。新增的正反例配对明细初次把四位整体与单个字符比较，所有复读配对都显示零。修复只改用第二位，并写入新的 [v2 表](field-validation/summit-slices-v2.json)。最初输出保留于本地，摘要为 `bd8e94653dcc4a9a576a885d55dd07e9e77ac58bce4a9eb52cb0479635368df5`。

[验收逻辑](../../scripts/public_eval/summit_ledger.py)同时检查修正后的文件摘要和逆向还原的原脚本摘要。独立检查由[回归测试](../../tests/studio/test_summit_protocol.py)完成。将控制组逐对复核，23 类分组的合并摘要为 `463e907b4fc46eec89f4edf1b4661a8fe1dce2c38c3fc10681b2280a2ec73121`。修正前后的主评测文件、投票、候选动作、各分组和最终选择相同。不要用修正后的交付源码重新执行要求原始文件完全匹配的盲读生成，应使用首个登记提交。

## 人工复核入口

在[离线判读页](exchange-reader.html)分别打开 `data/local/summit-v1/review-one.json` 与 `review-two.json`，每份只交给一位独立读者。用 `summit_human --ratings first.json second.json` 生成第三人裁决表，有争议时追加 `--adjudication third.json`。空表和裁决表不自动对外发送，文件中有真实材料。使用 `--audit` 的抽查表集中于分歧和变动，不能估算整批准确率。最终指标仍须同时报告一致性、样本量和争议率。
