# 三轮多轮核验的复算和重放

[第一轮](exchange-study.md) · [第二轮](cross-study.md) · [第三轮](owner-study.md) · [判读页](exchange-reader.html)

## 只核对公开结果

在发布分支运行下列命令。首次安装需要联网。完成后，计数、聚类区间、读者分歧、固定策略和受控干预都可离线复核，无需会议文本、生成模型或 API 密钥。

```bash
uv sync --frozen
for study in exchange_report cross_report cross_controls cross_subtypes cross_capacity cross_confidence cross_recovery owner_report owner_controls owner_stress owner_retention
do
  .venv/bin/python -m scripts.public_eval."$study"
done
.venv/bin/python -m scripts.public_eval.field_scorecard
.venv/bin/python -I -B scripts/public_eval/check_launch_modes.py
```

另可在含 NumPy 的环境里直接重训线性评分。只有分组摘要、离散判读类别、旧动作和数字特征。常量顺序、折号和选参目标固定，验证 27 个设置的折外计数、重新拟合及逐个系数。本机服务推断使用 Python 标准库。不同 BLAS 的末位舍入可有差异，动作计数必须相同。

```bash
uv run --frozen --extra speech --group speech-eval python -m scripts.public_eval.cross_refit
```

`cross_refit` 仅读取[历史结构观测](field-validation/cross-features.json)。重新提取这些观测还需要最初开发组和首轮的本地首答、判读及服务重放。匿名数据能核实统计过程，无法单凭它确定每一条 AI 标签的语义正确性。

## 查看来源

