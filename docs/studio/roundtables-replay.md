# 第十七批复算 · 先做证据定位，再比较去留

[结论](roundtables-study.md) · [入组](field-validation/roundtables-source-qa.md) · [选择约定](field-validation/roundtables-candidate.md) · [计时方法](field-validation/roundtables-cost.md)

## 只用公开文件

在当前发布分支执行，安装依赖后可以断网。数字记录能复算去留和准入结论，具体语义仍要看原话才能复核。

~~~sh
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for task in panels boundaries pilot observations fit aliases regression report checks reconstruction reliability slices cost intervals lookup
do
  .venv/bin/python -B -m "scripts.public_eval.roundtables_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

1. [研究版文件与判定规则](https://github.com/ceres0/MeetingAgent/commit/8ff1c14ad4183cf7486bd247a5f7b5010da00766)锁定首答、候选开关和计数方法。历史十六批用于开发。只读取先前产品可见、边界有效且有判读的位置，重拟合 两套匿名度量的组合模型（249 和 230 列）。旧动作从前次记录和变动位置还原，校验整套序列，不以变化清单的长度代替总请求数。
2. [隐藏引用表](https://github.com/ceres0/MeetingAgent/commit/57af86f7b22e9d3201d0fd5f6706287e2b1d8ae6)只含发言编号和判断。先隐藏模型引用，查找全部不同陈述的支持集。随后对[混排主表](https://github.com/ceres0/MeetingAgent/commit/f1087eb35a7dbb33bade4fc90a73af0e00a30d84)单独给出判断。主读卡片随机打散，按可逆性更换署名代号，隐藏重复标记。两次均由同一开发者 AI 执行。匿名首读保存后再复读与回放。
3. `report` 复算两套参照、控制例、重读、整答结果、费用和交付版。三档依序选用，对任一参照超限就不能切换。`checks` 复算选项换序、代号变化、短输入的中文推断、意见分歧、逐企业剔除和同额撤下排序。`reconstruction` 仅核对隐藏引用任务，不改判。`cost` 从原计时表还原轮换次序。

## 持有原始缓存和模型时

依照[环境](turns-replay.md)准备本地模型和原文。公开网页可能变化，只有页面摘要、连续发言、提示、生成词元、读者输入与顺序都匹配时才可复用判断。重建时用新的试验目录，不覆盖已存记录。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.roundtables_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.roundtables_wire --restore
python -B -m scripts.public_eval.roundtables_human
~~~

用各自版本的独立源码树和当前评测脚本重放。1.87 复验其第一档，1.78 和 1.88 要求每一项相同，1.89 评测全部选择和消融。1.90 验证去留、提醒、费用和控制例与选定设置吻合。计时账本在交付版记录一次。日常复算不使用 `--measure`、`--capture` 或 `--write`。

~~~sh
.venv/bin/python -B -m scripts.public_eval.roundtables_service --controls
for dir in v156 v178 v187 v188 v189 v190
do
  PYTHONPATH="$TREES/$dir/src" .venv/bin/python -B -m scripts.public_eval.roundtables_service
done
.venv/bin/python -B -m scripts.public_eval.roundtables_report
~~~

## 审核顺序和成本

1. 首答用两种本机模型各一次。若要在本机复刻原始生成，使用[研究登记时的版本](https://github.com/ceres0/MeetingAgent/commit/8ff1c14ad4183cf7486bd247a5f7b5010da00766)和冻结的页面缓存、文本、模型与词元表。运行 `roundtables_wire --generate small` 和 `--generate large`，逐批检验缓存输入摘要。交付版可能已切换默认值，生成阶段应使用登记版。每次重建用独立工作目录。
2. `roundtables_aliases --display`、`roundtables_reconstruction --display` 产生的两份表都含真实资料。先完成隐去引用的重建并封存，再独立阅读混排主表、封存判断。禁止看到系统动作后改判或只重读失败例。
3. `roundtables_wire --reader "$READER_ASSETS"` 和 `roundtables_checks --reader "$READER_ASSETS"` 分别生成两种次序、代号旋转的独立复读。共享的只是固定提示前缀，提交给模型的内容与主表判读相互隔离。短输入模型使用 `roundtables_checks --encoder`。报告中区分这种额外研究成本与应用中的一次问答。
4. [配对区间](field-validation/roundtables-intervals.md)使用固定种子整组重采样。方案在全部新首答前锁定。与[逐组剔除](field-validation/roundtables-leave-one.json)和[分歧改判](field-validation/roundtables-uncertainty.json)回答不同问题，都不用于挑选模型。配对控制例读取四位记录的第二位，与[第十四批的统计修订](summit-replay.md)保持一致。

## 对照与标签核验

[完整重建](field-validation/roundtables-source-reading.json)与主读只共享材料和同一个开发读者，不能算两张独立票。[交集复算](field-validation/roundtables-reliability.json)对全部主读编号检查一一覆盖。第三方短文本推断缺少足够长度时跳过整条。未把复读或重建结果用作改阈值的反馈。消融的去留和同额分配通过[逐项排序记录](field-validation/roundtables-ordering.json)复算。回放的费用账本还会校验每个开关下的新增调用与提前退出次数。

## 人工复核入口

在[离线判读页](exchange-reader.html)分别打开 `data/local/roundtables-v1/review-one.json` 与 `review-two.json`，每份只交给一位独立读者。用 `python -B -m scripts.public_eval.roundtables_human --ratings first.json second.json` 生成第三人裁决表，有争议时追加 `--adjudication third.json`。两份完整表各 70 项，定向抽查各 67 项。空表和裁决表不自动对外发送，文件中有真实材料。使用 `--audit` 的抽查表集中于分歧和变动，不能估算整批准确率。最终指标仍须同时报告一致性、样本量和争议率。

## 原话查找的补充验证

在已判读的第十六、十七批上，`roundtables_lookup` 将每个位置对应的原引用、最多三条候选段号与先前锁定的最小支持集合比较。合并后覆盖任一完整集合才算找齐。两套顺序都保留。公开记录可复算计数与内容摘要，原文不会进入仓库。

要重新获得提示位置，需安装 Node.js，在隔离的本地副本准备好两批原文和评分表，运行 `python -B -m scripts.public_eval.roundtables_lookup --capture`。程序把文字经本机标准输入交给应用的 JS 查找函数，只取数值结果。首选连续五个字母或数字，跳过纯数字。其次考虑未在原引用出现的不同二字片段，各片段至少有一个汉字。紧接提问的被引发言至少需要两处、同名发言三处、其他五处。选择这些条件之前已经了解两批的失败情况，因此该补充验证不计为盲测，也不覆盖实际使用中的人工确认。
