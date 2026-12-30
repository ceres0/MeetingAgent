# 第十六批复算 · 先做证据定位，再比较去留

[结论](dialogues-study.md) · [入组](field-validation/dialogues-source-qa.md) · [选择约定](field-validation/dialogues-candidate.md) · [计时方法](field-validation/dialogues-cost.md)

## 只用公开文件

在当前发布分支执行，安装依赖后可以断网。数字记录能复算去留和准入结论，具体语义仍要看原话才能复核。

~~~sh
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for task in panels boundaries observations fit regression report checks reconstruction reliability slices cost intervals
do
  .venv/bin/python -B -m "scripts.public_eval.dialogues_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

1. [研究版文件与判定规则](https://github.com/ceres0/MeetingAgent/commit/b2db67afd398f781e957ee3bec66fb2bfeffbc26)锁定首答、候选开关和计数方法。历史十五批用于开发。只读取先前产品可见、边界有效且有判读的位置，重拟合 78 项匿名度量的组合模型。旧动作从前次记录和变动位置还原，校验整套序列，不以变化清单的长度代替总请求数。
2. [隐藏引用表](https://github.com/ceres0/MeetingAgent/commit/934a8def43ddf9966eed647adc11e2b62fa4ea18)只含发言编号和判断。先隐藏模型引用，查找全部不同陈述的支持集。随后对[混排主表](https://github.com/ceres0/MeetingAgent/commit/1a97d978e88a60bfe6d25d2b36172dd52af28234)单独给出判断。两次均由同一开发者 AI 执行。匿名首读保存后再复读与回放。
3. `report` 复算两套参照、控制例、重读、整答结果、费用和交付版。三档依序选用，对任一参照超限就不能切换。`checks` 复算选项换序、代号变化、短输入的中文推断、意见分歧、逐企业剔除和同额撤下排序。`reconstruction` 仅核对隐藏引用任务，不改判。`cost` 从原计时表还原轮换次序。

## 持有原始缓存和模型时

依照[环境](turns-replay.md)准备本地模型和原文。公开网页可能变化，只有页面摘要、连续发言、提示、生成词元、读者输入与顺序都匹配时才可复用判断。重建时用新的试验目录，不覆盖已存记录。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.dialogues_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.dialogues_wire --restore
python -B -m scripts.public_eval.dialogues_human
~~~

用各自版本的独立源码树和当前评测脚本重放。1.85 复验其第一档，1.78 和 1.86 要求每一项相同，1.87 评测全部选择和消融。1.88 验证去留、提醒、费用和控制例与选定设置吻合。计时账本在交付版记录一次。日常复算不使用 `--measure`、`--capture` 或 `--write`。

~~~sh
.venv/bin/python -B -m scripts.public_eval.dialogues_service --controls
for dir in v156 v178 v185 v186 v187 v188
do
  PYTHONPATH="$TREES/$dir/src" .venv/bin/python -B -m scripts.public_eval.dialogues_service
done
.venv/bin/python -B -m scripts.public_eval.dialogues_report
~~~

## 审核顺序和成本

1. 首答用两种本机模型各一次。若要在本机复刻原始生成，使用[研究登记时的版本](https://github.com/ceres0/MeetingAgent/commit/b2db67afd398f781e957ee3bec66fb2bfeffbc26)和冻结的页面缓存、文本、模型与词元表。运行 `dialogues_wire --generate small` 和 `--generate large`，逐批检验缓存输入摘要。交付版可能已切换默认值，生成阶段应使用登记版。每次重建用独立工作目录。
2. `dialogues_wire --display`、`dialogues_reconstruction --display` 产生的两份表都含真实资料。先完成隐去引用的重建并封存，再独立阅读混排主表、封存判断。禁止看到系统动作后改判或只重读失败例。
3. `dialogues_wire --reader "$READER_ASSETS"` 和 `dialogues_checks --reader "$READER_ASSETS"` 分别生成两种次序、代号旋转的独立复读。共享的只是固定提示前缀，提交给模型的内容与主表判读相互隔离。短输入模型使用 `dialogues_checks --encoder`。报告中区分这种额外研究成本与应用中的一次问答。
4. [配对区间](field-validation/dialogues-intervals.md)使用固定种子整组重采样。方案在全部新首答前锁定。与[逐组剔除](field-validation/dialogues-leave-one.json)和[分歧改判](field-validation/dialogues-uncertainty.json)回答不同问题，都不用于挑选模型。配对控制例读取四位记录的第二位，与[第十四批的统计修订](summit-replay.md)保持一致。

## 对照与标签核验

[完整重建](field-validation/dialogues-source-reading.json)与主读只共享材料和同一个开发读者，不能算两张独立票。[交集复算](field-validation/dialogues-reliability.json)对全部主读编号检查一一覆盖。第三方短文本推断缺少足够长度时跳过整条。未把复读或重建结果用作改阈值的反馈。消融的去留和同额分配通过[逐项排序记录](field-validation/dialogues-ordering.json)复算。回放的费用账本还会校验每个开关下的新增调用与提前退出次数。

## 人工复核入口

在[离线判读页](exchange-reader.html)分别打开 `data/local/dialogues-v1/review-one.json` 与 `review-two.json`，每份只交给一位独立读者。用 `python -B -m scripts.public_eval.dialogues_human --ratings first.json second.json` 生成第三人裁决表，有争议时追加 `--adjudication third.json`。两份完整表各 96 项，定向抽查各 61 项。空表和裁决表不自动对外发送，文件中有真实材料。使用 `--audit` 的抽查表集中于分歧和变动，不能估算整批准确率。最终指标仍须同时报告一致性、样本量和争议率。