- [开放逐字稿](https://github.com/audreyt/transcript/tree/1811451dd372195908cb6adfcd149307f58c4010)使用 CC0 仓库的固定 Git 对象。公开记录只有会议指纹、日期及数量。[首轮清单](field-validation/exchange-visits.json)、[次轮清单](field-validation/cross-visits.json)和[角色题清单](field-validation/owner-visits.json)中的对象可以在本机通过 `git ls-tree -r` 反查。排除了早期标题池，仍无法排除跨组织人员、关联方和模型预训练重合。
- [公开披露目录](https://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/search)具有时效性。直接复现时使用[首轮 224 份](field-validation/exchange-pdf.json)、[次轮 300 份](field-validation/cross-pdf.json)和[第三轮 119 份](field-validation/owner-pdf.json)已登记的地址和文件摘要，遵守来源条款。次轮[首次记录](field-validation/cross-pdf-archive.json)中 3 个连接未建立，只有这三份进行了[同址重试](field-validation/cross-recovered.json)。`--fetch` 校验最终摘要，不会重做首次采集。重跑原始目录排序则还需要当时的目录快照。
- `data/local` 内原稿、页面缓存、模型、复核笔记和原始回复均不随代码发布。请在独立工作树内操作，不要把私人会议拷入评测路径。准备[历史排重所用公开材料](semantic-replay.md)是从头检查划分的前提。原站重排、修订、产品环境或实现不同，可能使指纹不能复现。不得覆盖冻结清单或移用旧标签。

```bash
set -eu
git clone --no-checkout https://github.com/audreyt/transcript.git data/local/studio-next-20261226/open-transcripts
for pool in exchange_pdf cross_pdf owner_pdf
do
  .venv/bin/python -m scripts.public_eval."$pool" --fetch
  uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 python -m scripts.public_eval."$pool" --reference
  .venv/bin/python -m scripts.public_eval."$pool" --check
done
.venv/bin/python -m scripts.public_eval.exchange_inputs
.venv/bin/python -m scripts.public_eval.cross_inputs
.venv/bin/python -m scripts.public_eval.owner_inputs
```

三次采样均依赖已还原的早期记录，部署产品不依赖这些材料。第二组会对 `exchange-v1/dev.json`、`test.json` 及更早的企业回答做排重。第三组还会排除第二组来源和重合正文。

## 复现真实生成

生成机使用 Apple Silicon，Python 3.12.13、MLX 0.33.0、mlx-lm 0.32.2、tokenizers 0.23.3、Transformers 5.27.1、ONNX Runtime 1.32.0。下文的 `modelpy` 指向装有本项目和这些依赖的单独解释器。按[生成模型清单](blind-replay.md)准备 Qwen3 1.7B 与 Qwen3 4B Instruct 2507 四位权重。前者放在 `data/local/studio-real-20261226/models/qwen`，后者放在 `data/local/untouched-zh-v1/q4`。本机 NLI 使用[同版量化模型](route-replay.md)，目录为 `data/local/inquiry-1227`。

首轮在 [0a0b52d](https://github.com/ceres0/MeetingAgent/commit/0a0b52da975a1c7f26856de2e2c90b8f87ea315b) 的**独立工作树**生成，次轮在 [8411d6e](https://github.com/ceres0/MeetingAgent/commit/8411d6e492d2d0839440f7501a267d827460e4cb) 的独立工作树生成。冻结脚本按实际文件逐个校验，更改 Python 导入路径不能替代对应工作树。把上一步复现的输入和同版资产放在各自工作树相同的相对位置。生成只访问本地权重，每条首答最多输出 210 个词元，贪心解码、每批 8 段。请分别在对应工作树运行两组循环。

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
  PYTHONPATH=src "$modelpy" -m scripts.public_eval.exchange_wire test --generate "$size"
done

for size in small large
do
  PYTHONPATH=src "$modelpy" -m scripts.public_eval.cross_wire --generate "$size"
done
```

将复现的分批文件与完整合并文件放回当前发布版本对应的 `data/local/exchange-v1` 和 `data/local/cross-v1`。仅当顺序、引用、输出和计量完全相同，才可恢复已封存的服务输入。新机器的运行耗时不覆盖历史记录。若实际输出变化，应换新数据集编号、重新判读，不能对比沿用旧标签的数字。

```bash
.venv/bin/python -m scripts.public_eval.restore_exchanges exchange
.venv/bin/python -m scripts.public_eval.restore_exchanges cross
```

## 分版本重放

以下命令从发布分支的本地 Git 历史导出最小代码，不切换正在使用的工作树。本节仅复现前两轮。请在 [4c15bf7](https://github.com/ceres0/MeetingAgent/commit/4c15bf7e1aa801b95e0977bd3e8f1c1d71d04042) 的完整工作树操作，带上上一步复原的两组输入。后续版本的核验文件指纹和服务版本已改变，不能直接代替 1.60.0。只使用已经重建的首答和本地推理资产。只对符合单条目标的首答重放，X 计入生成成本。第一次重放会产生各版本时间记录。重跑校验状态、使用的引文和请求计数，不要求机器耗时相同。

```bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for v in 74f2b9b 0a0b52d f94ce8a 8411d6e
do
  mkdir -p data/local/replay/"$v"
  git archive "$v" src | tar -x -C data/local/replay/"$v"
done
for v in 74f2b9b 0a0b52d f94ce8a
do
  PYTHONPATH="data/local/replay/$v/src" "$modelpy" -m scripts.public_eval.exchange_service test --nli data/local/inquiry-1227
done
PYTHONPATH=data/local/replay/0a0b52d/src .venv/bin/python -m scripts.public_eval.exchange_report --capture
.venv/bin/python -m scripts.public_eval.exchange_report --release
.venv/bin/python -m scripts.public_eval.cross_controls --build
for src in data/local/replay/74f2b9b/src data/local/replay/f94ce8a/src data/local/replay/8411d6e/src src
do
  PYTHONPATH="$src" "$modelpy" -m scripts.public_eval.cross_service --nli data/local/inquiry-1227
  PYTHONPATH="$src" .venv/bin/python -m scripts.public_eval.cross_controls --score
done
.venv/bin/python -m scripts.public_eval.cross_report --capture
.venv/bin/python -m scripts.public_eval.cross_report --release
.venv/bin/python -m scripts.public_eval.cross_controls --report
.venv/bin/python -m scripts.public_eval.cross_recovery --capture
```

第一轮 1.57 的服务回放有不同生成提示，是固定同一份已生成首答的反事实比较。脚本强制记录并核对实际提示、发送内容和请求次数。两种提示的端到端比较另有独立分母。第二轮都使用旧提示。可选 NLI 结果与默认结果独立。

## 第三轮的角色题

先在 [ecdbbf0](https://github.com/ceres0/MeetingAgent/commit/ecdbbf0973a9076e1064ce4819496ff3a04a6433) 的完整工作树生成第三轮题目和只引用复读。按上文准备本机模型、前两轮抽样及本轮的 `owner.json`。批次文件也使用 `cross-*` 前缀，保存在独立的 `data/local/owner-v1` 目录，不要和上一组混用。

```bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
  PYTHONPATH=src "$modelpy" -m scripts.public_eval.owner_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -m scripts.public_eval.owner_wire --reader "$reader_dir"
```

复读模型只对引文作判断，交换选项顺序。新机器复跑不应覆盖已封存的时长和投票。将 `owner-v1` 中的生成文件、分批文件和原始 `owner.json` 放回发布工作树同名目录。须先完成前两轮 `restore_exchanges`。回到 1.62 工作树，基于下面四个版本运行同答重放。三次历史回放只使用前两轮已封存的纪要。旧版与候选的历史计数必须匹配研发时的记录，交付版的历史动作另作核对。

```bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
.venv/bin/python -m scripts.public_eval.owner_wire --restore
.venv/bin/python -m scripts.public_eval.owner_controls --build
for v in 74f2b9b 4c15bf7 ecdbbf0
do
  mkdir -p "data/local/replay/$v"
  git archive "$v" src | tar -x -C "data/local/replay/$v"
done
for src in data/local/replay/74f2b9b/src data/local/replay/4c15bf7/src data/local/replay/ecdbbf0/src src
do
  PYTHONPATH="$src" "$modelpy" -m scripts.public_eval.owner_service --nli data/local/inquiry-1227
  PYTHONPATH="$src" .venv/bin/python -m scripts.public_eval.owner_controls --score
done
for src in data/local/replay/4c15bf7/src data/local/replay/ecdbbf0/src src
do
  PYTHONPATH="$src" .venv/bin/python -m scripts.public_eval.owner_history
done
.venv/bin/python -m scripts.public_eval.owner_history --report
.venv/bin/python -m scripts.public_eval.owner_history --shipping
.venv/bin/python -m scripts.public_eval.owner_report --capture
.venv/bin/python -m scripts.public_eval.owner_report --release
.venv/bin/python -m scripts.public_eval.owner_controls --report
.venv/bin/python -m scripts.public_eval.owner_retention --capture
```

历史复现使用现有匿名判读。新的人工判读请使用下节独立流程，第三轮用 `--owner`。真实材料或生成输出不同的样本需要另建研究，不能强行接到旧的服务请求、复读结果或主读上。

## 可选复读与人工裁决

本地复读模型目录按[权重清单](field-validation/exchange-readers.json)创建，以 `reader_dir` 指向这些模型目录的父目录。离线运行 `"$modelpy" -m scripts.public_eval.exchange_second "$reader_dir" test` 可检查背景可见的读者。运行 `"$modelpy" -m scripts.public_eval.cross_reader "$reader_dir" controls dev test cross` 检查只有选中引用的第二种读法。开发组需要额外的本地生成记录。复读按候选和引文去重并对换 A/B 选项次序。运行时间和不同设备的数值误差都不应改写已公布的投票。

[离线判读页](exchange-reader.html)不需要服务器。若本机已还原原文和首答，可以进行两份独立判读和一份争议裁决。每位判读者应在看到自动动作和其他人答案之前独立完成。下列示例为第二轮，第一轮去掉 `--cross`，第三轮将其改为 `--owner`。

```bash
.venv/bin/python -m scripts.public_eval.exchange_human --cross
.venv/bin/python -m scripts.public_eval.exchange_human --cross --ratings first.json second.json
.venv/bin/python -m scripts.public_eval.exchange_human --cross --ratings first.json second.json --adjudication third.json
```

第一条命令在 `data/local/cross-v1` 写入 `independent.json`。输入包含原话，只适合本地使用。勾选发言依据、选择主标签，必要时区分缺少支持与改变原意。正确或只答部分问题的回答必须选到实际引文。导出的结果只有批次摘要、标注与发言号。若主类、原因或发言依据完全不相交，第二条命令生成不含原投票的 `disputed-*.json`。在同一页面只重读争议部分，再执行最后一条。脚本拒绝将同一文件当两位读者，文件不同也无法证明读者身份。没有分歧时直接输出本机复算。独立文件和重算结果不修改研究主读。
