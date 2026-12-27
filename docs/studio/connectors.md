# 平台接入与模拟导入

接入点接收已获授权的转写，不接收会议密码、登录态或待抓取的 URL。平台适配器只负责把平台数据转换为来源事件。工作台执行格式校验、确认导入、存储和后续分析。导入本身没有模型调用和任务执行权限。

## 从样例跑通

保持一个测试实例运行。使用全新目录便于核对第一次导入和重复导入。

```bash
uv run --frozen meeting-agent studio --offline --port 8738 --data-dir runtime/adapter-demo
```

另开终端运行以下命令。第一条只预览，第二条保存。重复执行第二条会返回相同会议 ID 且 `created` 为 false。

```bash
uv run --frozen meeting-agent studio-import data/examples/studio-sample.json --provider simulation --external-id weekly-001 --port 8738
uv run --frozen meeting-agent studio-import data/examples/studio-sample.json --provider simulation --external-id weekly-001 --port 8738 --commit
uv run --frozen meeting-agent studio-import data/examples/studio-followup.vtt --provider simulation --external-id weekly-002 --meeting-date 2026-12-26 --timezone Asia/Shanghai --port 8738 --commit
```

在浏览器将两场会议归到同一项目，先确认第一场的任务，再查看第二场的进度建议。也可用 `--project-id` 在导入时指定已有项目。传入多个文件会按参数顺序合并，要求文件属于同一场会。启用鉴权时，命令从进程环境变量 `MEETING_STUDIO_TOKEN` 读取工作区访问密钥。它与模型密钥用途不同。

## 标准事件

每份文件使用 `{name, format, content}`。格式为 `text`、`json`、`srt`、`vtt`、`html` 或 `pdf_text`，MD 走 `text`。JSON 文件的 content 是序列化一次的字符串，支持下面两种互斥形式。

- [按发言组织](../../data/examples/studio-sample.json)的 `turns` 数组。每条包含字符串 `text`，可选 `speaker`、`timestamp_start`、`timestamp_end`、`topic`。时间为从本段录音起点算起的秒数。未提供的值不补零。
- 已有 `transcript` 原文和可选的 `segments` 数组。每条必须有 `char_start` 和 `char_end`，以 Unicode 码点为单位，从 0 开始，含首不含尾，按位置升序且互不重叠。不能直接用 JS 字符串的 UTF-16 下标。没有标注的原文区间仍然可读。

日期使用 `YYYY-MM-DD`，时区使用 IANA 标识。标题、日期和时区允许随 JSON 提供，顶层非空值优先。合并时遇到互相矛盾的内嵌日期或时区，需要明确指定。SRT、VTT 的显示文本会移除字幕样式并合并同一字幕块的多行。保留的是规范化转写及其时间和字符坐标，原始媒体与字幕文件需自行留存。

## 从公开格式发现的边界

- 标准 JSON 中的 `topic` 可只在每节首段提供，也可按发言重复。它用作原议程并可随 JSON 导出，不是问答证据。参考[三节周会](../../data/examples/studio-chapters.json)。
- 也识别 `meeting_transcripts` 中的 `speaker/content`，`context` 与 `speaker` 两个等长数组，含完整 `text` 及秒级 `segments` 的常见 ASR 文件，以及含 `id/uid/transcript/summary` 四个字段的单条议题。每份 JSON 只接收一个对象。多条 JSONL 应先按会议身份整理，不要把整批不同会议拼成一份。
- 成对发言人数组里的数字按匿名标签处理。数组数量不一致、同一文件出现两份相互冲突的正文、完整正文与定时分段去除空白后不一致都会拒绝。跳过空白发言时，预览显示原来的数组行号。不能把空白以外的数据错误当空行吞掉。
- 参考摘要、标注问题、关键词、人工高亮及测评分段均不导入。导入后仍用标准转写与发言位置生成证据。
- 文本聊天行如 `10:30:15 <speaker> message` 的时间是会议时钟，不直接当作音视频秒数。已发布任务不会被文字命令修改。

## HTTP 两步协议

以下示例只访问本机。若设置了 `AGENT_API_TOKENS`，在两次请求中都要带 `X-API-Key`。

