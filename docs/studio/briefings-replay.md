# 第十八批复算 · 双向核对的实际贡献

[结论](briefings-study.md) · [材料边界](field-validation/briefings-source-qa.md) · [事前方案](field-validation/briefings-candidate.md) · [耗时](field-validation/briefings-cost.md)

## 只用公开记录

在发布分支根目录执行。初次安装依赖后可离线运行。公开记录支持逐项重算、重拟合、分组和开关核对。重新判断语义需要原文，公开仓库没有上传对话文本、模型原回答与人工表格。

~~~sh
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for task in panels boundaries pilot features fit aliases regression meter report checks reconstruction reliability slices cost intervals lookup
do
  .venv/bin/python -B -m "scripts.public_eval.briefings_$task"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
~~~

- [锁定代码、样本和选择条件](https://github.com/ceres0/MeetingAgent/commit/ee62e5679c7d44811c930d1a3ada6631f08b2b3c)后读取 104 份首答。前 17 批用于拟合，留批时只重拟合新增模型，不能解释为整套策略对这些历史资料全盲。[补充比较计划](https://github.com/ceres0/MeetingAgent/commit/903c0d3585c365f24a963c41d62881f6dc6218f1)单独登记，与选用哪个版本无关。
- 先提交[隐藏原引用的重建表](https://github.com/ceres0/MeetingAgent/commit/0ca0582889dfa78f18aab422796970d73be31be2)，再提交[引用可见的打散表](https://github.com/ceres0/MeetingAgent/commit/f79bd78ee4c3e3908b804c71f44dd02db4291afb)。两遍均未读取系统动作和复读分数。提交顺序可核，不等于第三方独立见证，也不排除同一个开发 AI 记住内容。
- 复算 1.56、1.78、1.89 研究首选、1.90 日常、1.91 三档和全部固定与消融对照。要求 1.78 和 1.90 一致。104 次请求的格式、整答撤下、部分可见、提醒和保留都进入相同边界。1.92 对应 `previous`，必须重放 3,538 份历史请求和本批全部请求，核对动作、提醒、控制项与调用次数。
- [评分分配](field-validation/briefings-ordering.json)只比较进入新增判断的句子。用同一组内实际新增拦截数作配额，离线对比排序。新增配额为零时，无法区分排序好坏。比较全部应用策略另看[配对重采样](field-validation/briefings-intervals.json)。
- [复读与定位交集](field-validation/briefings-reliability.json)区分所有主判、共同确认、能够重建、同类同位置和严格稳定子集。共同确认的依据是两方对支持或缺证同判，不能据此宣称两方都标出了相同的错误类型。

## 计数修正如何复核

第一次运行 `briefings_report` 在计数检查处中止。旧计数器装在消融替身之外，空函数也被算作实际复核。保留[原始外层计数](field-validation/briefings-wrappers.json)，补充[独立计数程序](../../scripts/public_eval/briefings_meter.py)，不改登记代码及原始动作。

1. 在 1.91 的真实复核函数上加计数，随后装载原有的关闭开关。对首选、关闭复议和关闭直接证据三个设置各重放 104 次。要求 312 份记录的判定、提示、整答状态及外层计数全部复现。
2. 首选实际执行 19 次复议、112 次直接证据检查。关闭复议时只有 19 次替身调用，关闭直接证据时只有 112 次替身调用。[修正后的执行计数](field-validation/briefings-profile-candidate.json)仅把各自被关闭的字段记为实际执行的零次，其他字段逐位相同。
3. 命令 `briefings_meter` 锁定原始记录摘要并检查差异范围。修正不改变任何推理结果、标签、计时、候选得分或门槛。产品核验无需此程序。

## 持有本地材料时

按[复算环境](turns-replay.md)准备与登记匹配的模型与页面缓存。在隔离的目录运行，保留所有公开原始记录。网页或字词切分发生变化时不能沿用旧标签。以下命令验证输入和评审资料。

~~~sh
export PYTHONPATH=src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B -m scripts.public_eval.briefings_inputs "$READER_ASSETS"
python -B -m scripts.public_eval.briefings_wire --restore
python -B -m scripts.public_eval.briefings_human
python -B -m scripts.public_eval.briefings_human --audit
~~~

- 要重建生成，先使用登记版和冻结缓存，分别运行 `briefings_wire --generate small`、`--generate large`。每个模型必须只生成一次，输出上限为 420 词元。短输出是同一次生成的前缀，不能当作另一台设备的耗时。
- `briefings_reconstruction --display` 和 `briefings_aliases --display` 会输出含真实材料的本机表格。先密封隐藏引用的判断，接着按混排表复核实际引用。完成两次判断后方可重新运行 `briefings_wire --reader "$READER_ASSETS"` 及 `briefings_checks --reader "$READER_ASSETS"`。另用 `briefings_checks --encoder` 检查短文本推断。核验代号变换时，无法无损替换的项目单独报告。
- 要重放服务，将各版本源代码放在不同的 `PYTHONPATH` 首位，评测脚本使用本批版本。对 1.56、1.78、1.89、1.90、1.91、1.92 分别执行 `python -B -m scripts.public_eval.briefings_service`。先把工作副本的 1.91 修正计数移到独立目录，保证原计数器可以写入该副本。随后在 1.91 上执行 `briefings_meter --capture`，比对输出和原文件。已发布的整套证据不要原地覆盖。
- [计时](field-validation/briefings-microseconds.json)保留 8 种顺序的墙钟和进程 CPU 微秒。使用 `briefings_cost` 重算。只有全新实验目录可在 1.92 执行 `--measure`。手机、首答生成、外部网络和浏览器交互不在服务计时中。
- [引用对照](field-validation/briefings-reference-plan.md)把每个真实可见、有查找提示且还有选取空间的句子模拟增加第一段。Node.js 仅运行本机页面的查找算法，随后通过只读请求比较原引用和勾选后的核验状态。重新提取位置用 `briefings_lookup --capture`，只核对记录用 `briefings_lookup`。无人工点击数据，不能视作自动纠错。

## 人工复核

请两位不同审核者分别用[离线判读页](exchange-reader.html)打开 `data/local/briefings-v1/review-one.json` 与 `review-two.json`。完整表每人 216 项（200 条不同改述加核对项），定向复查另有 `audit-one.json` 与 `audit-two.json`，每人 139 项（124 条不同改述加核对项）。后者集中在争议和变动位置，只用于排查。

用 `python -B -m scripts.public_eval.briefings_human --ratings first.json second.json` 比较两人记录。裁决时追加 `--adjudication third.json`，定向表需同时加 `--audit`。无需外发底稿。没有收到两人独立判断或第三方裁决时，人工一致率留空。
