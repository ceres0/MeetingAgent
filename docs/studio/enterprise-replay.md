# 企业改述核验如何复查

## 先复算公开结果

在 1.47 发布分支执行。项目依赖就绪后不需要下载会议、训练模型或 API 密钥。前三条会对照冻结文件、成对结果表和判读记录，并重新计算区间、消融和敏感性分析。CI 可以复算计数，不能证明每条判读正确或验证发布者本机保留的原文。

```bash
uv sync --frozen --extra codex
uv run --frozen --extra codex python -m scripts.public_eval.enterprise_verify
uv run --frozen --extra codex python -m scripts.public_eval.enterprise_effects
uv run --frozen --extra codex python -m scripts.public_eval.enterprise_modes
uv run --frozen --extra codex python -m scripts.public_eval.field_scorecard
uv run --frozen --extra codex pytest -q tests/studio/test_qualifiers.py tests/studio/test_measure_links.py tests/studio/test_enterprise_verify.py tests/studio/test_enterprise_effects.py
```

读取表格时每两行是一家公司。列依次是来源、抽样线索、生成器、判读、照录、缩短一成、1.43 选择、新版选择、旧版可见提醒、新版可见提醒。只有 `pass` 算展示。失败原因可能是解析失败、硬检查、已有的语义检查或新增核验。未产生有效回答单列为 X。敏感性表中的 `basis_only` 使用从 1 开始的回答行号，决策串中 1 表示放行。聚合脚本不展示原文。1.47 的 default、default_notice、notified 依次表示可见、附有提醒、命中新信号。1.44、1.45 的结果用于保留历史，当前实现不能伪装成当时的版本。

## 从公开来源重建

仅在有权处理这些公开材料的情况下执行。网页或文件可能变更，已有摘要不一致则停止，不静默换取相似材料。项目不再分发原文。需要先按[早期实验说明](blind-replay.md)恢复早期语料、PDF 辅助解析、模型资产和对应的首次输出。早期资料用于去重和复现基线。每次复现都应从独立的干净副本开始。原始材料只写入被忽略的本机实验目录。

下例在完整发布分支执行。以确定的 1.43 源码通过同一 Python 环境回放。建议先检查 `import meeting_agent` 的实际文件路径和版本。首批 168 家和另一批 113 家分别冻结，第二批还依赖第一批的公司范围和正文近重复排除清单。

```bash
set -e
mkdir -p data/local/enterprise-v1/base data/local/enterprise-v1/strict
git archive 79791feb45ade3eea11186e08479b237d6a2f6c0 src | tar -x -C data/local/enterprise-v1/strict
candidate="$PWD/data/local/enterprise-v1/strict/src"
git archive c5a4f2fde1b3ee71c3e0809cb15df5d4b8c46dfc src | tar -x -C data/local/enterprise-v1/base
old="$PWD/data/local/enterprise-v1/base/src"
py="$PWD/.venv/bin/python"
PYTHONPATH="$old" "$py" -m scripts.public_eval.enterprise_history
for flags in "" "--long"; do
  "$py" -m scripts.public_eval.enterprise_archive $flags --fetch web
  "$py" -m scripts.public_eval.enterprise_archive $flags --fetch pdf
  "$py" -m scripts.public_eval.enterprise_archive $flags
  uv run --no-project --python 3.13 --with pypdfium2==5.15.2 --with httpx python -m scripts.public_eval.enterprise_pages $flags
  "$py" -m scripts.public_eval.enterprise_inputs $flags
done
```

## 本机模型与服务回放