```python
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx

source = Path("data/examples/studio-sample.json")
event = {
    "origin": {"provider": "simulation", "external_id": "weekly-001", "revision": "1"},
    "parts": [{"name": source.name, "format": "json", "content": source.read_text(encoding="utf-8")}],
}
key = os.environ.get("MEETING_STUDIO_TOKEN")
headers = {"X-API-Key": key} if key else {}
with httpx.Client(base_url="http://127.0.0.1:8738/v1/studio/", headers=headers, trust_env=False) as client:
    preview = client.post("imports/preview", json=event).raise_for_status().json()
    print(preview["segment_count"], preview["timed"], preview["duplicate_id"])
    # 仅适用于此处预先核准的合成事件。交互型产品应先展示预览。
    request = dict(event, preview_hash=preview["preview_hash"], idempotency_key=uuid4().hex)
    result = client.post("imports", json=request).raise_for_status().json()
    print(json.dumps(result))
```

### 幂等与错误处理

| 情况 | 行为 |
| --- | --- |
| 预览或确认 | 预览无副作用。提交时重新解析并校验哈希，来源、项目、内容和分段随同会议在同一 SQLite 事务保存。 |
| 同一工作区、相同来源版本、内容一致 | 返回先前会议。未指定平台来源时用规范化会议、项目和分段边界去重。 |
| 同一来源版本的内容或目标项目变了 | 返回 409 `import_conflict`。确认平台确实产生新稿后使用新的 `revision`，将保存为新会议，旧任务不会迁移或覆盖。 |
| 文件被改过或预览过期 | 返回 409 `stale_preview`。重新展示新的预览。 |
| 日期、时区、字符坐标或字幕错误 | 422。字幕错误可使用 `part` 和 `cue` 定位，不在错误中回显全文。 |
| 响应中断 | 对相同事件沿用稳定的来源和请求键，先查预览中的 `duplicate_id`。不要在未知外部交付状态下重发飞书任务。 |

## 为未来平台预留的职责

1. 授权层核对租户、可读取的会议、参会者通知与数据使用范围。现阶段用本地导出文件代替这一步。
2. 适配层把平台租户与会议实例拼入稳定的 `external_id`，把平台版本或事件序列填入 `revision`。不得直接使用系列 ID 代替某一次会议。不同租户应分工作区。
3. 下载与回调校验在平台代理执行。工作台不会因为收到一个链接就发起任意网络请求。首个可用适配器可从[数据类型和解析函数](../../src/meeting_agent/studio/sources.py)及[本地客户端](../../src/meeting_agent/studio/operations.py)扩展。
4. 已授权的来源只能创建会议。模型调用、任务创建与外部交付分别有自己的确认步骤。平台来源标记属于接入方的声明，不是腾讯会议或飞书已签名的身份凭证。

完整字段见 [OpenAPI](../openapi.json)。自动测试覆盖单事件重放、并发重放、版本冲突、跨工作区拒绝、错误字幕、项目归属和服务重启。

## Markdown 独立发言标题

普通文本预览可能返回 `speaker_hints`，其中 `part` 为从 1 开始的文件顺序。选择结构化分段时将对应 `parts[i].format` 设为 `speaker_md`，`content` 仍是原稿，重新获取预览哈希后确认。标题式转写与普通文本是两种来源身份。命令行 `--markdown-speakers` 适用于本次指定的 TXT 和 MD，多个文件要分别符合该格式。默认不改动普通文本。

返回文档中 `source_line` 对应文件内原文行号。`heading_line` 对应发言标题行，未归属时为空。决议栏目另有 `decision_line`。本机可在 `source_context` 中查看标题、旁注与代码，位置用 Unicode 字符在合并后的全文中从 0 开始计，结束位置不含在内。连接器不应把这份本机上下文直接用于外部消息或模型输入。需要遮盖的请走发送预览或导出路径。参看[示例与边界](heading-sources.md)。

## Word 文件接入

使用 `meeting-agent studio-import 纪要.docx` 先看提取计数，核对后加 `--commit`。时间标题可加 `--word-timed`，含链接且过短的材料默认停止，明确只需短文时可加 `--word-allow-short`。命令行在调用端提取，摘要不会打印原文与文件名。

