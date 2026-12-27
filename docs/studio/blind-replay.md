# 1.40 至 1.43 · 对照与复跑

[开发及封存组](blind-study.md) · [压缩对照](paired-compression.md) · [工具价值](tool-value.md) · [逐版记录](iterations.md)

## 不下载会议与模型

在发布分支根目录运行。基础检查只访问仓库中的匿名汇总、判读和版本清单，适合 CI。它们能查出分母、版本、配对和数量矛盾，无法重新评判每一段中文的意思。

```bash
uv sync --frozen --extra codex
source .venv/bin/activate
python scripts/check_studio_release.py
for test in retest_controls retest_report source_trace blind_report blind_summary tool_value_report tool_votes vote_sensitivity pair_report critic_report rewrite_report support_calibrate support_report rewrite_route field_scorecard
do
  python -m "scripts.public_eval.$test"
done
python -m scripts.public_eval.pair_report --batch council
python -m pytest -q tests/studio/test_local_rewrite.py tests/studio/test_timeline.py tests/studio/test_blind_guard.py tests/studio/test_relation_scope.py tests/studio/test_claim_guard.py
```

浏览器的依赖和完整回归说明见[仓库首页](../../README.md)。可单跑 `node scripts/studio_disclosure.mjs`、`node scripts/check_tour.mjs` 和 `node scripts/check_field_view.mjs`。交互验证用临时合成库和进程内模拟的模型，模型真实生成另行记录。

## 有意复跑原始材料时

先单独克隆完整发布分支。以下命令用于空的实验目录，按每节的前置条件执行。原话、模型、下载缓存和每次推断明细留在被忽略的 `data/local`，不要放进日常工作库。不要使用不可信仓库的执行脚本。第三方资料可能下线或修改，声明使用范围也可能变化。实验要求与清单一致，缺失时不要补造。写入命令会更新当前副本的统计文件，生成结果按首次返回保留，禁止重试择优。