在前述模型目录准备好相应指纹的本机权重。生成实验使用 Apple 芯片、Python 3.12、MLX 0.33.0 和 mlx-lm 0.32.2。小模型与工作台共用模型校验，大模型在 [blind_model.py](../../scripts/public_eval/blind_model.py) 内校验。单段、固定问题、贪心解码、最多 190 个输出 token，不重试。额外的可选本机蕴含模型需按[本机模型配置](local-rewrite.md)准备。模型版本、硬件和浮点计算会影响输出，摘要变化时不可沿用旧标签或覆盖公开结果。检查耗时只作参考。

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
# modelpy 是单独安装上述可选依赖及项目依赖的 Python 3.12 解释器
for stage in bridge sealed long; do
  for size in small large; do
    PYTHONPATH=src "$modelpy" -m scripts.public_eval.enterprise_generate "$stage" --model "$size"
  done
  "$py" -m scripts.public_eval.enterprise_generate "$stage" --show 1 4
  PYTHONPATH="$old" "$py" -m scripts.public_eval.enterprise_generate "$stage" --baseline
  PYTHONPATH="$candidate" "$py" -m scripts.public_eval.enterprise_replay "$stage"
  for path in "$old" "$candidate" src; do
    PYTHONPATH="$path" "$modelpy" -m scripts.public_eval.enterprise_drafts "$stage" --model data/local/inquiry-1227
  done
  PYTHONPATH=src "$py" -m scripts.public_eval.enterprise_modes --capture "$stage"
done
PYTHONPATH="$candidate" "$py" -m scripts.public_eval.enterprise_replay archive
PYTHONPATH=src "$py" -m scripts.public_eval.enterprise_modes --capture archive
```

原始留出实验先使用 `--show` 隐藏身份，再通过 `--labels` 锁定左、右两项判读。上面重放只读取预先发布的判读，不会重新判读。若要验证消融，可将两份报告中的标签与归属争议行号写入本机实验目录的 `{stage}-audit.json`，键为 `primary`、`second`、`basis_only`，分别对应主判读的 `labels` 和附表的两个同名字段。使用 `PYTHONPATH="$candidate" "$py" -m scripts.public_eval.enterprise_effects --capture sealed` 和 `--capture long` 重新走服务接口，脚本会拒绝覆盖不一致的结果。

## 重做训练与失败路线

只在独立实验环境安装训练依赖。实验使用 Python 3.11、NumPy 2.4.4、SciPy 1.17.1、scikit-learn 1.8.0，限制数学库为单线程。运行 `PYTHONPATH=src VECLIB_MAXIMUM_THREADS=1 python -m scripts.public_eval.enterprise_fit` 重新拟合 1.44 的权重，比较文件摘要和各操作点，线上无需这些依赖。局部分类尝试见 [enterprise_compare.py](../../scripts/public_eval/enterprise_compare.py)。1.46 对作用范围做附加判断，训练仍使用原始特征入口。

[中文编码器](https://huggingface.co/WangA/bert-base-finetuned-ocnli-chinese/tree/d9ec223de448f5570bbb9d9a6378fe4854d0f803)只用于本机研究。三个文件放在 `data/local/enterprise-v1/ocnli`，脚本逐一校验内容。实验环境另有 torch 2.12.1、transformers 4.57.6、tokenizers 0.22.2、safetensors 0.8.0、opencc-python-reimplemented 0.1.7。请先设置上面的离线变量。仅复核已存结果无需执行下列训练。

```bash
export PYTHONPATH=src VECLIB_MAXIMUM_THREADS=1
python -m scripts.public_eval.enterprise_nli archive raw --device mps
python -m scripts.public_eval.enterprise_nli archive fold --device mps
python -m scripts.public_eval.enterprise_nli bridge fold --device mps
python -m scripts.public_eval.enterprise_adapt
python -m scripts.public_eval.enterprise_adapt --augment
python -m scripts.public_eval.enterprise_adapt --stage bridge --epoch 2
python -m scripts.public_eval.enterprise_adapt --stage bridge --augment --epoch 2
for flags in "" "--focus"; do
  for subset in issuer rest; do
    "$modelpy" -m scripts.public_eval.enterprise_judge archive large $flags --subset "$subset"
  done
  "$modelpy" -m scripts.public_eval.enterprise_judge archive small $flags
  "$modelpy" -m scripts.public_eval.enterprise_judge bridge large $flags
  "$modelpy" -m scripts.public_eval.enterprise_judge bridge small $flags
done
python -m scripts.public_eval.enterprise_neural
python -m scripts.public_eval.enterprise_costs
```

上面最后两个汇总包含本机耗时。它们会保护已有结果，重新生成请在独立实验副本保管新旧汇总，比较标签、计数和运行条件。禁止把合成训练样本、按文档分折的旧答案或重复回放算成新的企业会议。