浏览器和连接器使用 `POST /v1/studio/imports/word`，原始二进制请求头 `Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document`。沿用工作区和同源限制，正文仅随响应返回。将以下结构序列化为字符串放进 `parts[i].content`，把 `format` 设为 `word_text`。先请求预览，展示提取警告、段落与格号，再提交预览哈希和幂等键。没有外链访问，归一化数据也不能携带 URL 获取指令。

```json
{
  "blocks": [
    {"paragraph": 1, "text": "发布评审"},
    {"table": 1, "row": 1, "cells": ["提问", "答复"]},
    {"table": 1, "row": 2, "cells": ["何时开放报名？", "周四，先对内部测试组开放。"]}
  ],
  "warnings": [],
  "merged_tables": [],
  "timed_headings": false
}
```

段号、表号和行号从 1 开始。段号按正文顶层段落递增，表内段落放在原格。空格保留单元格索引，全空白行可以跳过。接口校验顺序、范围和数据类型。表头关系和出处由服务按收到的正文推导，无法鉴定外部提交的文字是否和原文件一致。警告 `short_link` 表明正文很短且含链接，交互接入方应提醒用户核对。转换接口返回的 `timed_headings` 默认关闭。按段首时间识别失败返回 `word_headings`，建议保留文字。

文件上限 8 MB，普通 JSON 请求仍限 1 MB，所有输入内容 850 KB，最多 1 万个非空位置。每行最多 64 格。每个服务进程最多两个 DOCX 转换进程，每次限 9 秒，约 384 MiB 驻留内存监测。只读 ZIP 内固定文件，拒绝宏、重复路径、加密或不支持的压缩方式。最多 512 个部件，声明展开量合计限 64 MB。转换入口不会把文件保存到磁盘。子进程没有应用环境变量，定时内存采样仍有窗口，多人部署还应做操作系统级隔离。[验证与已知边界](word.md)。

## Word 段落问答的确认和修订

1.34 起，转换结果中的段落可带 `role`，取值为 `heading` 或 `list`，仅表示样式。若返回 `candidates`，每个元素中的 `prompt` 指问题段号，`first` 和 `last` 是答复首尾段号。默认不采用。核对后在 `word_text` 正文包的 `selected` 里传入有序且不重复的问题段号。服务会按正文样式重新计算范围，拒绝不属于候选的编号、越界数据和同时启用的 `timed_headings`。来源真实与否由提交方负责。

命令行预览给出 `candidates` 和 `grouped` 计数。确认整份资料适合时可用 `--word-questions` 采用全部建议，要逐项控制时请用网页或 API。单独提交 `--commit` 才会保存。

保存后向 `POST /v1/studio/meetings/{mid}/corrections` 提交已有版本字段、幂等键、`kind=word_section`、`target` 为该组第一个提问引用 ID、`value=off` 或 `on`。仅适用于经选择的段落分组，不能用来改变表头映射。响应和其他校正一样给出修订号，过期请求需重新读取。文档中 `word_pairs` 为有效分组，`inactive_word_pairs` 保存停用的段落配对。Markdown 导出传入 `include_word_pairs=true` 才会附上有效组。详见[段落问答](forum.md)。

## PDF 文件接入

本机命令行可直接给出 PDF 路径。该路径仅供本机命令读取，工作台 API 不接受文件路径。

```bash
uv run --frozen meeting-agent studio-import meeting.pdf --port 8738
uv run --frozen meeting-agent studio-import meeting.pdf --port 8738 --commit
```

默认只显示计数和分页警告。可指定 `--pdf-lines`、`--pdf-keep-margins` 和 `--pdf-skip-blank`。最后一个选项表示使用者已确认可以跳过缺少正文的页。命令行先在本机提取再联络工作台，网页将文件交给当前服务器提取。两种路径都不保存 PDF 二进制文件。

第三方连接器可以把一份 PDF 的字节作为 `application/pdf` 发送至 `POST /v1/studio/imports/pdf`。沿用源站和工作区限制。返回 `pages` 字符串数组以及 `empty_pages`、`uncertain_pages`。显示文字供用户核对。随后把以下对象序列化为 `parts[i].content`，格式设为 `pdf_text`，按原协议预览并确认。

```json
{"pages":["林悦：本期用户调研的参与人数","增加了20%。"],"layout":"paragraphs","keep_margins":false,"accept_empty":false,"edited_pages":[]}
```