1. [先前的复跑记录](inquiry-replay.md#可选准备)、[初期语料](reproduce.md)、[现场资料](field-replay.md)和[标题逐字记录](heading-privacy.md#如何复现)说明旧素材准备。旧组仅用于查重复和比较，包括 QMSum、VCSum、既有中文发布会、项目原始纪要、标题档案。企业去重还需要已有的 `ir` 和 `fed` 下载，在隔离环境按 `pdf_reference.py` 的版本要求运行 `--split dev` 和 `--split test`。本次附加的联合国分栏提取使用另一个隔离环境。
2. 只需重做跨会决策试验，可以跳过改述推断。新中文会议只需下面的飞桨固定提交。英文工单依赖前轮的 `inquiry_archive` 项目库。
3. 对于同一批输出，先核验来源与生成结果摘要再复用判读。若更换模型、平台、解码参数或生成结果指纹不同，另建批次重新进行隐藏顺序判读。不得把仓库的标签套在别的文本上。

```bash
set -e
base=data/local/untouched-zh-v1
mkdir -p "$base"
git init --bare "$base/paddle.git"
git -C "$base/paddle.git" fetch --depth=1 https://github.com/PaddlePaddle/community.git 8b97796f8ff0078a93a9bc5d51b7b647ea566602
git init --bare "$base/chinese-ig.git"
git -C "$base/chinese-ig.git" fetch --depth=1 https://github.com/w3c/chinese-ig.git 1d060ee277500061766b366bf22ccc8b50f0f711
python -m scripts.public_eval.blind_sources --fetch
python -m scripts.public_eval.blind_sample
python -m scripts.public_eval.blind_business --fetch
python -m scripts.public_eval.pair_sources --fetch
python -m scripts.public_eval.council_archive --fetch
uv run --no-project --python 3.13 --with pypdfium2==5.15.2 --with httpx python -m scripts.public_eval.council_sample
uv run --no-project --python 3.12 --with pdfplumber==0.11.9 python -m scripts.public_eval.council_reference
uv run --no-project --python 3.13 --with pypdfium2==5.15.2 --with httpx python -m scripts.public_eval.council_layout
python -m scripts.public_eval.support_archive --fetch committee
python -m scripts.public_eval.support_archive --fetch issuer
python -m scripts.public_eval.support_archive
python -m scripts.public_eval.support_sample
python -m scripts.public_eval.support_archive --series retest --fetch committee
python -m scripts.public_eval.support_archive --series retest --fetch issuer
python -m scripts.public_eval.support_archive --series retest
python -m scripts.public_eval.support_sample --series retest
uv run --no-project --python 3.13 --with pypdfium2==5.15.2 --with httpx python -m scripts.public_eval.source_trace --write
```

`blind_sources` 仅用 git 对象读取标为普通文件的固定文本。企业样本只收录[原始发布日期与发行人均通过筛查的问答](field-validation/blind-business-files.json)。外部机构清单和分栏步骤见[跨机构协议](field-validation/council-plan.md)。`blind_sources`、`blind_business`、`pair_sources` 和 `council_archive` 可去掉 `--fetch` 检查本机已有文件。最后一批的 `support_archive` 去掉整个取数参数时仅验证并合并本地清单。

## 离线模型和两种核验环境

真实生成使用 Apple Silicon、Python 3.12、mlx-lm 0.32.2，贪心解码。使用已有项目环境与可选 ONNX 依赖。下载工作与离线运行分开。没有使用 API 密钥。

- 1.7B 的准备方式见[本地规划器](inquiry-replay.md#可选准备)。4B 使用[固定提交](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit/tree/50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b)中的六份文件。按 [Q4 清单](../../scripts/public_eval/blind_model.py)放进 `$base/q4`，目录不含其他文件，不使用远端代码。小模型使用固定分词模板并关闭思考，大模型按该 Instruct 版本的文本模板构造输入。
- [本地语义核验](claim-checks.md)列出固定 mDeBERTa 版本及文件。把 tokenizer.json 与 model_quantized.onnx 放在 `data/local/inquiry-1227`，同版本的 `onnx/model.onnx` 另存为 `$base/full.onnx`。文件指纹由 [blind_nli.py](../../scripts/public_eval/blind_nli.py) 及产品代码检查。全精度只用于研究。
- 下面各节共用历史版本函数。脚本从当前副本加载，只有产品代码切换到历史提交。所有提交均可在完整的发布分支历史中定位。只读源代码，不要在同一目录安装多个可编辑版本。

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
old=$(mktemp -d)
for rev in e86cf01 fc372c1 63b3624 c94a13c 93afc49 c7bb590 b238d7f 9c082bc c1ca366
do
  mkdir -p "$old/$rev"
  git archive "$rev" src | tar -xf - -C "$old/$rev"
done
run_old_studio() {
  local rev="$1" module="$2"
  shift 2
  PYTHONPATH="$old/$rev/src" python -m "scripts.public_eval.$module" "$@"
}
```

## 生成与核验

已提交的标签分别绑定每版输出的散列。若做新判读，请在独立目录保留自己的运行、隐藏顺序并单独冻结，之后再运行计分，禁止覆盖已发布记录。示例中的 `--write` 只用于生成本地报告。生成器与复核模型都需要上述可选依赖。

```bash
for stage in pilot transfer sealed business
do
  python -m scripts.public_eval.blind_model "$stage" small
  python -m scripts.public_eval.blind_model "$stage" large
  # 检查首次模型返回与已发布标签是否一致
  python -m scripts.public_eval.blind_nli "$stage" int8 full
  run_old_studio e86cf01 blind_eval "$stage" baseline
  run_old_studio 93afc49 blind_eval "$stage" candidate
done
for size in small large
do
  python -m scripts.public_eval.blind_critic pilot "$size"
  python -m scripts.public_eval.critic_pair "$size" pilot transfer
done
run_old_studio fc372c1 blind_eval pilot first
run_old_studio 63b3624 blind_eval pilot final
run_old_studio 63b3624 blind_eval transfer first
run_old_studio c94a13c blind_eval transfer second
python -m scripts.public_eval.blind_report --write pilot --tags baseline first final candidate
python -m scripts.public_eval.blind_report --write transfer --tags baseline first second candidate
for stage in sealed business
do
  run_old_studio 63b3624 blind_eval "$stage" first
  run_old_studio b238d7f blind_eval "$stage" final
  python -m scripts.public_eval.blind_report --write "$stage" --tags baseline first candidate final
done
run_old_studio e86cf01 blind_wire baseline
run_old_studio 93afc49 blind_wire candidate
run_old_studio b238d7f blind_wire release
python -m scripts.public_eval.blind_summary --write
```

`pilot` 的 `first` 是最早尝试，`final` 是用于第一次迁移的 1.40 版本。其间临时的 `second` 没有独立代码提交，仅保留当时的统计，主结论不依赖这个临时值。其他组的 `first` 表示 1.40。候选 `candidate` 在最终两组之前冻结。聚合开发数据使用候选版本，封存和企业组同时检查 `final`。表中每一版均使用相同原始响应。用 `blind_read 批次 --start 1 --stop 8` 可在本地查看隐藏顺序材料，`--labels` 参数一次提供该批完整的双字母序列。

```bash
# 首先重放初次采集，包括隔离的损坏输入。不要拿损坏的输出判语义。
python -m scripts.public_eval.pair_generate --batch initial --generate small
python -m scripts.public_eval.pair_generate --batch initial --generate large
for batch in pair council
do
  python -m scripts.public_eval.pair_generate --batch "$batch" --generate small
  python -m scripts.public_eval.pair_generate --batch "$batch" --generate large
  # 原始输出和判读相符后才可继续
  run_old_studio e86cf01 pair_report --batch "$batch" --replay baseline
  run_old_studio b238d7f pair_report --batch "$batch" --replay release
  python -m scripts.public_eval.pair_report --batch "$batch" --write
done
python -m scripts.public_eval.critic_report --screen
for size in large small
do
  python -m scripts.public_eval.critic_pair "$size" council
done
python -m scripts.public_eval.critic_report --write
run_old_studio b238d7f rewrite_report --write
```

`pair` 与 `council` 是不同材料、相同方案。分别使用 `pair_generate --batch 批次 --show 1 8` 查看原文与已置换的两列，判读同样使用 `--labels`。1.39 没有压缩开关，交叉组只在它的真实服务器核验路径重放新提示输出。1.42 在接口边界同时核对实际指令。注册的两级检查只对新机构中仍放行且不是照录的低支持内容额外投票。可用压缩以原文支持、通过检查和字符缩减共同计分。单段工作台重放只检查 1.7B 对应的新提示，不能重复累加为新样本。

## 强固定流程与自适应选择

```bash
python -m scripts.public_eval.blind_topics
for team in pfcc ppsigs
do
  run_old_studio e86cf01 tool_frontier "$team" before
  run_old_studio c7bb590 tool_frontier "$team" after
  python -m scripts.public_eval.tool_frontier "$team" timing
  python -m scripts.public_eval.tool_votes --run "$team"
done
for s in dev test
do
  run_old_studio c7bb590 tool_hops "$s"
  python -m scripts.public_eval.tool_hops "$s" --release
done
python -m scripts.public_eval.tool_value_report --write
python -m scripts.public_eval.tool_votes --write
python -m scripts.public_eval.vote_sensitivity --write
```

每种检索安排交错运行三遍，单独计时组不要与模型推断同时运行。模型方向选择各题单次记录，题目与参照日期来源独立。时间受硬件、后台任务影响，复核时优先看相同题目、目标覆盖、错误引用、打开份次和实际模型调用数。若只想检查存档，不要使用 `--write`。所有匿名文件在 [field-validation](field-validation/) 中。

若需核对 1.42 结构化导入修订对旧查证结果的影响，在上述查询和方向回放完成后运行 `python -m scripts.public_eval.query_replay`。该脚本只重跑实际定序或按候选分布查找的操作，不重建、猜测或复用模型的选择。

## 专用来源核验模型和按需第二稿

本组的[输入](field-validation/support-sample.json)、[专用核验阈值](field-validation/support-choice.json)和[二次生成规则](field-validation/rewrite-route-plan.md)全部在首次生成前登记。在联合国批次，`initial` 绑定首次 128 条原始生成，`council` 检查前一批摘要并直接复用 33 份初次有效输入的返回，只重做损坏的 31 份。关于这个要求和独立 PDF 文本检查，详见[采集修复记录](council-proof.md)。

另将 Horizon-Labs 的 [Small](https://huggingface.co/Horizon-Labs/hallucination-guard-small/tree/de598b4cc414e19b3572160b1aa02e874a5b6a82) 和 [Base](https://huggingface.co/Horizon-Labs/hallucination-guard-base/tree/f2b5fe364a78f7d4f171c08a534e998f98dc966f) 的 `onnx/model_quantized.onnx` 分别存为 `$base/support/small.onnx` 与 `$base/support/base.onnx`。两者的 tokenizer.json 内容相同，在该目录放一份即可。[校验器实现](../../scripts/public_eval/support_model.py)绑定文件摘要。使用 onnxruntime 1.32.0 和 tokenizers 0.23.3，CPU 两个计算线程。不需要下载任何训练代码，也不调用第三方推理服务。

```bash
for size in small base
do
  python -m scripts.public_eval.support_scan "$size" pilot transfer
done
python -m scripts.public_eval.support_calibrate --write
python -m scripts.public_eval.blind_model support small
python -m scripts.public_eval.blind_model support large
# 相同指纹才可继续使用已登记的隐藏顺序判读
run_old_studio e86cf01 support_report --replay history
run_old_studio b238d7f support_report --replay rules
for size in small base
do
  python -m scripts.public_eval.support_scan "$size" support
done
python -m scripts.public_eval.support_report --write
python -m scripts.public_eval.rewrite_route --write
```

同一用户请求上的策略对照沿用固定的两次原始生成。控制器只获得已请求候选的格式、压缩资格和原词保留程度，评测层在选择后关联判读。报告是基于真实返回值的离线反事实重放，不代表工作台实际并发生成两稿。

## 1.43 复盘和最后一轮

前面的 `release`、`rules`、`final` 是各自阶段的版本标签，不能一律用当前代码代替。迁移后从原始响应重建第四轮 1.39、1.42、首轮修复和新候选四条路径。新验收只比较三个冻结版本，避免向无关的中间版本重复调优。历史受控组需先按[原始检查记录](claim-checks.md#复跑)准备各份数据和已缓存分数。

```bash
run_old_studio 9c082bc retest_report --stage support --replay scope
python -m scripts.public_eval.blind_model retest small
python -m scripts.public_eval.blind_model retest large
# 接下来需要核对本批全新判读的指纹
python -m scripts.public_eval.support_scan base retest
for group in support retest
do
  run_old_studio e86cf01 retest_report --stage "$group" --replay history
  run_old_studio b238d7f retest_report --stage "$group" --replay prior
  run_old_studio c1ca366 retest_report --stage "$group" --replay final
done
python -m scripts.public_eval.retest_report --write
run_old_studio e86cf01 retest_controls --run history
run_old_studio b238d7f retest_controls --run prior
run_old_studio c1ca366 retest_controls --run final
python -m scripts.public_eval.retest_controls --write
```

最后核对 [1.43 方案取舍](relation-retest.md)和[版本记录](../../CHANGELOG.md)。所有真实改述和人工构造的边界测试分开统计。样本合计以有效输入文档为单位，不把多模型、多次回放、重新取句或重复的问题模板当成独立会议。


## 发布核对

在隔离的 Python 3.13 发布副本启用 codex、speech 和 speech-eval 后，全量测试 3,613 通过、6 跳过。跳过项均依赖没有公开分发的旧材料。普通工作台不需要这些材料。单独的 Python 3.12 离线演练实际加载了本机 Qwen3 和量化核验器，核对了条件提示、短稿对照、单步模型选择与同范围首尾证据。前端启动与打包测试、真实模型质量试验和真人使用效果分别看待，本次没有采集真人使用数据。
