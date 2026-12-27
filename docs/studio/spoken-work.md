# 1.36 · 识别会后工作，同时保留确认权

[取样与判断约定](field-validation/spoken-work-plan.md) · [冻结的分类结果](field-validation/spoken-work-labels.json) · [汇总](field-validation/spoken-work.json) · [发言来源](heading-sources.md)

## 从一段话开始

```text
林玥：今天已經發出舊通知，後續我們會再提供更新資料。
楊晨：如果工程通過，我們會在會後通知客戶。
林玥：請營運團隊週五下班前提交演練清單。
周研：上次我們已經整理出來了，不用再寄。
```

在“导入会议”里贴入以上合成材料。查看“会后线索”，第一句只标亮后续部分，第二句保留前提，第三句只是请托。最后一句不应产生任务。

- 展开补充线索可查看更多位置。每场新增的优先线索最多 4 个，包含补充时共最多 6 个。已有正式候选、英文复核和录音提示独立处理。
- “核对整段”回到当前原文。“暂不跟进”只改变当前工作区的提示，可从暂缓区恢复。它不等于完成或拒绝任务。发言文字或说话人变化后重新检查，若完全恢复原有内容，已记录的判断可能重新适用。
- “拟为行动”会打开原有的审批表。标题可以重写，负责人和日期不预填。按原文复核前置条件。适用条件的任务确认后会阻塞，待用户确认条件满足后才能推进。已引用本段的任务可以直接查看。复核线索本身不参与批量创建或默认行动项导出。

## 为什么不能只做繁简转换