`layout` 可选 `lines`。改过的页面用从 1 开始的页码标在 `edited_pages` 中。服务器依据有序文字重新计算页码区间，不能由客户端指定任意引用坐标。预览会传回每个来源的页码映射、略过行数和角色估计数。相同文字的分页发生变化，或改动了导入前编辑记录，需要重新预览。系统不证明原件真伪。

转换错误用 `pdf_no_text`、`pdf_locked`、`pdf_pages`、`pdf_budget`、`pdf_timeout` 等代码区分，返回值不附加解析器错误原文。普通 API 的 1 MB 限制未放宽。PDF 二进制入口上限 8 MB，单服务进程最多两个并发解析。解析器经标准输入读取，隔离应用环境、禁用字节码缓存，使用 [pypdf 的解码限制](https://pypdf.readthedocs.io/en/stable/user/security.html)、16 秒超时和约 512 MiB 的驻留内存监测。Linux 另设地址空间上限。监测为定时采样，不能代替操作系统级隔离，尤其是共享服务部署。

## Scribe 会议记录

采用 `format: "html"` 和 UTF-8 静态正文。识别以 `main#meeting` 或旧式 `div.meeting` 标注的单一会议区域、会议段落类名与 `cite` 标签。议程标题可用于章节导航。忽略会外导航、页脚、文末重复汇总和脚本。不接受远程 URL、会议密码或通用网页作为指令。命令行同样支持 .html 和 .htm。

若相邻的 Trackbot 创建回执与本次分工文字一致，行动的 `source_record` 给出文件中记载的编号、姓名、登记期限、状态与引用。它不代表实时查询。客户端应将其排除在默认批量创建之外，明确核对后才能自行另建本地跟进。状态可能是 created、error、closed、reopened 或 ambiguous。任务预览也会按原文再次计算对应信息。登记期限不替代本地任务的 `due_date`。可复用这个来源层支持其他会议系统，但不要把不同项目的相同编号当作同一事项。

## 可选本机录音接口

`GET /v1/studio/library` 返回的 `speech` 为空时表示未开启。启用时包含支持的 `modes`、`sample_rate`、`seconds` 和模型署名。请先说明会把采样交给本机进程，在使用者确认后再处理。工作台不会后台启动转写或替换成云端服务。

- `POST /v1/studio/imports/audio?mode=auto&more=true` 接收 `application/vnd.meetingstudio.pcm16`，即 16 kHz 单声道、有符号小端 PCM16 原始字节，不能带 WAV 头。最多 96 秒或 3,072,000 字节。沿用工作区和源站校验，不写会议库。
- 若还有下一批，置 `more=true` 并发送完整 96 秒。服务只处理切点已确定的部分，响应中的 `duration` 表示已消费秒数。客户端只前进 `round(duration * 16000)` 个采样，未消费的部分连同下一批一起发送。最后一批置 `more=false`，可短于 96 秒。按累计已消费采样换算每条时间，不能按请求次数乘 96。
- 模式包括 `auto`、`zh`、`zh_raw`、`en` 与另启模型的 `en_plus`。错误码包含 `speech_disabled`、`speech_mode`、`speech_pcm`、`speech_budget`、`speech_timeout` 和 `speech_busy`。单进程同时处理一批。中断后请保留上次完成的位置，失败的批次不前进。
- 每批返回下方结构。合并时保持单调且互不重叠，允许静音批次的 `cues` 为空。全部为空时不提交。把合并结果序列化至 `parts[i].content`，`format` 设为 `json`。文件标记仅描述格式，不是录音真实性证明。始终按原有预览和确认协议提交。

```json
{"studio_audio":"v1","mode":"auto","duration":4.25,"cues":[{"start":0.3,"end":3.8,"text":"这是一段合成转写。"}]}
```

原音不放在 JSON、日志或查询字符串内。界面临时关联的文件不能从服务器找回。更多说明见[录音指南](speech.md)。

客户端可在发起文字预览之前先选定起止段。只发送保留的 `cues` 和原 `duration`，可选附带 `selection`。其中 `start` 为首句的原起点或零，`end` 为末句的原终点或时长。未选段时省略这一字段。服务端核对边界并绑定预览，不接收待过滤的额外片段。

多场历史记录可以使用[分场预览与确认协议](collections.md#接口和复现)。同一工作区的每次批量确认使用独立请求键。
