# 第十三批复算 · 先做证据定位，再比较去留

[结论](executive-study.md) · [入组](field-validation/executive-source-qa.md) · [选择约定](field-validation/executive-candidate.md) · [计时方法](field-validation/executive-cost.md)

## 只用公开文件

在当前发布分支执行，安装依赖后可以断网。数字记录能复算去留和准入结论，具体语义仍要看原话才能复核。

~~~sh
set -eu
uv sync --frozen --extra codex
for task in panels boundaries questions development regression report checks reconstruction slices cost
do
  .venv/bin/python -B -m "scripts.public_eval.executive_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

1. [研究版文件与判定规则](https://github.com/ceres0/MeetingAgent/commit/a1ff5084ea3d0df930e5f04075a569a28eb57f61)锁定首答、候选开关和计数方法。第十二批用作开发材料，[消融](field-validation/executive-development.json)属于旧数据分析，不参与新组准入。旧动作从前次记录和变动位置还原，校验整套序列，不以变化清单的长度代替总请求数。
2. [隐藏引用表](https://github.com/ceres0/MeetingAgent/commit/0a53cb564c7000f328287aa425170c89091304d8)只含发言编号和判断。先不看模型引用，从每场抽一项判能否找到足够证据。随后对[混排主表](https://github.com/ceres0/MeetingAgent/commit/2f820715359816af72fa484aa71f31e972ad8fdb)单独给出判断。两次均由同一开发者 AI 执行。匿名首读保存后再复读与回放。
3. `report` 复算两套参照、控制例、重读、整答结果、费用和交付版。三档依序选用，对任一参照超限就不能切换。`checks` 复算选项换序、代号变化、短输入的中文推断、意见分歧、逐企业剔除和同额撤下排序。`reconstruction` 仅核对隐藏引用任务，不改判。`cost` 从原计时表还原轮换次序。

## 持有原始缓存和模型时

依照[环境](turns-replay.md)准备本地模型和原文。公开网页可能变化，只有页面摘要、连续发言、提示、生成词元、读者输入与顺序都匹配时才可复用判断。重建时用新的试验目录，不覆盖已存记录。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.executive_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.executive_wire --restore
python -B -m scripts.public_eval.executive_human
~~~

用各自版本的独立源码树和当前评测脚本重放。1.79 复验其第一档，1.78、1.80、1.82 在每一项上核对，1.81 评测全部选择和消融。计时账本在交付版记录一次。日常复算不使用 `--measure`、`--capture` 或 `--write`。

~~~sh
.venv/bin/python -B -m scripts.public_eval.executive_service --controls
for dir in v156 v178 v179 v180 v181 v182
do
  PYTHONPATH="$TREES/$dir/src" .venv/bin/python -B -m scripts.public_eval.executive_service
done
.venv/bin/python -B -m scripts.public_eval.executive_report
~~~

## 人工复核入口

在[离线判读页](exchange-reader.html)分别打开 `data/local/executive-v1/review-one.json` 与 `review-two.json`，每份只交给一位独立读者。用 `executive_human --ratings first.json second.json` 生成第三人裁决表，有争议时追加 `--adjudication third.json`。空表和裁决表不自动对外发送，文件中有真实材料。使用 `--audit` 的抽查表集中于分歧和变动，不能估算整批准确率。最终指标仍须同时报告一致性、样本量和争议率。
