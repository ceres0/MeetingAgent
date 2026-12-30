# 第十批 · 从公开数字到独立复核

[实测结果](round-study.md) · [预先约定的取舍](field-validation/round-candidate.md) · [来源核对](field-validation/round-source-qa.md) · [试算漏检与误拦](review-lab.html)

## 第一层，只有源码和公开数字

使用本次发布的完整 1.76 源码。源码压缩包也可以复算下面的项目。首次安装需要本地缓存或软件源。计算时不下载模型，不需要会议正文、密钥或 GPU。训练用 NumPy 由 `speech-eval` 依赖组提供，日常工作台的树模型推断只用 Python 标准库。

~~~bash
set -eu
uv sync --frozen --extra codex --extra speech --group speech-eval
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for part in boundaries formats headings fit regression report comparison queue aliases provenance slices stability uncertainty overlap agreement losses cost
do
  .venv/bin/python -B -m "scripts.public_eval.round_$part"
done
.venv/bin/python -B -m scripts.public_eval.choice_lab
.venv/bin/python -B -m scripts.public_eval.field_scorecard
.venv/bin/python -B -m pytest -q tests/studio/test_round*.py tests/studio/test_claim_{limits,resolution}.py
~~~

| 检查 | 可确认的内容 | 不能确认的内容 |
| --- | --- | --- |
| `boundaries` | 160 组发布日与地址、1,054 次发言的位置、长度、数量、分组和筛除原因能互相对上 | 网页上每个名字代表了哪个自然人、原话和剪辑是否完整 |
| `headings` | 775 个续段的长度、结尾标记和强调标记，两个扩展排除范围的敏感性 | 信号是事后确定的，加粗或问句不证明是标题 |
| `formats` | 原始 320 份首答中格式失败、空答、可判读的分布和词元消耗。按发言数和人数另列可用范围 | 格式通过不保证事实正确。能回看来源也不代表问题已回答 |
| `fit` | 展开稀疏特征后校验数值表摘要，复算整批留出、按组五折、两套权重、三个误拦额度和逐项选择 | 是否有判错的标签、每一处特征是否忠实于原始文本 |
| `regression`、`report` | 比对版本绑定和服务收据。复算九批及后六批的单条子集、两位 AI 的选择、发布和交付结果 | 每次历史调用的原始回复、实际使用场景中的风险率 |
| `comparison`、`queue` | 原顺序、引用数、分层随机和统一分数排序的同量对照。复算按窗口及按系列重抽的区间 | 所有可选固定策略中谁最好、下一次盲测的收益 |
| `aliases`、`agreement` | 换代号后产品动作或同一读者判定改变了多少。无法无损还原的情况不算 | 换名试验不能代替另一位独立读者 |
| `cost` | 每种策略在每个顺序位置出现的次数，原始计时及逐个请求的配对差 | 不含生成或网络，不能推算生产端 SLA |
| `losses` | 主读误拦及恢复条数是否符合各个版本最先命中的核对步骤 | 不能把最先命中的检查视为唯一可能的错误 |
| `provenance`、`slices` | 复制与改述，发言标签数，站点，数字，年代，篇幅和去掉最大系列的诊断 | 这些组互有交叠，不能把结果相加 |
| `stability`、`uncertainty`、`overlap` | 逐个移除系列、同一陈述共用标签的分歧界限、256 次按来源避开直接重合的选取 | 不能据此消除共同误判、选择偏差或推断所有内部工作会议 |

交付选择只有原登记的三档和上版，`旧版严格`、`同分固定 2.0` 等属于对照。查看[试算页](review-lab.html)时，试着将漏检代价改成 5 倍，再选“主体与隐含因果”。每条重点风险此时相当于 10 条误拦，其余风险仍为 5 倍。只有符合所选预算的备选才参与页顶推荐。实际发布还要检查双读、子类、正式与历史请求等条件，不能靠修改试算页放行。

页底可以选定同一种对照，横看四批的差别。例如把对照设为固定 2.0，恢复原始预算和等权代价，每批左侧为当批自主完整方案，右侧为同一评分器设统一分界。第七批少漏 8 条、多拦 1 条，第八批少漏 1 条、多拦 3 条，第九批多漏 1 条、多拦 1 条。三批均没有双方同时符合误拦上限的比较。改变判读范围、预算、代价或关注项后，四行会同时更新。每一行都能点回原来的批次。要看撤下量相等时的结果，改用对应研究里的排序对照。

## 第二层，允许查看原始证据的独立读者

[离线判读页](exchange-reader.html)内置练习，无需启动模型。正式复核需在有授权的本地环境准备原文和原答。每名读者只领自己的文件，使用[判读说明](field-validation/exchange-reading.md)及[主要错误细分](field-validation/cross-subtypes.md)。先看原引用，原文中没有被引用的发言只可用来理解指代，不能证明另一项事实。不能用其他读者或产品动作纠正首票。少写一句和写错一句分开处理。

~~~bash
.venv/bin/python -B -m scripts.public_eval.round_human
.venv/bin/python -B -m scripts.public_eval.round_human --ratings first.json second.json
.venv/bin/python -B -m scripts.public_eval.round_human --ratings first.json second.json --adjudication third.json
~~~

