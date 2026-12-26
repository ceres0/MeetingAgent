# 复现实测

可以直接阅读[评测报告](real-evaluation.md)和[聚合表](real-validation/paired.json)。日常使用产品、单元测试和 CI 都不需要下载真实语料。公开分支没有私有数据库、外部凭据、整段原文或逐题回答。

## 在完整克隆上复现主表

下列命令使用 macOS / Linux、Git、uv 和 Python 3.13。源码 ZIP 缺少历史提交，不能用来复现旧版本。网络只用于安装依赖和显式执行的下载步骤。

```bash
git clone --branch release/meeting-studio https://github.com/ceres0/MeetingAgent.git
cd MeetingAgent
uv sync --frozen --python 3.13
.venv/bin/python -m scripts.public_eval.bootstrap --fetch --sources qmsum vcsum mot bank opendev debian w3c
.venv/bin/python -m scripts.public_eval.replay --name first
```

程序从本地 Git 对象导出两份冻结的 Python 产品代码，不切换当前分支。核对评测器、来源、分区、标注和代码指纹后，逐条重放并生成 `data/local/studio-real-20261226/runs/firstComparison.json`。加载的会议从不读取业务工作区。除 Python 版本和计时外比较全表。再次运行请换 `--name`，历史记录不被覆盖。只做验证集检查可加 `--dev-only`。

