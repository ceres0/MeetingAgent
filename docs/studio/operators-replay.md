# 第十九批复算与人工复核

[结果解读](operators-study.md) · [样本边界](field-validation/operators-source-qa.md) · [试验规则](field-validation/operators-candidate.md) · [计时方法](field-validation/operators-cost.md) · [区间与改判](field-validation/operators-intervals.md)

## 不含会议原文的校验

在发布树根目录安装锁定依赖后可离线运行。命令核对来源位置和已记录的判断、读者稳定性、历史分组重训、每条判定、计时与交付选择。公开仓库没有逐字稿、模型原回答或判读笔记，无法仅靠数字记录对语义重新标注。

~~~sh
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for task in panels boundaries features aliases regression report checks slices reconstruction reliability cost intervals lookup fragility fit
do
  .venv/bin/python -B -m "scripts.public_eval.operators_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

[先行公开的登记](https://github.com/ceres0/MeetingAgent/commit/f26614cb928522ed62e9ce74124015aa90eb6c91)锁定答复、活动分组、选择条件及 1,246 份文件摘要。[研究代码](https://github.com/ceres0/MeetingAgent/commit/99ceec0224522e49a85f069fceb82c7ed6f20e78)与摘要配对。[查找补充方案](https://github.com/ceres0/MeetingAgent/commit/fdd1a5389043c41965b3955d8e64f0591aad3682)另列，不参加选版。此后先记录[隐藏引用的最小支持集](https://github.com/ceres0/MeetingAgent/commit/ce661693ed8d594f9d39672f1ac900f1482d58a1)，再记录[混排实引判读](https://github.com/ceres0/MeetingAgent/commit/26afb867553adb9fcfc4b8b8d5bd828da53908ef)。提交顺序只能验证记录顺序，不能证明读者完全独立。

## 持有原始缓存的复核

按[历史环境](turns-replay.md)准备本地权重和页面缓存。需要 1.56、1.78、1.91、1.92 和 1.93 的独立源码树，版本摘要见[冻结文件](field-validation/operators-freeze.json)。交付版 1.94 有独立动作收据。网页和分词若有变化应当开新实验，不沿用标签。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.operators_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.operators_wire --restore
python -B -m scripts.public_eval.operators_human
python -B -m scripts.public_eval.operators_human --audit
~~~

1. 在隔离试验目录中，用研究版运行 `operators_wire --generate small` 和 `--generate large`，每份只取首答。两种长度共用生成前缀。先做 `operators_reconstruction --display`，密封判断后再读 `operators_aliases --display`，禁止在判读前查看服务决定或复读分数。输出均只留本机。
2. 判读完成后，分别用 `operators_wire --reader "$READER_ASSETS"` 和 `operators_checks --reader "$READER_ASSETS"` 取得两种顺序和换代号的本地复读。短文本另跑 `operators_checks --encoder`。保留重复、一致和分歧各自的分母。
3. 用本批评测脚本，逐版将各源码树的 src 放在 PYTHONPATH 最前，执行 `python -B -m scripts.public_eval.operators_service`。1.78 与 1.92 逐条一致，1.91 只取当时首选。1.93 另测固定、强制打分与分项关闭。1.94 须完全复现选定的实际动作。历史功能测试使用原公开代码或明确列出的后续兼容摘要。
4. `operators_lookup --capture` 需要 Node.js，在本机将同文件内的连续发言传给应用实际使用的查找函数，输出只有位置和计数。按登记的首条、末条和前后四段范围核对可达性。已存结果直接运行 `operators_lookup`。
5. 计时只在空白试验副本上对交付版运行一次 `operators_cost --measure`。日常复算读取已记录的原始微秒数，不重写记录。

## 独立人审

用[离线判读页](exchange-reader.html)分别载入本地 `data/local/operators-v1/review-one.json` 和 `review-two.json`，每人 145 项，其中 129 条不同改述。定向复核另有 `audit-one.json` 与 `audit-two.json`，每人 78 项，其中 70 条不同改述。这份抽查集不能估计整批准确率。

两位独立读者交卷后用 `python -B -m scripts.public_eval.operators_human --ratings first.json second.json` 生成裁决记录，第三位裁决后附加 `--adjudication third.json`。定向抽查再加 `--audit`。本轮未收到真人判断。不要公开底稿、凭据或私有会议。
