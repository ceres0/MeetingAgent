# 自动分流的复算与重放

[决策设计](route-design.md) · [预先约定](field-validation/route-plan.md) · [冻结摘要](field-validation/route-freeze.json)

## 没有本机会议和模型时

公开分支提供去掉正文和答案的成对选择表，以及两份已经还原顺序的盲判标签。以下命令可以在没有模型和私有资料时运行。依赖已安装时可为 uv 增加 `--offline`。结果包含两种原有策略、旧分数对照、新默认、新严格、可选本机模型的两次对照。CI 校验了历史实验清单、代码指纹、样本分配、动作、计数、区间和门槛。它无法在缺少原文时验证每次判读的语义是否准确。

```bash
uv sync --frozen --extra codex
uv run --frozen --extra codex python -m scripts.public_eval.route_report
uv run --frozen --extra codex python -m scripts.public_eval.transfer_report
uv run --frozen --extra codex python -m scripts.public_eval.confirm_report
uv run --frozen --extra codex python -m scripts.public_eval.field_scorecard
uv run --frozen --extra codex pytest -q tests/studio/test_route_protocol.py tests/studio/test_evidence_router.py
```

`format` 给出 `table` 的列名。相邻两行对应同一公司，左右顺序不固定。只有 `pass` 算放行。未撤下的警示保留在漏检分子里。`tried` 是按实际顺序执行的附加核对，`eligible` 是为消融分析离线跑完所有核对后得到的可撤下证据类型，不把额外研究工作计作产品成本。`old_local` 与 `new_local` 是单段入口能否展示压缩稿，只在 1.7B 模型行有值。`*_nli` 是实开本机蕴含模型的对照。内部打分、原文、姓名、逐条草稿和推断向量不在公开表中。

## 复现第一轮 1.49 时

使用独立的发布副本，保留各轮快照。旧材料、首答缓存及模型指纹的准备见 [1.47 的重放](enterprise-replay.md)，包括较早的 456 个输入和另外 281 家企业。该过程需要下载公开材料以及可选的本地模型，按各自使用条件准备。仅做聚合复算无需执行。不要在新数据上反复改阈值再报告盲测。

```bash
set -e
py="$PWD/.venv/bin/python"
mkdir -p data/local/route-v1/base
git archive 8e600fc6fa1db3777532ef87299c9c9166faf320 src | tar -x -C data/local/route-v1/base
old="$PWD/data/local/route-v1/base/src"
mkdir -p data/local/route-v1/v149 data/local/route-v1/v150
git archive c524f1e src | tar -x -C data/local/route-v1/v149
git archive 477d90e src | tar -x -C data/local/route-v1/v150
v149="$PWD/data/local/route-v1/v149/src"
v150="$PWD/data/local/route-v1/v150/src"
PYTHONPATH="$old" "$py" -m scripts.public_eval.route_development
PYTHONPATH=src "$py" -m scripts.public_eval.route_experiment --save calibration
PYTHONPATH=src "$py" -m scripts.public_eval.route_history
```

