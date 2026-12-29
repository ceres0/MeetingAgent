# 会议行动工作台：使用、配置与边界

更新：2026-10-08（Asia/Shanghai）。本页描述浏览器工作台、项目连续跟进和飞书任务交付的实际接口。飞书尚未配置真实凭据、未完成真实租户联调；本轮离线验证不替代模型效果或远端可用性验证。此页保留原版本行为。新工作台见 [会迹使用指南](studio/guide.md)。

## 本地启动

在仓库根目录使用现有 Python 环境：

```bash
uv sync --frozen
AGENT_DATA_DIR=/tmp/meeting-workbench-demo uv run meeting-agent serve --offline
```

打开 [原工作台](http://127.0.0.1:8000/classic)。`/docs`、`/openapi.json` 和 `/health` 继续保留；前端静态资源由同一个 FastAPI 服务提供，无需单独安装或构建前端。

`--offline` 使用规则模型，禁用云网关和飞书投递，用于检查操作和持久化流程。可粘贴下面的固定句式，填写会议日期 `2026-10-08`、时区 `Asia/Shanghai` 后点击“整理会议”：

```text
主持人：行动：整理测试记录；负责人：小王；截止：2026-10-12。
主持人：行动：更新操作指南；负责人：小李；截止：2026-10-13。
```

使用外部模型需要去掉 `--offline` 和 `--fake`，在本机环境或 `.env` 配置 `HARNESS_PROVIDER=mimo` 及 `MIMO_API_KEY`，或 `HARNESS_PROVIDER=deepseek` 及相应的 `DEEPSEEK_*` 配置。进程环境优先于 `.env`；详细 provider 配置沿用 [运行手册](runbook.md)。工作台分析显式使用严格新路径，目前可用适配器为 fake、MiMo、DeepSeek；Codex/Jev 包装的调用上界不满足这条路径要求。

`--fake` 只替换模型，不会把飞书适配器变成模拟服务。保持飞书变量未配置即可演示本地流程；配置了真实飞书后，用户确认交付仍会真实创建远端任务。自动化离线测试另用模拟 HTTP，见本页末尾。

## 从导入到确认

1. **建立项目。** 项目用于归集连续会议、成员映射和待办。成员名称在项目内唯一；邮箱与飞书 `open_id` 可稍后补充。成员是目录记录，不是登录账号。
2. **导入转写。** 可以粘贴文本，或在浏览器读取 `.txt`、`.md`、`.srt`、`.json`。前三种按原始文本导入；SRT 不会自动转换为结构化时间段。JSON 需有 `transcript`，可携带 `title`、`meeting_date`、`meeting_timezone`、`segments`。修改导入的文本会清除旧 segments，避免偏移不一致。
3. **启动整理。** 导入仅保存原文。点击“整理会议”后，后台作业先执行定向摘要请求，再执行全文行动请求。具体问题通过单独的问答作业处理。
4. **核对证据与行动。** 在会议页查看摘要、问答、原文和行动卡片。原文只读；点击依据定位相应文字。模型仍可能遗漏或误解，结果需要用户核对。
5. **保存修订，再独立批准。** 提案修改会产生新 revision/hash。确认按钮只批准当前已保存且无阻塞项的选中行动；修改本身不创建任务。

浏览器文件上限为 850,000 字节，转写最多 200,000 个 Unicode 字符；服务端另有 1 MB 请求体限制。导入会议可暂不归项目，之后可以关联；同一会议不能同时归属两个项目。日期未知时留空，不能拿导入当天代替会议日期。

已发布的 `needs_review` 或 `awaiting_approval` 提案允许修改标题、负责人、日期、条件状态、选择项及人工确认不同任务。缺负责人的已发布提案会指出阻塞项：补负责人，或取消选择该项，保存新版本后才能批准其余合格项。人工修改保留单独来源与理由，原始引用不会被改成“会议说过新值”。

这不意味着所有 `needs_review` 都可编辑。来源失效、扫描不完整、归并／审核失败而未发布提案时，只能查看失败信息、调整请求或按可重试状态恢复。接口不支持任意新增无关行动。已批准／已执行提案也不能原地重写；后续业务变化通过任务跟进记录。

## 任务跟进与项目连续性

“行动跟进”按项目、会议、任务文字或负责人筛选。支持 `open`（待开始）、`in_progress`、`blocked`、`completed`、`cancelled`。打开任务可调整标题、负责人、日期和状态，并填写变更原因。

后续修改保存为独立的任务进度记录，包含版本、前后内容、操作者、原因和历史；原始批准快照保持不变。更新必须提交当前 `base_version`，其他编辑已发生时返回版本冲突，需要刷新后重新确认。同一幂等键与相同内容重放返回原更新结果。日期更新使用 `YYYY-MM-DD` 或 null；负责人不能清空。

有未满足前置条件的原始任务在工作台显示为阻塞。不能直接将它改成进行中或完成；必须显式确认条件已满足（`fulfilled`）或人工豁免（`waived_by_human`），并记录理由。普通阻塞需要填写阻塞原因。这些后续操作记录人的业务判断，不追溯修改会议决定。

项目页汇集未完成任务、阻塞任务、明确日期已逾期的任务及最近会议。建议议题依次来自阻塞、逾期、其他未完成行动和有明确替代关系的当前决定，供人确认进展；不是模型对所有历史会议自动总结。当前逾期判定使用 UTC 日历日期，未知或无法解析的旧日期不猜测为逾期。

项目决定由人选择来源会议后记录，可显式指定替代哪条既有决定；旧条目保留为 `superseded`。任务之间可记录 `followup` 或 `duplicate` 关系，双方必须属于同一项目。关联不会自动合并、删除、完成任一任务，也不代表已实现自动跨会议指代消解。

## 飞书任务交付

当前适配器使用飞书自建应用的 tenant token 与 Tasks v2。服务端从 `.env` 或进程环境读取以下配置；只在本机填写实际值，不要提交密钥：

```dotenv
FEISHU_APP_ID=
FEISHU_APP_SECRET=
FEISHU_TASKLIST_GUID=
# 可选：写入飞书任务说明的工作台来源链接前缀
MEETING_AGENT_PUBLIC_BASE_URL=
```

`FEISHU_TASKLIST_GUID` 是已经存在的目标飞书任务清单 GUID。应用需要获得任务创建、任务读取所需权限，并具备目标清单及相关用户的访问范围。按飞书开放平台的 [创建任务](https://open.feishu.cn/document/task-v2/task/create)、[获取任务详情](https://open.feishu.cn/document/task-v2/task/get) 和 [获取自建应用 tenant token](https://open.feishu.cn/document/server-docs/authentication-management/access-token/tenant_access_token_internal) 接口要求完成管理员授权与应用配置。应用凭据齐全不等于实际权限、清单访问和成员映射已经可用。

在工作台项目成员中，将任务负责人名称映射到本应用对应的飞书 `open_id`（`ou_...`）。当前按负责人名称精确匹配项目成员，必须唯一；不会仅凭姓名或邮箱去飞书猜人。任务会议必须先归入项目。

`MEETING_AGENT_PUBLIC_BASE_URL` 可留空。填写时只接受不带凭据、查询参数或片段的 HTTP(S) 地址，用于生成来源会议链接；它不会发布服务，也不会绕过工作区鉴权。其他人能否打开链接取决于实际部署地址和访问权限。

交付流程是：

1. 选择已确认、未完成且未阻塞的任务；未解决条件、负责人映射缺失或日期不明确会阻止交付。
2. 预览标题、负责人、截止日期、目标清单及任务说明。说明包括会议标题、本地任务版本和引用片段，可能包含可选来源链接。
3. 用户明确确认。服务端检查 `expected_version` 和 `expected_payload_hash`，绑定预览过的任务内容、成员映射及目标配置；内容变化需重新预览。
4. 保存交付状态，发起飞书创建请求，保存远端任务 GUID、可用链接及回执。重复确认已成功交付的任务返回既有回执。

| 回执状态 | 含义与处理 |
| --- | --- |
| `sending` | 请求处理中，返回现有记录，不重新创建；中断超过 90 秒后读取会显示为结果未知 |
| `succeeded` | 已得到有效远端任务 GUID；可查看回执，远端提供合法链接时可直接打开 |
| `failed` | 凭据、权限、字段等明确拒绝／未产生创建效果；修正后重新预览并确认。旧失败回执与被替换内容保留在审计事件中 |
| `unknown` | 请求中断、响应不可验证等导致无法判断是否创建；不允许再次 POST，必须先核对远端任务 |

飞书 `client_token` 的幂等窗口有限，适配器按成功后 5 分钟的窗口设计；不能把它视为永久去重。结果未知时，用户先在飞书查找任务，提供任务 GUID，服务端仅 GET 读取并验证远端 `extra` 与冻结的本地交付标识一致，再关联回执；不会只凭相同标题认定成功。找不到任务或读取失败时保持未知，不自动解除为可重发。

**当前只创建任务。** 成功交付后，本地的负责人、日期、内容、状态变更不会自动更新飞书，飞书的状态也不会同步回来。配置界面仅表明必填项已填写，不能视为联网健康检查。目前未使用真实凭据联调，因此不能宣称已经验证真实租户权限、创建或回执对账。

## 共享、权限与运行恢复

项目共享链接为持有链接即可读取的能力链接，默认 7 天，可选 1–30 天，并可撤销。公开内容包括项目名称／说明、会议标题与日期、已确认任务及其引用片段、项目决定和跟进议题；不会返回完整会议转写、待审批草稿或成员邮箱／飞书映射。链接是项目当前状态的只读视图，不是创建时的冻结快照。

只读链接没有编辑、批准或飞书发送权限。默认服务仅监听本机，生成 `127.0.0.1` 链接不能供另一台设备访问；跨设备分享需要另行部署可访问地址。编辑仍使用服务端工作区 API key，同一工作区的使用者拥有该工作区编辑能力；当前没有个人账号、项目角色或成员级权限隔离。

浏览器分析作业保存 `job_id`、状态、阶段和对应 run。接口返回 202 后，当前进程的单线程工作队列执行；页面通过轮询读取进度。它不是独立分布式 worker。服务启动时，之前 `queued/running` 的作业标为 `interrupted`，用户点击重试后复用同一作业和 run 键，保留已有模型预算与阶段结果。

作业 `completed` 只表示各阶段调度结束，不等于提案已经批准、全部行动正确或任务已经完成；还需检查对应 run、提案及覆盖状态。来源失效、预算耗尽等终止条件不会因重试获得新的额度。原 `/v1/runs` 仍为同步接口，`/events` 仍只回放已持久化事件。

所有产品业务表、作业与飞书回执保存在 `business.db`，图检查点在 `checkpoints.db`。备份和恢复仍应成套处理这两个数据库及对应目录；不要在运行中只复制某个数据库文件而忽略 WAL。沿用 [运行手册](runbook.md) 和 [迁移恢复说明](refactor/MIGRATION_ROLLBACK.md)，没有验收多 worker 或生产部署。

## 接口

除公开共享读取外，以下接口使用现有 `X-API-Key` 工作区鉴权；默认无 key 模式限本机。具体 JSON schema 可查看 `/docs`。

| 方法与路径 | 用途与关键约束 |
| --- | --- |
| `GET /v1/product/config` | 当前模型模式、严格路径支持情况、飞书配置完整性；不返回密钥 |
| `GET /v1/product/projects`、`POST /v1/product/projects` | 查询／创建项目 |
| `GET /v1/product/projects/{id}` | 项目、成员与所属会议 |
| `POST /v1/product/projects/{id}/members` | 添加成员名称、邮箱、飞书 `open_id` |
| `PATCH /v1/product/projects/{id}/members/{member_id}` | 更新成员映射；不改已批准任务的负责人 |
| `PUT /v1/product/projects/{id}/meetings/{meeting_id}` | 将会议关联到项目 |
| `GET /v1/product/projects/{id}/agenda` | 未完成／阻塞／逾期任务、决定、任务关联和建议议题 |
| `POST /v1/product/projects/{id}/decisions` | 人工记录决定，可带 `supersedes_id` |
| `POST /v1/product/projects/{id}/task-links` | 显式记录 `followup/duplicate` 及理由 |
| `GET /v1/product/meetings`、`POST /v1/product/meetings` | 项目筛选与幂等导入；上传文件由浏览器转成 JSON |
| `GET /v1/product/meetings/{id}/overview` | 原文、当前提案、摘要、run 和作业记录 |
| `POST /v1/product/meetings/{id}/analyze` | 建立摘要＋全文行动作业，返回 202 |
| `POST /v1/product/meetings/{id}/questions` | 建立指定问题作业，返回 202 |
| `GET /v1/product/jobs/{id}`、`POST /v1/product/jobs/{id}/retry` | 读取进度／显式恢复同一作业 |
| `GET /v1/runs/{id}/proposal`、`POST /v1/runs/{id}/proposal/revisions` | 复用版本化提案查看／修订 |
| `POST /v1/runs/{id}/approval` | 独立批准当前 hash 与 revision；不在请求中临时修改行动 |
| `GET /v1/product/tasks`、`GET /v1/product/tasks/{id}` | 当前任务进度、原始批准内容和变更历史 |
| `PATCH /v1/product/tasks/{id}` | `base_version / patch / reason / idempotency_key` 更新 |
| `GET /v1/product/integrations/feishu/status` | 飞书配置是否齐全，不主动联网验证 |
| `POST /v1/product/tasks/{id}/delivery/preview` | 校验并生成交付预览，不创建远端任务 |
| `POST /v1/product/tasks/{id}/delivery` | `expected_version / expected_payload_hash` 确认创建 |
| `GET /v1/product/tasks/{id}/delivery` | 读取持久回执 |
| `POST /v1/product/tasks/{id}/delivery/reconcile` | 提供 `task_guid`，仅远端 GET 核对未知结果 |
| `POST/GET /v1/product/projects/{id}/share-links` | 创建／列出有期限的只读链接 |
| `DELETE /v1/product/projects/{id}/share-links/{share_id}` | 撤销链接 |
| `GET /v1/shared/{token}` | 公开只读共享内容，过期／撤销／无效返回 404 |

原 `GET /v1/tasks` 与 CLI `tasks` 保留原始批准记录，不自动套用后续进度；业务界面与新接入方应使用 `/v1/product/tasks`。

## 离线验证入口

```bash
.venv/bin/python -m pytest tests/test_product_store.py tests/test_product_api.py tests/test_feishu_delivery.py -q
```

这些测试使用临时 SQLite、fake/scripted 模型和模拟飞书 HTTP，覆盖任务版本、条件处理、项目范围、作业、共享及交付回执等工程行为，不需要真实飞书凭据。测试命令是复现入口，本文不预填本轮通过数量。真实模型质量、真实飞书授权与租户数据、实际用户操作及生产部署需分别验证。
