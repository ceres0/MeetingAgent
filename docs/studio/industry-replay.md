# 第十五批复算 · 先做证据定位，再比较去留

[结论](industry-study.md) · [入组](field-validation/industry-source-qa.md) · [选择约定](field-validation/industry-candidate.md) · [计时方法](field-validation/industry-cost.md)

## 只用公开文件

在当前发布分支执行，安装依赖后可以断网。数字记录能复算去留和准入结论，具体语义仍要看原话才能复核。

~~~sh
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for task in panels boundaries pilot regression report checks reconstruction slices cost intervals
do
  .venv/bin/python -B -m "scripts.public_eval.industry_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

1. [研究版文件与判定规则](https://github.com/ceres0/MeetingAgent/commit/74e1cbdf29c89d5c736b74b09d27f16a881d9667)锁定首答、候选开关和计数方法。前十四批用作开发材料，[读者校验](field-validation/industry-reader-pilot.json)属于旧数据分析，不参与新组准入。旧动作从前次记录和变动位置还原，校验整套序列，不以变化清单的长度代替总请求数。
2. [隐藏引用表](https://github.com/ceres0/MeetingAgent/commit/59d9b4e844efa5df8088e84395eb6f4226ed9ecc)只含发言编号和判断。先不看模型引用，从每场抽一项判能否找到足够证据。随后对[混排主表](https://github.com/ceres0/MeetingAgent/commit/ec4c30726520cae7632894f390d4089fd34de026)单独给出判断。两次均由同一开发者 AI 执行。匿名首读保存后再复读与回放。
3. `report` 复算两套参照、控制例、重读、整答结果、费用和交付版。三档依序选用，对任一参照超限就不能切换。`checks` 复算选项换序、代号变化、短输入的中文推断、意见分歧、逐企业剔除和同额撤下排序。`reconstruction` 仅核对隐藏引用任务，不改判。`cost` 从原计时表还原轮换次序。

## 持有原始缓存和模型时

依照[环境](turns-replay.md)准备本地模型和原文。公开网页可能变化，只有页面摘要、连续发言、提示、生成词元、读者输入与顺序都匹配时才可复用判断。重建时用新的试验目录，不覆盖已存记录。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.industry_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.industry_wire --restore
python -B -m scripts.public_eval.industry_human
~~~

用各自版本的独立源码树和当前评测脚本重放。1.83 复验其第一档，1.78 和 1.84 要求每一项相同，1.85 评测全部选择和消融。1.86 验证去留、提醒、费用和控制例与选定设置吻合。计时账本在交付版记录一次。日常复算不使用 `--measure`、`--capture` 或 `--write`。

~~~sh
.venv/bin/python -B -m scripts.public_eval.industry_service --controls
for dir in v156 v178 v183 v184 v185 v186
do
  PYTHONPATH="$TREES/$dir/src" .venv/bin/python -B -m scripts.public_eval.industry_service
done
.venv/bin/python -B -m scripts.public_eval.industry_report
~~~

## 审核顺序和成本

1. 首答用两种本机模型各一次。若要在本机复刻原始生成，使用[研究登记时的版本](https://github.com/ceres0/MeetingAgent/commit/74e1cbdf29c89d5c736b74b09d27f16a881d9667)和冻结的页面缓存、文本、模型与词元表。运行 `industry_wire --generate small` 和 `--generate large`，逐批检验缓存输入摘要。交付版可能已切换默认值，生成阶段应使用登记版。每次重建用独立工作目录。
2. `industry_wire --display`、`industry_reconstruction --display` 产生的两份表都含真实资料。先完成隐去引用的重建并封存，再独立阅读混排主表、封存判断。禁止看到系统动作后改判或只重读失败例。
3. `industry_wire --reader "$READER_ASSETS"` 和 `industry_checks --reader "$READER_ASSETS"` 分别生成两种次序、代号旋转的独立复读。共享的只是固定提示前缀，提交给模型的内容与主表判读相互隔离。短输入模型使用 `industry_checks --encoder`。报告中区分这种额外研究成本与应用中的一次问答。
4. [配对区间](field-validation/industry-intervals.md)使用固定种子整组重采样。该项在首答生成时、首次判读前另行登记。与[逐组剔除](field-validation/industry-leave-one.json)和[分歧改判](field-validation/industry-uncertainty.json)回答不同问题，都不用于挑选模型。配对控制例读取四位记录的第二位，防止重现[上批的统计下标错误](summit-replay.md)。

## 长度诊断补记

第九个请求的合法 JSON 含四项，第一项独自带了六个引用。原 `round_formats.navigation` 把通过 JSON 读取但结构无效的长引文都视为可导航的单项拒答，遇到该多项输出停止。按[补充入口](../../scripts/public_eval/industry_streams.py)运行 `industry_streams` 生成长度记录，继续用原来的 `industry_checks` 验证。该错误仍归为 invalid，两个长度都记为格式失败，既不暴露 ID，也不截短、拆分或重发。已单独覆盖单项、前后两种顺序的多项和意外异常。研究分支的原校验、生成物、读者标签和服务动作不变。

## 人工复核入口

在[离线判读页](exchange-reader.html)分别打开 `data/local/industry-v1/review-one.json` 与 `review-two.json`，每份只交给一位独立读者。用 `python -B -m scripts.public_eval.industry_human --ratings first.json second.json` 生成第三人裁决表，有争议时追加 `--adjudication third.json`。空表和裁决表不自动对外发送，文件中有真实材料。使用 `--audit` 的抽查表集中于分歧和变动，不能估算整批准确率。最终指标仍须同时报告一致性、样本量和争议率。