[1.35](https://github.com/ceres0/MeetingAgent/commit/6e90d93)在 442 份档案只产生 4 个候选。抽查发现连接词和时间片段可能被当作人名，还有已经整理好的材料、会中完成的事项。下一步先保护明确的现有分工，再把不确定内容单独放在复核区。判定关键词时进行有限的等长字形对应，引用始终取自原稿当前文字。

| 方案 | 开发组明确行动 / 48 | 跨年明确行动 / 57 | 两组合计反例 / 244 | 442 份中所有提示位置 |
|---|---:|---:|---:|---:|
| 原版 | 0 | 0 | 0 | 4 |
| 只将发言文字转简体 | 1 | 0 | 9 | 669 |
| [第一版宽松提示](https://github.com/ceres0/MeetingAgent/commit/0893172) | 23 | 36 | 18 | 2,183 |
| [严格筛选](https://github.com/ceres0/MeetingAgent/commit/7069f9a) | 27 | 15 | 1 | 634 |
| 最终优先提示 | 31 | 28 | 2 | 987 |
| 主动展开补充 | 36 | 36 | 9 | 1,816 |

每个分子都按原文行计，指行动候选或复核区是否包含那个位置。普通行与富集行动的分层没有按原始占比加权。明确行动和反例以外还有 34 行具体请托、117 行条件不清等内容，默认提示分别包含 10 和 8 行，展开后为 14 和 17 行。没有预填负责人也不能证明身份判断正确。只转换字形时，命中的 13 行均预填了负责人。新线索均不自动分派。

**取舍没有被合计数掩盖。** 默认提示与宽松版合计都找到 59/105，开发组增加 8 行，复核组减少 8 行。默认反例从 18/244 降到 2/244。若主动展开，可多找 13 行，代价是反例多 7 行。优先区每份文件的中位数为开发 3 行、复核 2 行，展开后分别为 5、4。仍有 33 行明确行动即使展开也未被找到。原文片段和具体归属仍需查看，不能把 72/105 当成任务自动创建准确率。

## 哪些尝试没达到目标

1. [先限制数量](https://github.com/ceres0/MeetingAgent/commit/4167cc2)后，开发组从 23/48 到 24/48，复核提示从 869 处降为 516 处。但再抽样本之外的 60 处提示，发现 17 处为现场操作。增加前后语境，比较 28 组默认门槛，严格筛选在开发组达到 27/48，在跨年文件只有 15/57。继续处理截止时间、后续交付、部门承诺和过去式，未直接采用最严格的方案。
2. 用 42 个文字特征拟合正则化逻辑回归，按会议文件做五折验证。软标签分别给明确行动、请托、条件不清和反例 1、0.75、0.25 和 0。选择时限制开发集提示中位数不高于 2、上限不高于 4、反例不高于 6 行。开发五折 17/48，跨年 20/57。该比较的手写特征已受两组观察启发，不能当作独立预测。没有把权重加进默认路径。
3. 定稿后，从跨年组另外 529 个未进入原标注样本的优先提示位置中，按固定摘要顺序取 80 个，来自 65 个文件。查看选中短句及相邻上下文，单次 AI 初标为明确行动 34、请托 11、条件或对象不明 19、现场及其他噪声 16。先前的 60 处抽查是另一组，不应直接比较百分比。两次均只公开标签分布和重建方法。

## 试过本地模型后，为什么保留规则

使用已有的 [Qwen3 1.7B 四位量化](https://huggingface.co/mlx-community/Qwen3-1.7B-4bit)和本机 MLX。只读核过指纹的本地权重与 500 行处理后的公开片段，去掉姓名标签、常见联系方式及部分英文，未提供初标结论。关闭思考模式，在指定单数字标签中取模型末位输出分数最大的值。题目是一行一问，不提供整场上下文或排序上限，与规则回放的工作量不能直接换算。

| 固定提示 | 被判为明确的 105 行中找到 | 被判成明确的反例 | 逐行计时合计 |
|---|---:|---:|---:|
| 二分类 | 17 | 14 | 591.66 秒 |
| 三分类，增加待核对类 | 0 | 0 | 974.71 秒 |

三分类所有 500 行都选了 0，待核对类也没有命中。复查了三个合成输入的原始分数和贪心生成，均选 0。二分类能找出其中的个人承诺。该异常只适用于此权重、模板和任务。两次本机计时包括逐行推理和读取分数，不含装载权重，设备还在做其他工作。这是未上线的诊断，未调用外部模型。

**局限。** 同一 AI 助手按文本做单次判断，构建规则前已经看过两个分组的文字，修复时也检查了跨年失败。这里是同源迭代回放。公开论坛的表达不能替代企业周会。需要独立复标、验证不同地区和会议类型后，才适合讨论更宽的应用范围。


## 如何复现

只核对已发布计数，运行 `uv run python -m scripts.public_eval.commitment_report`。要复跑公开档案，先按[逐字稿说明](heading-privacy.md#如何复现)准备对应仓库，再以 1.36 的代码执行。需要带 NumPy 的本机环境。每次切换时只替换产品模块，取样和判分脚本一直固定。

```bash
uv sync --extra speech
.venv/bin/python -m scripts.public_eval.commitment_sample
load_studio_snapshot() {
    snap=$(mktemp -d)
    git archive "$1" src | tar -xf - -C "$snap"
    export PYTHONPATH="$snap/src"
}
load_studio_snapshot 6e90d93
.venv/bin/python -m scripts.public_eval.commitment_eval original
dictionary=$(mktemp -d)
uv pip install --target "$dictionary" --only-binary=:all: --no-deps OpenCC==1.4.2
PYTHONPATH="$dictionary:$PYTHONPATH" .venv/bin/python -m scripts.public_eval.commitment_eval convert
load_studio_snapshot 0893172
.venv/bin/python -m scripts.public_eval.commitment_eval lead
load_studio_snapshot 4167cc2
.venv/bin/python -m scripts.public_eval.commitment_eval bounded --split dev
.venv/bin/python -m scripts.public_eval.commitment_audit bounded
load_studio_snapshot 7069f9a
.venv/bin/python -m scripts.public_eval.commitment_trade
.venv/bin/python -m scripts.public_eval.commitment_eval restricted
.venv/bin/python -m scripts.public_eval.commitment_eval restricted-plus
unset PYTHONPATH
.venv/bin/python -m scripts.public_eval.commitment_rank
.venv/bin/python -m scripts.public_eval.commitment_eval final
.venv/bin/python -m scripts.public_eval.commitment_eval expanded
.venv/bin/python -m scripts.public_eval.commitment_audit final
```

仅在兼容 MLX 的 Mac 上重做模型部分，需要按[前期复现](reproduce.md)准备 `qwen` 权重，使用 [OpenCC](https://github.com/BYVoid/OpenCC) 的对照仅在上面的转换试验使用。模型对照在独立环境中执行，不依赖云端密钥。不同设备的运行时间和量化分数可能波动。执行下列命令会在被忽略的本机目录写入处理后的公开片段和预测分数。不要把该目录发布。

```bash
.venv/bin/python -m scripts.public_eval.commitment_pack
envdir=$(mktemp -d)
uv venv --python 3.12 "$envdir/mlx"
uv pip install --python "$envdir/mlx/bin/python" mlx-lm==0.32.2 mlx==0.33.0 transformers==5.27.1
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
"$envdir/mlx/bin/python" -I -B scripts/public_eval/commitment_local.py binary
"$envdir/mlx/bin/python" -I -B scripts/public_eval/commitment_local.py three
.venv/bin/python -m scripts.public_eval.commitment_report --write
```