各开发轮的特征代码不同。复算初版、扩大范围和 1.48，依次使用 [4271a5a](https://github.com/ceres0/MeetingAgent/commit/4271a5a)、[7de26b9](https://github.com/ceres0/MeetingAgent/commit/7de26b9) 和 [a7eee8c](https://github.com/ceres0/MeetingAgent/commit/a7eee8c) 的工作副本及对应的 `initial`、`expanded`、`policy`。正式策略使用 [c524f1e](https://github.com/ceres0/MeetingAgent/commit/c524f1e) 的冻结版本。不要用最新特征重写历史。

### 公开材料

[网页文件号](field-validation/route-web.json)只在互动易公开访谈页面中使用，[PDF 链接](field-validation/route-pdf.json)限定 2022–2023 年巨潮公开文件。一次失败保留为损失，不悄悄换候选。公开网页保存的是企业、日期和实际答复的规范化摘要，PDF 保存完整文件摘要。PDF 只能选取两个解析器都在同页找到的连续公司答复。网页按原答复容器复核。公司去重仍有名称变更和集团重叠限制。

```bash
"$py" -m scripts.public_eval.route_web
"$py" -m scripts.public_eval.route_pdf --fetch
uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 python -m scripts.public_eval.route_pdf --reference
"$py" -m scripts.public_eval.route_pdf --check
"$py" -m scripts.public_eval.route_inputs
```

### 本机生成、双盲判与两个版本回放

以下 `modelpy` 指本机安装项目依赖以及 MLX、mlx-lm、tokenizers、ONNX Runtime 的 Python 3.12 解释器。模型目录与 1.47 保持一致，按源码校验，禁用外部模型下载。先检查模型、问题、解码和文件指纹。固定批大小 8，最大输出 190 个 token，温度零。按生成器共享一段不含发言的指令缓存，每份发言使用独立上下文。只在校验用的 `--smoke` 路径读取旧迁移回答。

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large; do
  PYTHONPATH=src "$modelpy" -m scripts.public_eval.route_generate --generate "$size"
done
PYTHONPATH="$old" "$modelpy" -m scripts.public_eval.route_replay --model data/local/inquiry-1227
PYTHONPATH="$v149" "$modelpy" -m scripts.public_eval.route_replay --model data/local/inquiry-1227
PYTHONPATH="$v149" "$py" -m scripts.public_eval.route_report --capture
```

原始实验在生成与计分之间还有一次判读封存。用 `--display p` 和 `--display q` 各给一个隔离读者，第二份与第一份的左右顺序相反。依据[同一判据](field-validation/enterprise-reading-guide.md)，两人各自写入本机目录下的 `test-p-labels.json`、`test-q-labels.json`，字段为 `labels` 和 `basis_only`。通过 `--lock` 验证同文同标和有效回答后保存指纹，之后才跑上述两个版本。已有公开标签时按原标签复算。若机器或浮点数值差异导致首答变化，不应继续套用旧判读。

批量耗时和本机额外核验的时延受硬件负载影响，核验优先看同一输出内容下的选择、模型调用数和处理 token 数。脚本会阻止用重新生成的耗时覆盖旧实验记录。复算本机计时请在独立副本保留各自报告。

## 后续两轮

按顺序重建，两个批次都需要之前的原话、主体和原始输出用于隔离。第二轮的 `transfer` 与追加复验的 `confirm` 各有清单、双判摘要和选择表。四个版本使用 1.47、1.49、1.50 的源码快照与 1.51 发布副本。每次只运行本批实际比较的版本。为保证首答不可替换，模型输出与已存判读所绑定的摘要不同时应停止。每个 cohort 的位置都从 1 开始，两列按相反次序递交，只在复算时对齐。

```bash
"$py" -m scripts.public_eval.transfer_inputs --web fetch
for batch in transfer confirm; do
  "$py" -m scripts.public_eval.${batch}_pdf --fetch
  uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 python -m scripts.public_eval.${batch}_pdf --reference
  "$py" -m scripts.public_eval.${batch}_pdf --check
  "$py" -m scripts.public_eval.${batch}_inputs
  for size in small large; do
    PYTHONPATH=src "$modelpy" -m scripts.public_eval.${batch}_runner --generate "$size"
  done
  for path in "$old" "$v149" "$v150"; do
    PYTHONPATH="$path" "$modelpy" -m scripts.public_eval.${batch}_runner --replay data/local/inquiry-1227
  done
  if [ "$batch" = confirm ]; then
    PYTHONPATH=src "$modelpy" -m scripts.public_eval.confirm_runner --replay data/local/inquiry-1227
    PYTHONPATH=src "$py" -m scripts.public_eval.confirm_report --capture
  else
    PYTHONPATH="$v150" "$py" -m scripts.public_eval.transfer_report --capture
  fi
done
```

在独立的标注副本中用 `--display p`、`--display q` 与 `--lock` 按原方法判读。复算公开结果时无需重标。1.50 的估计和确认代码见 [transfer_fit.py](../../scripts/public_eval/transfer_fit.py)，1.51 见 [confirm_fit.py](../../scripts/public_eval/confirm_fit.py)。估计与线上选择都使用原发言分组，真实部署选择另从 API 验证，未用模型打分取代主读。关于中文推断模型的[附加研究](../../scripts/public_eval/transfer_probe.py)需要沿用此前的 [OCNLI 实验环境](enterprise-replay.md)，不参与默认策略，也不是复算前置条件。
