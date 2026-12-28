# 关系核验的复算与重放

[首轮](semantic-study.md) · [独立复验](selective-study.md) · [旧版环境和本机模型](route-replay.md)

## 只验证公开数字

本地先安装项目锁定的依赖。没有模型、会议文件和网络也可以完成下列复算。

```bash
uv sync --frozen --extra codex
for task in semantic_report semantic_shipping selective_report field_scorecard
do
  .venv/bin/python -m scripts.public_eval."$task"
done
.venv/bin/python -m pytest -q tests/studio/test_semantic_relations.py tests/studio/test_selective_review.py
```

公开表的 `order` 为列名。各策略动作 0 代表显示，1 代表撤下或未得到有效答复，2 代表带提醒显示。表内相邻两行为同一份输入，顺序由输入编号的散列决定。首轮每家企业一份发言，复验按 [clusters](field-validation/selective-sample.json) 将同企业的 1 至 3 份发言合成一个重采样单位。标签依托匿名顺序，主次读者都已还原到同一列序。核验脚本检查试验代码摘要、配对、路由计数、标签完整性、各类指标、预算门槛和 4,000 次配对区间。不会验证外部网页现在是否还能访问，无法只凭数字判断每个语义标签是否正确。

## 有原始资料和模型时

使用独立的发布分支副本。清单中的活动资料只以官方链接和摘要发布，下载须遵循来源条款。先准备[旧答复和原有模型](route-replay.md)及完整旧材料目录。不同硬件、依赖、网页修订和生成差异都可能导致指纹变化。遇到这种情况，应另开实验并独立判读。原始评测耗时只是当时的测量。

```bash
set -e
mkdir -p data/local/replay
for commit in 8e600fc a4e0c4f 59869cb c65bf48 98434b8
do
  mkdir -p data/local/replay/"$commit"
  git archive "$commit" src | tar -x -C data/local/replay/"$commit"
done
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
PYTHONPATH=data/local/replay/a4e0c4f/src .venv/bin/python -m scripts.public_eval.semantic_dev
for pool in semantic_pdf semantic_early selective_pdf
do
  .venv/bin/python -m scripts.public_eval."$pool" --fetch
  uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 python -m scripts.public_eval."$pool" --reference
  .venv/bin/python -m scripts.public_eval."$pool" --check
done
.venv/bin/python -m scripts.public_eval.semantic_web
.venv/bin/python -m scripts.public_eval.semantic_inputs
.venv/bin/python -m scripts.public_eval.semantic_temporal
.venv/bin/python -m scripts.public_eval.semantic_runner --combine
.venv/bin/python -m scripts.public_eval.selective_inputs
```

生成使用装有 MLX、模型依赖和项目依赖的本机解释器 `$localpy`。首轮用 [59869cb](https://github.com/ceres0/MeetingAgent/commit/59869cb) 的工作树执行 `semantic_runner` 生成，第二轮用 [98434b8](https://github.com/ceres0/MeetingAgent/commit/98434b8) 的工作树执行 `selective_runner` 生成，确保文件指纹与当轮清单一致。仅还原 Python 导入路径不足以通过生成前检查。两次使用各自的输入与输出目录。取消后可从下一批续跑，脚本禁止覆盖完整首答。生成后用现行分支中对应脚本复核。以下以第二轮为例。

```bash
export PYTHONPATH=src
for size in small large
do
  "$localpy" -m scripts.public_eval.selective_runner --generate "$size"
done
"$localpy" -m scripts.public_eval.selective_runner --display p
"$localpy" -m scripts.public_eval.selective_runner --second
```

两轮均只向判读者展示匿名原话和两份回答。原文、生成、短理由和读者工作稿保留本机。主读者按[判读指南](field-validation/enterprise-reading-guide.md)生成 `test-p-labels.json`。每行用一对 A/R/U/X 编码，`kinds` 记录所有 R 的 T/S/C/O 主因，键为从 1 起算的回答序号，`basis_only` 标注只改了报表归属的序号。第二轮再加 `precision_only`。反序脚本生成 `test-q-labels.json`。第一轮的反序脚本另调用 `python -m scripts.public_eval.semantic_second`。两轮分别调用对应 runner 的 `--lock` 检查空答、重复答案、顺序和类型。原样复算时不需要重新阅读。运行 `python -m scripts.public_eval.semantic_restore semantic` 和 `python -m scripts.public_eval.semantic_restore selective`，仅在输入和两份首答的摘要均完全相符时，脚本才会从公开记录还原对应标记，不含读者自由文本。不能将新读者重新判定的结果覆盖历史标签。

```bash
for base in 8e600fc a4e0c4f 59869cb c65bf48
do
  PYTHONPATH=data/local/replay/"$base"/src "$localpy" -m scripts.public_eval.semantic_runner --replay data/local/inquiry-1227
done
.venv/bin/python -m scripts.public_eval.semantic_report --capture
.venv/bin/python -m scripts.public_eval.semantic_shipping --capture
for base in 8e600fc a4e0c4f 98434b8
do
  PYTHONPATH=data/local/replay/"$base"/src "$localpy" -m scripts.public_eval.selective_runner --replay data/local/inquiry-1227
done
.venv/bin/python -m scripts.public_eval.selective_report --capture
```

可选的开发实验使用独立的 NumPy 和 scikit-learn 1.8.0 环境。先用模型环境跑 `semantic_embedding extract`、`semantic_judge`、`semantic_contrast`，再用统计环境跑 `semantic_embedding evaluate`、`semantic_estimators`、`semantic_contrast_report` 与 `semantic_train`。以模块形式执行，导入路径包含项目的 `src`。另以包含 NumPy 和项目依赖的解释器运行 `semantic_calibration`。已有第一轮本地回放时可运行 `selective_fit` 重拟合，`both-0.15.json` 是第二轮导入的六位小数权重。开发实验耗时、激活值和模型文件可能随机器变化，原报告和签名应留存，重测用新的工作副本。