第一步导出两份独立随机顺序的问题，每份都有隐藏复读。第二步汇总双方完成的表单并生成分歧材料。遇到不能一致的判定再请第三人阅读分歧和少量对照，最后使用第三行。三步都加 `--audit` 即为较小的诊断抽查，包含动作变化、明确的主持或媒体标签窗口及若干分歧和同判。诊断抽查偏向困难项目，不能替代全量评测。文件一致性检查无法证明审阅者的真实身份。本轮没有收集到独立人工裁决。

## 第三层，在原始环境重放生成与业务服务

只适用于持有相同原始材料及本地模型的环境。先按[上批复现说明](scope-replay.md)准备前九批所需缓存。使用[生成前快照](https://github.com/ceres0/MeetingAgent/commit/2405f136f1b179df931ecd85c2cdb5de6dca9545)，在已有的原始网页缓存上运行 `round_panels --fetch` 会核对已固定的采集记录。无缓存时仅在来源允许访问的情况下才可读取[原登记网址](field-validation/round-panels.json)。内容变动、授权限制或网站拒绝可能使该步骤无法重现。不得换页后沿用旧票。

设置 `modelpy` 为含 MLX、tokenizers 和项目依赖的本机 Python，`reader_dir` 为[复读器目录](field-validation/exchange-readers.json)的上层目录。模型文件及词元配置必须与原始指纹一致。生成和复读只使用本机缓存。

~~~bash
set -eu
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
.venv/bin/python -B -m scripts.public_eval.round_panels --fetch
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.round_inputs "$reader_dir"
.venv/bin/python -B -m scripts.public_eval.round_boundaries --capture
.venv/bin/python -B -m scripts.public_eval.round_features
for size in small large
do
  PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.round_wire --generate "$size"
done
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.round_wire --reader "$reader_dir"
PYTHONPATH=src "$modelpy" -B -m scripts.public_eval.round_rotation --reader "$reader_dir"
~~~

单次首答的内容、顺序或分词若不同，原来的判读不能复用。另做新研究时，需在任何判读结果或业务动作揭示前，使用 `round_wire --display` 导出打乱的卡片并通过 `round_wire --seal` 提交主读判定。复查已发布的旧实验直接使用已封存的原票，不重标。

以下在完整的 1.76 Git 仓库中进行，复用同一台机器的生成缓存。需要有下列提交对象。同一输入通过录制网关回放，每次仅取原答，不访问模型服务。不要将本机缓存、姓名、读者评语或原始文件加入公开提交。

~~~bash
set -eu
.venv/bin/python -B -m scripts.public_eval.round_wire --restore
.venv/bin/python -B -m scripts.public_eval.round_formats --capture
.venv/bin/python -B -m scripts.public_eval.round_headings --capture
.venv/bin/python -B -m scripts.public_eval.round_wire --secondary
.venv/bin/python -B -m scripts.public_eval.round_rotation --seal
.venv/bin/python -B -m scripts.public_eval.round_service --controls
root="$(mktemp -d)"
first=74f2b9bc6f9498035c90c1ad5027a4deee934bc2
last=7f46a22a6e2437b7b165d2812ba8b04bac41b73e
study=2405f136f1b179df931ecd85c2cdb5de6dca9545
for v in "$first" "$last" "$study"
do
  mkdir "$root/$v"
  git archive "$v" src | tar -x -C "$root/$v"
  PYTHONPATH="$root/$v/src" .venv/bin/python -B -m scripts.public_eval.round_service
  if [ "$v" != "$first" ]
  then
    PYTHONPATH="$root/$v/src" .venv/bin/python -B -m scripts.public_eval.round_aliases --capture
    PYTHONPATH="$root/$v/src" .venv/bin/python -B -m scripts.public_eval.round_losses --capture
  fi
done
PYTHONPATH="$root/$study/src" .venv/bin/python -B -m scripts.public_eval.round_queue --capture
PYTHONPATH="$root/$study/src" .venv/bin/python -B -m scripts.public_eval.round_regression --capture
picked="$(.venv/bin/python -B -c 'from scripts.public_eval.round_report import load, OUT; print(load(OUT)["selected"])')"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.round_regression --shipping "$picked"
PYTHONPATH=src .venv/bin/python -B -m scripts.public_eval.round_service
.venv/bin/python -B -m scripts.public_eval.round_provenance --capture
.venv/bin/python -B -m scripts.public_eval.round_overlap --register
.venv/bin/python -B -m scripts.public_eval.round_report
git diff --exit-code -- docs/studio/field-validation
~~~

另有[同机交替计时](field-validation/round-cost.md)。在保留发布版收据的独立工作副本中，先把原始计时及汇总留存在工作副本外。执行 `python -m scripts.public_eval.round_cost --measure` 可产生另一组计时。脚本不覆盖已有计时。重新测量会改变时间数据，不能用其替换首轮结果。

重放保留首次运行计时，用于检查已有数字和行为是否一致。它不能保证其他配置和机器的实际速度。