- 首次下载会逐个读取数百个公开页面，间隔至少 2.2 秒。中断后可重跑下载命令，已匹配的文件复用。只读校验时去掉 `--fetch`。来源返回新内容时会停止并指出文件，禁止直接把变更后的数据混进旧报告。没有合规的历史副本时应注明不能精确重放。
- [QMSum](https://github.com/Yale-LILY/QMSum)、[VCSum](https://github.com/hahahawu/VCSum)、[MeetingBank](https://huggingface.co/datasets/huuuyeah/meetingbank)和各会议档案的使用条件以原站为准。原始数据与模型文件不参与再分发。可通过 `STUDIO_DATASETS` 和 `STUDIO_VCSUM` 指向本地已下载的目录。
- 预览和正文对齐是单独的指标。真实单文件 JSON 检查包括 QMSum、MeetingBank 的单个 JSON 对象及 VCSum 的发言数组行。自然问题评测只将说话人、正文和可选日期提供给产品，再由评测器把展示引用投影回原始发言位置。
- 报告按会议或日期分组。用固定随机种子 12262026 重采样 2,000 次，每次携带该组所有题目，报告配对差值分布的 2.5% 和 97.5% 分位数。少于 3 组不报告区间。

## 查看当前版本与本机模型

```bash
.venv/bin/python -m scripts.public_eval.score --run localcheck --splits dev --corpora academic committee mot vcsum
.venv/bin/python -m scripts.public_eval.negative_controls --run localcheck --split dev
.venv/bin/python -m scripts.public_eval.journey --prepare-browser --run apiCheck
npm ci --ignore-scripts
npx playwright install chromium
node scripts/studio_browser.mjs --public-journey
```

浏览器使用新的临时数据库，先跑示例，再在本机加载四份长会议开发资料。真实资料阶段禁用截图，页面拦截非本机请求。不会从凭据文件读取在线模型密钥。此参数不能与在线模式合用。

可选本机重排模型在 Python 3.12、macOS arm64 上验证。以下命令保留默认产品环境。模型下载后才运行，模型权重和分词器都要通过 SHA-256 校验。

```bash
.venv/bin/python -m scripts.public_eval.bootstrap --fetch --sources cross
uv run --frozen --python 3.12 --with-requirements requirements-studio-e5.txt python -m scripts.public_eval.score --run localPair --splits dev --corpora academic committee mot vcsum --cross --workers 1
```

- [多语 MiniLM](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1)约 136 MB，官方修订 `1427fd6`。交叉编码器直接读问题与候选的配对文本，限制 256 tokens。独立实验命令为 `python -m scripts.public_eval.cross_study --run pairedRank --splits train dev`。
- [多语 E5](https://huggingface.co/intfloat/multilingual-e5-small)和[量化 ONNX 文件](https://huggingface.co/Xenova/multilingual-e5-small)属于另一种本机方案。将下载来源换为 `e5`，评测开关换为 `--e5`。实验中的全量向量打分独立于产品的候选重排。
- 如需测试分区，先确定不可更改的代码，再为评测命令指定 `--frozen`，值为 `python -c 'from scripts.public_eval.score import fingerprint;print(fingerprint())'` 的输出。首轮通过[冻结文件](real-validation/freeze.json)指定版本。测试结果用于另一次调优后，原集合只做回归。
- 重建缓存对照时，分别将 [b2d9786](https://github.com/ceres0/MeetingAgent/commit/b2d9786) 和 [ebd2d20](https://github.com/ceres0/MeetingAgent/commit/ebd2d20) 的 `src` 放在 PYTHONPATH 最前，运行 `python -m scripts.public_eval.query_latency --run latencyA`，两个运行目录必须不同。

## 扩展实验与额外真实会议

```bash
.venv/bin/python -m scripts.public_eval.bootstrap --fetch --sources mrda series outofsample
uv run --frozen --with numpy python -m scripts.public_eval.train_boundaries
uv run --frozen --with numpy python -m scripts.public_eval.promises_study --run fit1 --train
.venv/bin/python -m scripts.public_eval.chapters_study --split dev --run chapters1
.venv/bin/python -m scripts.public_eval.promises_study --split dev --run cues1
.venv/bin/python -m scripts.public_eval.progress_study --split dev --run series1
```

- [ICSI 官方贡献包](https://groups.inf.ed.ac.uk/ami/icsi/download/)中包含不同来源的标注。适配器从经过验证的 ZIP 只读手工 Words、Segments 和 DialogueActs。使用 [MRDA](https://www.sri.com/wp-content/uploads/2021/12/the_icsi_meeting_recorder_dialog_act_mrda_corpus.pdf) 的自我承诺标签，不用有限制的自动转写，不展开整份档案。
- 分段模型只用 191 场 VCSum 训练会议，承诺模型只用与 QMSum 训练分区一致的 41 场 ICSI。部署时仅加载小型数值系数。原始模型和分区见[第一轮结果](real-validation/extensions.json)。成对排序和单点排序用 `python -m scripts.public_eval.rank_study --run ranktrial --splits train dev` 在含 NumPy 的环境执行。
- [第二轮冻结文件](real-validation/freeze-next.json)的两个版本对应 [d97e9d3](https://github.com/ceres0/MeetingAgent/commit/d97e9d3) 和 [8c42bc9](https://github.com/ceres0/MeetingAgent/commit/8c42bc9)。分别从两份源代码调用 `python -m scripts.public_eval.speech_review baseline` 与 `python -m scripts.public_eval.speech_review candidate`，之后用 `report` 读取已公布的分类。需要自行复核时以 `prepare` 生成隐藏版本的本地文件。不要将其中的会议内容提交到仓库。
- 本地网关对照的[请求汇总](real-validation/models.json)与预先核验的短片段分开保存。脚本默认不发网络请求。自动清理不能穷尽人名、机构、编号或上下文识别风险，不能用程序替代逐条授权。可在本地重新选择与评阅片段。真实外部调用不能按历史凭据重做，也不保证同一模型再次生成相同文字。

## 离线预览及遮盖检查

先完成主表和扩展语料的只读校验。下列命令让一个没有 HTTP 连接的替身接收生成函数构造的载荷，核对窗口、汇总、发言人标签和正文中可检测的格式。它不验证模型回答质量或全部隐私风险。浏览器的独立替身也没有在线请求能力。

~~~bash
.venv/bin/python -m scripts.public_eval.disclosure_study data/local/studio-real-20261226/runs/disclosure-copy.json
node scripts/studio_disclosure.mjs
~~~

## 1.12 至 1.13 的新增中文来源

~~~bash
.venv/bin/python -m scripts.public_eval.bootstrap --fetch --sources press environment
.venv/bin/python -m scripts.public_eval.dialogue_qa --run forum --split dev
.venv/bin/python -m scripts.public_eval.coverage --run regular --sources dev
.venv/bin/python -m scripts.public_eval.coverage --run careful --sources dev --cautious
.venv/bin/python -m scripts.public_eval.check_report
~~~

固定的 1.11、1.12 和 1.13 产品代码分别为 [edf7eaa](https://github.com/ceres0/MeetingAgent/commit/edf7eaa)、[80a02c1](https://github.com/ceres0/MeetingAgent/commit/80a02c1)、[5fa6eff](https://github.com/ceres0/MeetingAgent/commit/5fa6eff)。新来源须先选定版本指纹，再给 coverage 命令指定 `--sources environment --frozen 版本指纹`。1.13 可加 `--cautious`。上述“版本指纹”使用对应版本下的工作台代码哈希。原始发布会问题和各模式都在本机处理，未将报道发送到外部服务。报告核对命令不需要下载任何语料。

## 从 1.0 升级到当前版

在完整克隆上运行 `.venv/bin/python -m scripts.public_eval.upgrade`。程序用固定的公开基线和本机当前版本，创建一次性工作区，录入两项合成任务及修改记录，再验证修订、审批回执、任务历史、遮盖导出和静态页面。它不会选择已有工作区，不需要任何凭据或真实会议。
