# 录音转写与出处复听

从 1.20.0 开始，可以在本机把录音转成带时间的草稿。转写只能用来帮助定位，原始录音仍是核对依据。默认安装继续支持纯文字、字幕、PDF 等工作流。

## 准备

在仓库根目录操作。示例使用 Python 3.12、CPU 和本机地址。请先阅读文末的模型来源，在有权处理录音的设备使用。Windows 将下文的 `.venv/bin/` 换成 `.venv\Scripts\`。

```bash
uv sync --frozen --inexact --extra speech --python 3.12
.venv/bin/meeting-agent studio-speech-setup runtime/speech --fetch
.venv/bin/meeting-agent studio-speech-setup runtime/speech
.venv/bin/meeting-agent studio --offline --speech-dir runtime/speech --data-dir runtime/studio
```

第一步安装可选依赖，第二步从固定公开源获取约 229 MiB 的 SenseVoiceSmall 文件。第三步只复核字节数与 SHA-256。已有文件不匹配会停止，不会覆盖。封闭网络可把准备好的 `runtime/speech/sense` 目录复制到目标机后离线验证。若已启动服务，请保留原端口、数据目录和其他本机参数，避免两个服务共用数据库。

英文为主时，可另取约 631 MiB 的 [NVIDIA Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2)。启用后重新启动服务，在语言列表选择“英语 · Parakeet”。可以只安装这一款。

```bash
.venv/bin/meeting-agent studio-speech-setup runtime/speech --parakeet --fetch
```

## 从试听到校正

[手机上选择录音](images/audio-picker.png) · [校正时复听上下文](images/audio-review.png)。两张截图均为合成界面测试。

1. 打开本机工作台，点“导入会议 → 录音转写”。先试听并确认授权。选择录音不会启动转写。点击“开始本机转写”后按批处理。暂停保留已完成部分，留在当前对话框可继续，本机进程可能仍在处理上一批。更换语言、文件或离开转写页会放弃未完成的进度。
2. 转写结束后可下载带时间的 JSON 草稿。可以与其他材料按序合并。点击预览，检查文字、时间、日期和项目。只在确认导入后写入会议库。下载的草稿含完整原文，应按会议材料保管。
3. 打开“逐字稿”，点时间定位，再点“校正发言”。可复听本段或多听前后各三秒，保存后保留初始文字与校正记录。姓名、数量、否定和“我来做”需优先核对。引号、冒号或类似人名的声音不会自动成为说话人标签。
4. 展开时间轴下的转写说明，可跳到至少 5 秒没有对应文字的空档。这里可能是停顿、多人抢话或识别遗漏。录音尾部还可能有散会后的交流。请在发布前核实这些内容。切换会议或刷新后，需重新关联本地文件。单纯关联播放不会上传。
5. 在纪要中按出处回看，按需导出 VTT 或文字。自动识别不会创建任务，不会凭声音认人。共享或启用其他在线服务前，请另行检查允许披露的内容。

| 路径 | 适用输入 | 约束 |
| --- | --- | --- |
| 浏览器按段读取 | 16 kHz 单声道 PCM16 WAV | 常规 RIFF、头部 64 KiB 内有数据区，最长 3 小时 |
| 浏览器解码 | 浏览器可播放的音频，常见有 MP3、WAV、M4A、FLAC | 最多 60 分钟、128 MiB、8 声道，浏览器需能报告时长，解码占内存 |
| 命令行分块 | WAV、FLAC、MP3、OGG、AIFF 等本地文件 | 最多 3 小时、2 GiB、8 声道，8–96 kHz，实际编解码支持取决于 libsndfile |

文字上限仍适用，每次导入最多 12 份，合计 850 KB、1 万段、50 万字。时长上限不保证任意语速下都能整场合入。超出文字预算时可按议题拆成多份。转换前后不会修改原录音。

```bash
.venv/bin/meeting-agent studio-transcribe meeting.wav --speech-dir runtime/speech --mode auto -o new-draft.json
.venv/bin/meeting-agent studio-import new-draft.json --title "评审会议"
```

第一条只新建草稿，已有同名文件会拒绝写入。第二条发送文字给本机工作台进行预览。检查后可从网页导入 JSON，或在同一条预览命令末尾增加 `--commit`。模式还包括 `zh`、`zh_raw`、`en`、`en_plus`。口述数字较多时可对照 `zh_raw`，它不自动加标点，会影响断句和后续信息抽取。

## 选择会议范围

完整会议包含报号、调试、休息与会后交流。5 场中文整场回放的首场在最后一条人工标注十秒之后还有 3 段自动转写。标注可能不完整，因此不能靠长停顿自动删除后文。

[手机端选段示例](images/recording-range.png)以模拟文字演示。完成本机转写或导入 `studio-transcribe` 生成的 JSON 后，点文件旁的“选择范围”。可搜索或跳到长空档之后。点“从这段起”和“到这段止”，检查保留数再应用。下载草稿和确认导入都只包含所选文字。返回编辑时，如仍保留当前输入，可以恢复本稿原有的范围。已经导入或下载的选段不能凭空找回被排除的文字，需要另行保存完整原稿。

选段控制的是进入文字处理流程的材料。第一次点击开始转写时仍会在本机识别整份声音。若部分声音不能交给本机服务，应在选择文件前先用可信编辑器去除。与特定发言绑定的时间不会从零重新计算，播放完整本地文件时仍可回听邻近声音。

## 一次标注多段发言

点击逐字稿中尚未标注的发言人，选择“同时标注其他段”。在同一份来源中搜索，按距离查看其他未标注的句子。关联录音后可逐句试听。确认姓名或代号，勾选需要一起标注的段落，检查预览后保存。每次最多 50 条。同一段里混有多人时，应先核对文字，不确定时先留空。

“版本记录”可以撤销整组姓名，保留文字校正和任务。之后如有任何一段的姓名另行调整，改为逐条核对，避免整组撤销覆盖后续编辑。[手机端演示](images/multiple-speakers.png)使用合成文字。[为什么保留手动选择](field-validation/speaker-plan.md)记录了对真实公开录音的验证，相关模型只存在于离线实验。

## 数据边界

浏览器只向当前回环地址提交单声道采样。转写接口不收容器、远程 URL 或源文件名，也不连接云端模型。每批经独立进程处理，结束后释放。工作台不把原音写入应用数据库。用户主动保存的 JSON、已导入的文件名、文字、改动记录和时间需要妥善保管。程序无法控制操作系统交换区、浏览器缓存或独立部署的反向代理。服务只开放一个本机转写槽位。遇到占用、超时、内存不足或文件变化会报错，不会替换成在线服务。

- [SenseVoiceSmall](https://github.com/FunAudioLLM/SenseVoice) 由 Alibaba / FunAudioLLM 发布，采用 [sherpa-onnx 的 int8 转换版](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tree/2365baeacb507f821a0c8120fcee3d484dba7a07)。请查阅 [FunASR 模型许可](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)并保留模型名及原作者署名。
- [Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) 由 NVIDIA 训练，采用 [sherpa-onnx 的 int8 转换版](https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/tree/c71fb9dd741f3f98f5149db796c59affd29341f3)，见 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。
- 仅对照试验使用 [Silero VAD](https://github.com/snakers4/silero-vad)，由 Silero Team 发布，MIT。模型均未打包或再次分发。权重清单及摘要见[模型配置](../../src/meeting_agent/studio/speech_models.py)。


## 1.20.0 试验记录

[预先固定的方案](field-validation/speech-plan.md) · [配对结果和所有开发试验](field-validation/speech-onset.json) · [整场增补](field-validation/speech-long-plan.md)

已固定 95 个录音开头，另取其中 12 场的完整信号。这里先报告 38 份开头，包含 21 份开发和 17 份留出。中文来自 AISHELL-4 的多人会议场景，英文来自 ICSI 自然科研会议。每段从零秒取到 90 秒内最后一个完整的人工标注边界。参与人可能跨场重复。英文资料有些也用于早期文字评测。这些数字不能相加成新增独立用户或会议数。

| 留出样本和识别方式 | 同一模型每 15 秒硬切 | 产品切段 | 各场改善 / 持平 / 退步 | 产品回听中位数 | 未覆盖人工发言时间 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 中文 8 场，自动 | 19.22% | 19.14% | 3 / 1 / 4 | 4.22 秒 | 0.50% |
| 中文 8 场，指定普通话 | 19.34% | 19.06% | 6 / 0 / 2 | 4.35 秒 | 0.52% |
| 中文 8 场，口述模式 | 13.74% | 13.18% | 5 / 2 / 1 | 3.96 秒 | 0.52% |
| 英文 9 场，自动 | 54.57% | 53.76% | 5 / 0 / 4 | 2.19 秒 | 21.85% |
| 英文 9 场，指定英语 | 54.62% | 53.55% | 5 / 2 / 2 | 2.28 秒 | 21.55% |
| 英文 9 场，Parakeet | 47.36% | 45.63% | 6 / 1 / 2 | 2.36 秒 | 15.62% |

中文为 2,503 个参考字符的 CER，英文为 1,970 个参考词的 WER。单独对齐每份后累加替换、插入和删除。重叠发言按开始时间和轨道排序，单路文字无法无损表达同时发生的谈话。覆盖仅表示有字片段能触及这段声音。留出英文一秒以内的 123 条发言中，自动模式完全未触及 19 条，Parakeet 为 22 条。识别词数增加的同时，短应答仍可能丢失。

### 为什么保留目前的流程

1. **只让音量决定切在哪里。** 最初按默认 Silero 检测逐段转写。中文开发集字错率 56.98%，有 53.08% 的人工发言时间没有被回听片段覆盖。单纯前后延长改善到 53.53% 字错率。再放宽门槛、合并短句仍达 39.99%。改成在 12 至 22 秒间寻找安静点，保留两侧声音。指定中文的开发集字错率为 18.14%。改用单个声道或大幅放大虽对个别样本有帮助，容易受设备和失真影响，保留等权混音。
2. **识别和回听需要不同长度。** 自动模式中文开发集的识别窗口中位数为 17.57 秒。按词元近似时间拆成短句，前后留 380 和 620 毫秒，中位数缩至 2.82 秒，未覆盖发言为 4.75%。调整为 620 和 900 毫秒后，中位数 2.97 秒，未覆盖降到 1.49%。两轮 CER 均为 18.01%。时间缺失或无法还原整句时保留完整窗口。回听时间为片段长度，未进行用户耗时实验。
3. **兼顾不同识别器。** 英文专用模型在开发集由 12 至 22 秒改成 7 至 13 秒后，WER 从 38.91% 降到 36.29%。继续缩短会退步。按语音检测再合并虽达 35.15%，识别前就完全漏掉 12 条短应答。选用较短的连续窗口，另测最终回听片段。通用模型仍用较长窗口。
4. **不把写法差异夸成听写改进。** 中文开头报号较多。逐位等价后，自动和口述模式的留出错误数分别为 334 和 330，远比原始 479 和 330 接近。保留标点有助于浏览和后续抽取，未替用户擅自改动数量或日期。
5. **空白不能变成发言。** 固定静音、直流偏置、两档底噪、持续低频声和稀疏脉冲，五种设置共 30 次输入。最初有 7 次产生文字。比较短时能量变化和同一段内的背景值后降到 0 次。这里是合成负例。会议环境的噪声、笑声和场外人声仍可能产生误输出。
6. **一条失败也是回归用例。** 切点搜索按 160 个样本移动。两个中文留出文件的帧数除以 160 余 159，旧版两侧切片偶尔相差一项，首次执行中止。改成严格等长窗口，两种长度各跑 160 个余数，保留原模型和样本重跑。该组已用于接口级修复，不能称完全未见。开发集试验保留修复前的有效统计。没有据此调整声学参数。
7. **先取得确认，再保存。** 真实浏览器回放取第一份中文开发录音的最后 129 秒。两次分批识别生成 12 个片段，逐项检查了长空档、复听、修订、刷新、未创建任务与无浏览器外部请求。暂停续传单独用模拟后端验证。未做身份识别和云端模型评测。

## 如何复现

不下载原始资料也可以运行 `python -m scripts.public_eval.speech_report`，检查分组、参考长度、配对数、增删改、时长与主指标。下面的原音实验另外需要依赖和可用磁盘。按相应语料的许可与署名要求操作，模型和语料只缓存于忽略目录。完整录音额外约 2.1 GiB。如不需要整场验证和录音浏览器回放，可省略 `--full`。

```bash
uv sync --frozen --inexact --extra speech --group speech-eval
model=data/local/studio-next-20261226/speech/models
.venv/bin/meeting-agent studio-speech-setup "$model" --fetch
.venv/bin/meeting-agent studio-speech-setup "$model" --parakeet --fetch
.venv/bin/python -m scripts.public_eval.speech_archive --fetch --activity --full
.venv/bin/python -m scripts.public_eval.speech_trials zh hard-auto hard hard-raw plain --split test
.venv/bin/python -m scripts.public_eval.speech_candidate zh auto zh zh_raw --label checked --split test
.venv/bin/python -m scripts.public_eval.speech_trials en hard-auto hard hard-parakeet plain --split test
.venv/bin/python -m scripts.public_eval.speech_candidate en auto en en_plus --label checked --split test
.venv/bin/python -m scripts.public_eval.speech_candidate zh auto zh zh_raw en en_plus --noise
.venv/bin/python -m scripts.public_eval.speech_long zh hard auto zh_raw
.venv/bin/python -m scripts.public_eval.speech_long en hard auto en_plus
node scripts/studio_browser.mjs --public-audio
```

把 `--split test` 改为 `--split dev` 可用同一生产实现重跑开发集，英文另有 `external` 和 `train` 两个分区。短片记录用排他创建保留首次结果。再次跑候选时更换 `--label`。原始 JSON 中的毫秒数受硬件、并发和模型初始化影响，不用于宣称端到端速度。浏览器测试还需按根目录说明安装 Playwright。
