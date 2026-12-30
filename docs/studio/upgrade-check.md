# 从旧版主线升级到会迹

这项检查回答一个具体问题。旧版已经保存的会议、提案、审批和任务，能否由候选版本继续处理，并在重启后保持一致？检查使用合成会议和独立的 SQLite 双库，全程不需要模型密钥。

## 何时合入 main

建议在同一个待合并提交上确认以下条件。主线或候选代码变化后，重新生成对应快照并复验。

1. 核对最新的 `origin/main`、待合并提交和实际文件差异。若两边有独立提交，先在隔离分支生成合并候选。不要把本地 `main` 上尚未发布的改动带入发布。
2. 在候选上通过 CI 的 `offline` 和 `studio-browser`，再运行下方升级检查。报告须为 `passed`，且 `legacy_tests` 阶段通过。保留两个提交号和报告，便于核查对应版本。
3. 确认已有启动脚本明确选择模型，实际使用的代理和浏览器通过访问测试。检查旧提案审批、任务数量、重启去重和旧快照恢复。未解决的差异应先查明原因。

满足以上条件后可以审查合入。部署另需核对真实环境的备份与恢复方案，仓库合并本身不会迁移运行库。

## 本次分支的判定

- [1.86 的实测](industry-study.md)与准入判断分别复算，未启用 1.85 候选。交付版核对关联活动组和判读分歧，必要步骤增加首读、同判和区间的一致性检查。
- [1.84.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52703092362)对应 [3f7bbf1](https://github.com/ceres0/MeetingAgent/commit/3f7bbf19691b997f94db93aeaf949deb60e14f52)。两项作业、13 个必要步骤、主线 9f767c4 合入预演、旧版双库恢复、离线回退与 25 项旧测试均通过。本次发布引入[中间发言回看](summit-study.md)。
- [1.82.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52692487905)对应 [0abddac](https://github.com/ceres0/MeetingAgent/commit/0abddac1ac89956952847589c3003061d53b4428)，两项作业、11 个必要步骤、主线 9f767c4 合入预演、数据库恢复与回退、25 项旧测试均通过。

- [1.82](executive-study.md)保留上版核验，增加逐条从原文补查。首选用两种参照，在首读和同判上都超过误拦上限一条。请先审查真实使用中的误拦、人工补查负担和表态归属。无需动主线即可运行下面的验收。
- [1.80.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52681462497)对应 [6229e22](https://github.com/ceres0/MeetingAgent/commit/6229e229441722ccce13d70bfaab4a31930ff1aa)，两项作业及十个必要步骤通过。对主线 9f767c4 的合入预演、六种状态恢复与旧快照回退和 25 项主线测试通过。1.80 [第十二批](trio-study.md)保留 1.78 的日常核验。
- [1.78.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52671509750)对应 [08acb43](https://github.com/ceres0/MeetingAgent/commit/08acb43c1d5b8002395e98b31dc58f0e578e28c4)。同一主线的隔离合入预演、升级恢复和 25 项旧版测试通过。每条回执仅对应所列提交。

- [1.78](turns-study.md)在 2,962 份旧请求和 116 份新请求上保留 1.76 的判断。候选比 1.76 有改善，但相对 1.56 误拦多 8/97，无法满足 2 个百分点约束。工程检查通过不足以证明可以无人复核地信任结论。建议保留发布分支，单独验收被撤下回答的原文核对、离线安装和数据恢复。
- [1.76.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52654679171)对应 [78fbcf0](https://github.com/ceres0/MeetingAgent/commit/78fbcf011715960f7b357569e37acc7586a542ac)。主线 9f767c4 与候选的合入预演得到相同文件树，六种状态的升级和回退、25 个原版测试通过。这个记录只覆盖上述提交。

- [1.76](round-study.md)在同一组新回答上保留 1.74 的日常动作。完整候选误拦相对 1.74 多 2.91 个百分点，未启用。工程合入时要区分“可追溯、可回退”与“业务质量达标”。若要求交付策略在每批新材料上都不超过累计误拦上限，当前证据不满足。应另核对[失败回答的处理](guide.md#怎样核对跨轮改述)、[标签分歧](field-validation/round-readers.json)和[格式损失](field-validation/round-formats.json)。
- [1.74.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52631601099)对应 [7f46a22](https://github.com/ceres0/MeetingAgent/commit/7f46a22a6e2437b7b165d2812ba8b04bac41b73e)，两项成功。与主线 9f767c4 隔离预演得到相同文件树，六种状态的升级和回退、25 个原版测试通过。后续提交单独复验。
- [1.74 实际交付](scope-study.md)沿用 1.72 的判断。第九批旧策略误拦相对 1.56 高 2.72 个百分点，完整候选高 4.35 个百分点。未启用该候选。合入前可复核[分歧界限](field-validation/scope-uncertainty.json)和[转写疑点](field-validation/scope-audit.json)。
- [1.72.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52623098000)对应 [4072c4c](https://github.com/ceres0/MeetingAgent/commit/4072c4c57062882b6c7178b6b5d91f238385d9b3)。主线 9f767c4 的隔离合入、升级和回退、25 项旧版测试均通过。新版本单独复验。
- [第八批重放](balance-study.md)保留 1.70 的行为。相对早期基线，本批仍有 10/294 的额外误拦。对改写策略的合入审查应保留两种基线和多人切片。
- [1.70.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52608852950)对应 [00da4e2](https://github.com/ceres0/MeetingAgent/commit/00da4e2fa812a053fbe87b393ed6d949b858c215)，包含两项成功任务。对主线 9f767c4 的隔离合入预演、升级回退与 25 项兼容测试通过，后续提交另行验证。
- [第七批服务重放](anchor-study.md)中，1.69 的完整候选多误拦 13/379，未启用。1.70 保留 1.68 的日常行为。数据一致性、前端检查与语义质量分别判断。
- [1.68.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52581738554)对应 [3b0bd79](https://github.com/ceres0/MeetingAgent/commit/3b0bd791464bec8736402406991973d4883a7b3a)。主线 9f767c4 的隔离合并预演、双库恢复、旧版回退与 25 项兼容测试通过。仅覆盖这个提交。
- [第六批的独立核验](clause-study.md)拒绝 1.67 候选，1.68 维持上一版拦截动作。在 96 家企业及 33 场工作讨论中，沿用策略相对 1.56 多误拦 6/200，超过 2 个百分点预算。新版若声称已解决该问题，应提供对应新版本的全量、切片、同判和历史回放。

- [1.64.0 的 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52466375264)对应 [c8d2ef4](https://github.com/ceres0/MeetingAgent/commit/c8d2ef41305c1e924b8c0d428fdb7fc2ff521a7d)。相对主线 9f767c4 的合并预演文件与候选一致，隔离双库恢复、回退和 25 项旧版测试通过。该结果只适用于这个提交。
- [1.66.0 的两项 CI](https://github.com/ceres0/MeetingAgent/actions/runs/52475060739)对应 [c18272f](https://github.com/ceres0/MeetingAgent/commit/c18272fd32644ecfb999dbccb022e88008afac28)。与同一主线预演得到相同文件树，12 个旧 API 操作及已有字段保留，六类恢复场景和 25 个旧版测试通过。后续补丁须独立重新核验。
- [1.66 的对照记录](witness-study.md)确认该版本维持原来的日常动作，提供手动逐条复核和未通过数值校验的来源定位。不要将工程升级成功解释成语义效果达标。第四批单条的累计误拦增加 2.0408 个百分点，第五批单条切片增加 5.41 个百分点。若上线条件要求所有切片均满足 2 个百分点，应保留分支继续验证。
- 检查合并时应分开审阅历史迁移、启动选择、生成前确认、默认策略与真实风险。合并不会启用外部模型，也不会自动为用户提交纪要、代替评审或修改已有服务。

## 一次核对候选、主线、CI 和恢复

在受信任的 `release/meeting-studio` 分支上，更新远程跟踪引用，确认工作树干净，并选择该分支本次推送的 GitHub Actions 运行。以下命令使用 Git 2.38 以上版本和安装过测试依赖的 Python。没有访问令牌时可省略 `gh` 两步和 `--ci` 参数，只得到本地验收。脚本不会推送、合并或替换任何分支。

```bash
set -euo pipefail
git fetch origin main release/meeting-studio
work=$(mktemp -d)
run=$(gh run list --repo ceres0/MeetingAgent --branch release/meeting-studio \
  --commit "$(git rev-parse HEAD)" --event push --workflow checks \
  --json databaseId --limit 1 --jq '.[0].databaseId')
test -n "$run"
gh run view "$run" --repo ceres0/MeetingAgent \
  --json status,conclusion,headSha,headBranch,url,jobs,event,databaseId,workflowName > "$work/run.json"
.venv/bin/python -I -B scripts/public_eval/premerge.py \
  --ci "$work/run.json" --output "$work/check.json"
git ls-remote --heads origin refs/heads/main refs/heads/release/meeting-studio
printf 'Report %s/check.json\n' "$work"
```

- 核对最后的两个远端提交与报告中的 `git.base`、`git.head`。只接受主线是候选祖先、`git merge-tree --write-tree` 结果与候选文件树相同的路径。并行提交需要先重建候选。工作树有受跟踪修改时不运行。
- 脚本检查历史路径和净差异里的本地资料目录、数据库、环境配置及部分密钥扩展名。仍需逐次筛查新增内容、提交元数据、会议原文和密钥。文件名检查无法证明内容安全。
- `--ci` 从 1.76 开始要求在上述导出命令里包含运行编号和工作流名。验证本次推送来自目标仓库的 `checks`、分支和提交。两项作业必须完成并成功，链接中的运行和作业编号需吻合。1.78 核对 9 个必要步骤，1.80 再加上多方企业讨论、署名对照与实际交付核对，合计 10 个。1.82 加入管理层发言、隐藏引用和交付动作核对，共 11 个。1.84 加入联合说明会与跨企业署名核验、十三批数据上的评分拟合，共 13 个。1.86 加入多人企业场次、复读误拦和活动组区间核验，共 14 个。覆盖版本、Python 回归、最近的盲测复算、模型重拟合、产品场景、前端规范和浏览器测试。缺失、跳过或重复均不能通过。如果工作流改名，请一并核对[验收脚本](../../scripts/public_eval/premerge.py)的清单及[测试](../../tests/studio/test_premerge.py)。旧版通过记录仍对应旧版条件。导出文件本身没有签名，接受前应打开链接复核。当前提交的回执放在工作树外，避免为提交自身结果而改变候选版本。
- 随后验收从两个 Git 对象解出的新旧程序、下表中的六步升级以及启动选项。部署还应在实际网关做 Host、Origin、鉴权和协议检查。另有临时本机 TLS 代理回归 `.venv/bin/python -B -m scripts.public_eval.check_studio_proxy`，需可用的本机 Apache 和 OpenSSL。脚本只试验本机回环，不修改真实代理。

[1.60.0 的双作业结果](https://github.com/ceres0/MeetingAgent/actions/runs/52446409159)对应 [4c15bf7](https://github.com/ceres0/MeetingAgent/commit/4c15bf7e1aa801b95e0977bd3e8f1c1d71d04042)。每个后续构建仍须独立通过上述流程。

## 已验收的 1.56.0 代码

[0a0824a](https://github.com/ceres0/MeetingAgent/commit/0a0824a937df8846286f1e8f457776db0dfaabb1) 相对 [9f767c4](https://github.com/ceres0/MeetingAgent/commit/9f767c457331b5f32952ef05a1dc576c5a856d0c) 的双库升级、恢复、重开和旧快照回退通过。旧版 25 项测试通过，原 12 个 API 操作和现有字段保留，当前 80 个操作。待审批、已批准、已完成、生成失败、缺失任务和拒绝六类状态均有合成回归。恢复时任务从 2 条增加到 5 条，重启后仍为 5 条。两个 [CI 作业](https://github.com/ceres0/MeetingAgent/actions/runs/52356394277) 均通过。

这套证据支持发起合并审查。正式使用前需明确通用命令的模型选项。若通过代理提供服务，还要核实实际 Host 和 Origin 处理。没有在本轮修改主线。

## 在两个源码快照上复验

在仓库根目录使用已有的 Python 3.11–3.14 环境，需装有两个版本用到的依赖和 pytest。以下命令只使用本地 Git 对象，假设 `HEAD` 是要验证的合并候选，且 `origin/main` 已核对为目标主线。工作区未提交的修改不会进入快照。

```bash
set -euo pipefail
base=$(git rev-parse --verify 'origin/main^{commit}')
candidate=$(git rev-parse --verify 'HEAD^{commit}')
git merge-base --is-ancestor "$base" "$candidate"
printf 'main %s\ncandidate %s\n' "$base" "$candidate"
work=$(mktemp -d)
mkdir "$work/main" "$work/candidate"
git archive "$base" src/meeting_agent docs/openapi.json tests/test_api.py tests/test_workflow.py |
  tar -xf - -C "$work/main"
git archive "$candidate" src/meeting_agent docs/openapi.json |
  tar -xf - -C "$work/candidate"
.venv/bin/python -I -B scripts/public_eval/check_legacy_upgrade.py \
  --main "$work/main" --candidate "$work/candidate" \
  --check-legacy-tests --output "$work/upgrade.json"
printf 'Report %s/upgrade.json\n' "$work"
```

只使用可信源码。脚本只读两个输入目录，把 Python 包、网页资源、OpenAPI 文档和指定测试复制到临时目录后运行。子进程使用独立的工作目录、主目录和环境，禁用 Python 网络连接与监听。测试完成后自动清理合成数据库。上面的两个导出目录和报告保留在 `$work` 中。报告记录输入文件摘要和依赖版本，摘要覆盖复制的文件，不能代替提交号。

## 如何读报告

| 阶段 | 验收内容 |
| --- | --- |
| `seed` | 旧版建立待审批、审批已写入但图未恢复、已完成、草稿失败、任务已提交但检查点未保存、已拒绝六种状态。此时已有两项任务。 |
| `inspect` | 候选首次打开双库，核对会议原文、提案内容与哈希、事件流及游标、已有任务 ID。相同请求返回同一运行，重复使用请求键更改问题返回 409。 |
| `recover` | 再次打开并恢复。待审批时重试不能创建任务，错误哈希和反向决定返回 409。只重新生成失败的一次草稿。完成必要审批后得到五项任务，拒绝项不执行。 |
| `reopen` | 从升级后的备份重开并重放决定，仍为五项任务，ID 保持不变，不调用模型。 |
| `rollback` | 另取升级前的双库快照交给旧代码，检查原有两项任务和原审批状态，再独立完成同样的恢复。 |
| `legacy_tests` | 用候选代码执行旧版 API 和工作流测试。须指定 `--check-legacy-tests`。 |

脚本还会比对两版 OpenAPI 的原有操作、字段和必填项，并检查运行时生成的路径与模型定义是否匹配各自文档。进程内 ASGI 客户端会验证 `serve --fake` 和候选的 `studio --offline`。向量索引仅验证不存在的会议返回 404。测试没有连接真实模型、向量服务或代理，也没有演练多进程线上迁移。

## 上线前的兼容性检查

- 0.1.0 的通用模型配置默认使用 `fake`，1.51.0 与 1.56.0 的通用配置默认使用 `mimo`。未指定模型的旧 `serve` 或 `run` 命令可能因缺少密钥失败，已有密钥时可能产生外部调用。旧命令 `serve --fake` 只替换生成模型，在已有配置时网关与投递工具仍可能可用。新版完全离线服务明确用 `serve --offline` 或 `studio --offline`。`run … --fake` 只显式指定该次生成的模型。参见[运行手册](../runbook.md)。
- `make serve` 已切换为启动工作台。无令牌时要使用本机 Host，浏览器写入请求的 Origin 要与服务一致。检查反向代理转发的协议和 Host。报告中的 `nonlocal_host_status` 和 `cross_origin_invalid_body_status` 分别记录非本机 Host 与跨来源无效请求的响应，不能代替实际代理联调。

## 回退时保持两库一致

升级前停止 API、CLI 和后台任务写入，在同一个停写窗口通过 SQLite Backup API 备份 `business.db` 和 `checkpoints.db`，检查完整性，并留下运行状态、提案哈希、审批和任务 ID 清单。先在隔离目录验证恢复。

需要回退时再次停写，保留升级后的双库及审计记录。用旧版程序打开独立恢复的**升级前快照**，核对清单，并对账快照后的任务、审批和外部交付，再恢复写入。旧版程序不能直接接管已包含新版运行的数据库。撤销 Git 提交不会撤销已经执行的任务。详见[迁移、恢复与回滚](../refactor/MIGRATION_ROLLBACK.md)。
