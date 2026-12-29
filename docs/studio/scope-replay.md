# 第九批复算指南

[判断与限制](scope-study.md) · [实验登记](field-validation/scope-candidate.md) · [原文核对](field-validation/scope-source-qa.md) · [试算成本](review-lab.html)

## 从公开数字重做检查

推荐使用完整的 1.74 源码快照，避免后续改版造成文件指纹差异。首次准备环境需要对应缓存或软件源。下列复算不需要网络模型、转写文件、本机大模型权重或 API 密钥。

~~~bash
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for part in boundaries fit regression report comparison queue consistency aliases provenance forums focus stability uncertainty audit losses
do
  .venv/bin/python -B -m "scripts.public_eval.scope_$part"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
.venv/bin/python -B -m pytest -q tests/studio/test_scope*.py tests/studio/test_predicate_review.py
~~~

- `boundaries` 查 125 个来源的抽取位置和页末信号。`fit` 用八批去文本的[训练数值](field-validation/scope-training.json)重新训练两套分类器。按会议分成五折，再把每一批作为独立验证集。两种统计量都用来校准门槛。数值复算能验证训练与选择过程，不能凭这些数值重建原话或证明标签正确。
- `regression` 复算八批记录。训练和重放包含 2,392 个请求位置，最早三批按原有单条计分。最后五批原本只给出一条的回答另外汇总，和主表重叠，不能累计。`report` 核对[输入与策略指纹](field-validation/scope-freeze.json)、同一请求的次数、模型首答顺序、引用和读者记录、门槛及最终选择。一条候选可对应多项事实，原文中的用户或提问者不会自动成为执行者。
- `comparison` 在实际新增撤下名额内比较原序、先少引、先多引和分层随机。另按窗口、系列重抽。每个区间都按“参照的错误率减去对照策略的错误率”显示，正数表示少犯错。它只描述当前样本。`queue` 让只看风险分的固定排序也获得同样数量的额外撤下名额。两边都保留确定的直接冲突，均不将先前恢复的内容算作新拦截。
- `consistency` 复核同一读者获得最少话题信息时的变化。仅增加确有不同的提示及补充控制题，不影响判读或发布。`aliases` 仅看能原样还原的字母轮换和中文化名。`provenance` 估计连续照录、仅在别处找到原话和重新改述的差异。照录是弱匹配，不能自动排除发言归属错误。`forums` 和 `focus` 对称谓、讨论形式和发布时间分层。`stability` 逐次移除一个系列，并校正 15 次固定策略对比。`uncertainty` 计算允许每个争议标签变化时两组比率的上下界，同一去重陈述共用同一判断。[计算方式与局限](field-validation/scope-uncertainty.md)
- `audit` 事后复算去除分析师接入上一轮和简称疑点后的差异。核实网页边界时另加 `--capture`，需要当时的完整原网页。`losses` 核对 31 处误拦的发生阶段，含整答退回。单靠公开账本无法证明分类理由，需用原始记录和 `--capture` 复验。
- [试算页](review-lab.html)在第七、八、九批选择批次和判读范围，查看权重变化的影响。上限使用正确条数乘以允许的增幅后向下取整，再加到两个参照中较低的误拦条数。不能把“符合当前误拦上限”解释为发布准入。`field_scorecard` 核对[离线对照](field-scorecard.html)的来源与数字。

## 在有原始材料的电脑上独立盲审

`data/local/scope-v1` 中的原始证据、问答、人员信息和每张卡片的笔记不得随结果上传。接收两份表的读者可以先在[离线审阅页](exchange-reader.html)做九个合成练习，正式判读时只看分配给自己的文件，使用[主要分类标准](field-validation/exchange-reading.md)与[错误细分](field-validation/cross-subtypes.md)。引用外的背景可说明指代，不能支持独立新事实。先看引用是更保守的阅读方式。

~~~bash
.venv/bin/python -B -m scripts.public_eval.scope_human
.venv/bin/python -B -m scripts.public_eval.scope_human --ratings first.json second.json
.venv/bin/python -B -m scripts.public_eval.scope_human --ratings first.json second.json --adjudication third.json
~~~

