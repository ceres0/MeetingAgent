# 第十二批复算 · 同场判读与决策

[结论](trio-study.md) · [准入约定](field-validation/trio-candidate.md) · [来源](field-validation/trio-source-qa.md) · [研究登记](field-validation/trio-freeze.json)

## 在交付版上复核公开记录

以下命令在项目根目录运行。安装依赖之后可以断网，不下载发言内容或模型。公开记录能核对选择和变化，不能独立验证每条语义判断。

~~~sh
set -eu
uv sync --frozen --extra codex
for task in panels boundaries regression report checks voice slices cost
do
  .venv/bin/python -B -m "scripts.public_eval.trio_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

`report` 从原始标签和动作重新计算主读、同判、原三档复验、两种基准和交付一致性。`checks` 核对前缀、代号变化、编码器覆盖、分歧范围、剔除单组和同配额选择。`voice` 重新计算署名提示对读法的影响。试验主读在没有产品结果或其他票时完成。额外诊断永不回写原票。

## 修订记录

- 正式冻结前，在上一批演练时发现计数会遮蔽关闭复查的设置。修正后重跑，关掉时确实触发零次，启用的第一档在上一批恢复六条。预登记额外核对强制计算次数和逐项结果。
- 冻结后，首次运行服务脚本发现 `patch.multiple` 的第一个参数与结果文件的 `target` 同名，Python 在实际比较前直接拒绝调用。将文件绑定独立为 `patch.object`，其余参数、版本、评分函数、反事实和投票不变。第一次临时独立包装在 1.56 提前导入了当时不存在的模块，改回原来的延迟导入。用最小修复运行全部六棵源码树，再用格式化后的正式入口逐版复算。[核验器](../../scripts/public_eval/trio_ledger.py)同时核对修正后摘要及还原的原始文件字节。最初清单、首读、原文位置和结果未重写。
- 候选开启时不能核对交付声明。切到 1.80 实际配置后才能通过。历史重放 3,078 次，交付对照 80 次，检查真实安装的逻辑模块和选择开关。

## 有历史数据、模型与本地材料时

依照[上批环境](turns-replay.md)准备离线生成器和原始缓存。登记时的[代码版本](https://github.com/ceres0/MeetingAgent/commit/4da018837be2a2df7e7f146527160bdd3d1cefb6)用于采集和重建输入。站点内容会变化，同一地址不能保证相同输入。只有原文摘要、分组、发言位置、生成词元和顺序都相符时才能复用原票。请勿把资料或表格提交给代码仓库。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.trio_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.trio_boundaries --capture
python -B -m scripts.public_eval.trio_wire --restore
python -B -m scripts.public_eval.trio_human
~~~

在交付仓库中用独立的历史源码树回放。各版本与引文相同，当前目录提供修正后的评测入口。候选的 1.79 提交和 1.80 交付都需要独立的源码树。目录名以下仅为示意。计时账本只采一次，普通复算无需再次执行 `--measure`。

~~~sh
.venv/bin/python -B -m scripts.public_eval.trio_service --controls
for dir in v156 v176 v177 v178 v179 v180
do
  PYTHONPATH="$TREES/$dir/src" .venv/bin/python -B -m scripts.public_eval.trio_service
done
.venv/bin/python -B -m scripts.public_eval.trio_report
~~~

用[本机判读页](exchange-reader.html)分开打开 `data/local/trio-v1` 下的 `review-one.json` 和 `review-two.json`。每份由不同读者单独判读，可传入 `trio_human --ratings first.json second.json` 生成争议包，再加 `--adjudication third.json` 复核。原始两表不含答案建议，尚未进行人工验收。
