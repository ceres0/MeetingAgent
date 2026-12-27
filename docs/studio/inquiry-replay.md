# 1.37 至 1.39 · 从版本记录复跑

[逐条核验](claim-checks.md) · [工具选择](inquiry.md) · [按号查证](reader.md) · [评测前协议](field-validation/inquiry-plan.md)

## 没有语料或模型时

在产品发布分支根目录操作。最后四项都是离线测试，浏览器首次使用前需要安装 Node、依赖和 Chromium，见[项目说明](../../README.md)。汇总验证只检查输入指纹、配对、分母与数量约束，不能替代原文重放。

```bash
uv sync --frozen --extra codex
source .venv/bin/activate
python scripts/check_studio_release.py
python -m scripts.public_eval.claim_report
python -m scripts.public_eval.claim_pair_report
python -m scripts.public_eval.question_assertions
python -m scripts.public_eval.inquiry_report
python -m scripts.public_eval.reader_report
python -m pytest -q tests/studio/test_claim_guard.py tests/studio/test_inquiry.py
node scripts/check_tour.mjs
node scripts/studio_disclosure.mjs
node scripts/check_field_view.mjs
```

在独立的发布工作目录中完成了 1.39.0 验证。Python 3.13 基础环境含 Codex 可选包，3,462 项通过、7 项跳过。6 项需要未分发的历史材料，另 1 项为可选音频测试模块。单独启用音频依赖后，44 项音频测试通过，计数有交集。浏览器主回归为 37 个场景，另运行遮盖、错误说法隔离、报告、阅读试验和临时演练。没有调用外部会议或付费网关。

## 可选准备

在**独立的完整发布分支副本**操作。每轮原始输入、逐条判定、运行数据库均存在被 Git 忽略的 data/local 下。不要使用日常会议库或启动线上服务。重建本地回放库的脚本拒绝覆盖之前的目录，计时随机器变化。请先确认发布方对各项材料的使用范围。

1. [首次公开测评](reproduce.md)中取得 QMSum、VCSum、DebConf series 等文件。[现场资料](field-replay.md)说明中文发布会与 W3C 的 i18n、APA HTML 下载。[SCS 仓库说明](brief-history.md#复现与数据边界)给出不检出文件的固定提交下载方法。[标题档案](heading-privacy.md#如何复现)给出中文逐字稿准备步骤。
2. 新增聊天回放按清单获取两个团队在 2020、2021 和 2026 年的 125 份文本。已有材料时去掉 `--fetch`。准备后续数据仅运行一次。
3. 如需对照本机模型，在 Apple Silicon 的隔离 Python 3.12 环境安装同一份产品依赖和 mlx-lm 0.32.2，按[核验说明](claim-checks.md)另装 ONNX 依赖。下方的 Qwen 下载是可选步骤。应用仅接受固定版本的 6 个普通文件，指纹不符合会拒绝加载。模型目录不需要其他脚本。加 `--planner-dir` 后在“跨会调查”展开范围设置，可将自动选择改为优先使用本机模型。

```bash
python -m scripts.public_eval.field_archive --fetch i18n apa
python -m scripts.public_eval.inquiry_chat_archive --fetch
python -m scripts.public_eval.inquiry_archive
python -m scripts.public_eval.bootstrap --fetch --sources qwen
model=data/local/studio-real-20261226/models/qwen
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
meeting-agent studio --offline --planner-dir "$model" --data-dir runtime/isolated
```

## 在同批输入对比版本

以下脚本从 Git 提取产品模块，始终从当前分支读取评分脚本。不同历史阶段的路由脚本会写不同的文件名，因此路由部分需要取对应版本的脚本。不要把第三方语料仓库加入 Python 导入路径。下列步骤假设已在可运行可选模型的环境中；不用模型可跳过显式指定模型的命令，使用已发布的汇总报告。

```bash
set -e
cache=$(mktemp -d)
for rev in dcbaf1d 729f4dc e868395 b474cb5 255c50b c2b1df9 fc527a4 bd662b9 4420aea 98ba79a 488c3f4; do
  mkdir -p "$cache/$rev"
  git archive "$rev" src | tar -xf - -C "$cache/$rev"
done
replay_version() {
  local revision="$1" module="$2"
  shift 2
  PYTHONPATH="$cache/$revision/src" python -m "scripts.public_eval.$module" "$@"
}

replay_version dcbaf1d inquiry_study topics dev first fixed
replay_version 729f4dc inquiry_study topics dev adaptive
for split in dev test; do
  replay_version e868395 inquiry_study topics "$split" brief ordered final
  replay_version e868395 inquiry_study tasks "$split" fixed final
  replay_version b474cb5 inquiry_study topics "$split" model --model-dir "$model"
done
for stage in b474cb5 255c50b c2b1df9; do
  git show "$stage:scripts/public_eval/inquiry_routes.py" > "$cache/$stage/routes.py"
done
route_comparison() {
  local rev="$1"
  shift
  PYTHONPATH="$cache/$rev/src:." python "$cache/$rev/routes.py" "$@"
  PYTHONPATH="$cache/$rev/src:." python "$cache/$rev/routes.py" "$@" --model-dir "$model"
}
route_comparison b474cb5
route_comparison 255c50b
route_comparison 255c50b --transfer
route_comparison c2b1df9 --gate
python -m scripts.public_eval.inquiry_routes --release
python -m scripts.public_eval.inquiry_routes --release --model-dir "$model"

for group in previous extra; do
  replay_version fc527a4 inquiry_chats "$group" initial
  replay_version fc527a4 inquiry_chats "$group" initial --strict
  python -m scripts.public_eval.inquiry_chats "$group" revised
  python -m scripts.public_eval.inquiry_chats "$group" revised --strict
done
python -m scripts.public_eval.inquiry_report --write
replay_version bd662b9 reader_paths search prior id
python -m scripts.public_eval.reader_paths number
python -m scripts.public_eval.reader_report --write
replay_version 4420aea question_assertions --measure before
replay_version 98ba79a question_assertions --measure after
python -m scripts.public_eval.question_assertions --measure release
```

[逐条核验复现](claim-checks.md#复跑)包含短句生成和模型分数。首次核验实现保留在 [733413e](https://github.com/ceres0/MeetingAgent/commit/733413e)，初次语义结果和第二轮标注分别在 [391f22b](https://github.com/ceres0/MeetingAgent/commit/391f22b) 与 [35d209a](https://github.com/ceres0/MeetingAgent/commit/35d209a)。本机生成依赖具体权重、分词器和运行环境。输出散列不同不能继续套用旧标签。任何新一轮需另存初始结果、标注和失败类别。