第一行导出 `review-one.json` 和 `review-two.json`。第二行读取两份互不相同的判读结果，存在分歧才需要最后一步。第三名读者在同一离线页打开 `resolve-*.json`，只需读争议与少量对照。选择性检查可以在三条命令分别追加 `--audit`，用 `audit-one.json` 和 `audit-two.json` 完成。这些结果不修改已封存的 AI 票。程序能检查文件和对应关系，无法验证独立阅读者身份。

## 需要原始资料的研究复现

使用[候选快照](https://github.com/ceres0/MeetingAgent/commit/d2ac4561d9b376e69481a213b0cf0bc6d14dc7f9)及[第八批准备步骤](balance-replay.md)所需的历史原始文件。仅在原发布页面允许和可用时访问[已登记网页](field-validation/scope-panels.json)和[企业公告](field-validation/scope-sources.json)。若正文、广告、页脚等已变动导致校验失败，需要相同的历史副本，另换页面不能保留旧结论。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.scope_pdf --fetch
uv run --no-project --python 3.13 --with httpx --with pypdfium2==5.15.2 \
  python -B -m scripts.public_eval.scope_pdf --reference
.venv/bin/python -B -m scripts.public_eval.scope_pdf --check
.venv/bin/python -B -m scripts.public_eval.scope_panels --fetch
.venv/bin/python -B -m scripts.public_eval.scope_inputs
.venv/bin/python -B -m scripts.public_eval.scope_boundaries --capture
.venv/bin/python -B -m scripts.public_eval.scope_forums --register
.venv/bin/python -B -m scripts.public_eval.scope_features
~~~

在同一个候选快照里生成两套首答与复读记录。配置 `modelpy` 为本机 MLX 解释器，`reader_dir` 为已校验的本机复读模型父目录。参见[固定词元和本地权重](exchange-replay.md)。不要将未核验的模型目录用于此流程。复现时若提示、原始片段、模型或解码输出不同，旧票将无法复用。

~~~bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
for size in small large
do
  PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.scope_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.scope_wire --reader "$reader_dir"
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.scope_context --reader "$reader_dir"
~~~

新研究的首次判读须在读取复读意见、服务判定前按 `scope_wire --display` 的打乱顺序完成，并通过 `scope_wire --seal` 封存。复现已发表的一批时跳过这两个动作，直接还原存档。以下在完整的 1.74 源码树运行，使用本机原答和复读缓存。网关只回放同一原答，不发起生成请求。为避免引入不同下载方式，版本切换使用本地 Git 快照。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.scope_wire --restore
.venv/bin/python -B -m scripts.public_eval.scope_wire --secondary
.venv/bin/python -B -m scripts.public_eval.scope_context --seal
.venv/bin/python -B -m scripts.public_eval.scope_service --controls
root="$(mktemp -d)"
first=74f2b9bc6f9498035c90c1ad5027a4deee934bc2
last=4072c4c57062882b6c7178b6b5d91f238385d9b3
study=d2ac4561d9b376e69481a213b0cf0bc6d14dc7f9
for v in "$first" "$last" "$study"
do
  mkdir "$root/$v"
  git archive "$v" src | tar -x -C "$root/$v"
  PYTHONPATH="$root/$v/src" .venv/bin/python -B -m scripts.public_eval.scope_service
  if [ "$v" != "$first" ]
  then
    PYTHONPATH="$root/$v/src" .venv/bin/python -B -m scripts.public_eval.scope_aliases --capture
  fi
done
PYTHONPATH="$root/$study/src" .venv/bin/python -B -m scripts.public_eval.scope_queue --capture
PYTHONPATH="$root/$study/src" .venv/bin/python -B -m scripts.public_eval.scope_regression --capture
picked="$(.venv/bin/python -B -c 'from scripts.public_eval.scope_report import load, OUT; print(load(OUT)["selected"])')"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.scope_regression --shipping "$picked"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.scope_service
.venv/bin/python -B -m scripts.public_eval.scope_provenance --capture
.venv/bin/python -B -m scripts.public_eval.scope_audit --capture
.venv/bin/python -B -m scripts.public_eval.scope_losses --capture
.venv/bin/python -B -m scripts.public_eval.scope_report
git diff --exit-code -- docs/studio/field-validation
~~~

快照中的计时保留首次结果。不同硬件、模型输出或站点版本的材料不能代入这批已签收的结论。公开归档只含来源地址、摘要、数值和分类。
