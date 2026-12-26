# 迁移、恢复与回滚

本批只在合成数据和临时真实 SQLite 文件上迁移、重启与恢复。没有打开用户运行数据库做迁移，没有生产部署。各步骤的实际验证证据见 `tests/test_refactor_recovery.py`、`tests/test_refactor_storage.py` 和 `reports/refactor/`。

## 兼容迁移

`Store` 打开数据库时执行可重复的 additive schema 初始化。既有 `meetings / chunks / runs / proposals / tasks / events` 保留；新增源快照、冻结运行契约、操作预算、证据目录、窗口结果、提案版本、人工事件、精确来源与任务关联等表。`proposals` 是兼容的当前指针，新版不可变内容在版本表。

旧提案保留原 hash 和旧字段 canonical serialization，不能把已批准 hash 重算成新版。旧 run 有旧图兼容分支；现有 plan/retrieve/draft/validate/review/proposal/approval/execute 节点名和线程映射保留。新版 run 的初始化意图由业务库保存，检查点中伪造旧路径标志或在初始化中断后 retry 不能绕回旧执行器。

源 revision 绑定原文及日期/时区/分段元数据。坐标为 Python Unicode 字符零基半开区间。旧源保存在版本快照中；直接改 meeting 文本、旧块或引文不能让旧批准执行不同事实。无法安全继续时返回源或配置冲突，保留原记录，由用户基于新源/当前配置发起并重新审批。

迁移测试使用从本轮改造前**真实工作区代码**生成的 waiting/approved/failed SQLite SQL dump，附 SHA-256，不是手写假的新旧表。连续两次打开后核对记录数、旧 hash、历史批准和检查点；随后在独立解释器恢复同一 run。

## 运行恢复

业务库与 LangGraph 检查点为两个事务域。出现故障后使用同一数据目录与兼容配置：

```bash
uv run meeting-agent show <run_id> --data-dir <目录>
uv run meeting-agent proposal <run_id> --history --data-dir <目录>
uv run meeting-agent retry <run_id> --fake --data-dir <目录>
```

`--fake` 只适用于原 run 也是 fake 的离线测试；真实模型恢复必须使用原冻结配置。查看、批准和任务查询不重新生成已批准内容。

- 提案提交后检查点未存：复用原提案/version/hash，不能再生成不同内容。
- 批准提交后尚未恢复图：以持久批准记录确定主体、精确版本和执行目标，重放不丢批准。
- 任务事务提交后检查点未存：返回持久执行 receipt 与原 task IDs，不再插入任务。
- 编辑后旧等待检查点：审批及执行读取业务库当前版，旧 hash 冲突，新批准只执行新版。
- 模型请求预留后进程退出：额度不退款；新尝试再消耗剩余额度。已存输出复用。供应商请求结果未知不等于供应商物理只调用一次。
- 配额耗尽、取消、源不匹配和不兼容配置不能靠 retry 获得新权限或额度。

测试用 `os._exit(73)` 在真实提交边界终止子进程，然后由新解释器读取相同文件恢复；没有把 Store 返回值或整个 endpoint mock 成预期结果。故障开关只存在测试探针，不在生产 API 中暴露。

复现恢复验收：

```bash
REFACTOR_RECOVERY_REPORT_DIR=/tmp/refactor-recovery-traces \
  .venv/bin/python -m pytest tests/test_refactor_recovery.py -q
```

## 双库一致备份

先停止所有 API/CLI 写入和图推进，关闭对应 Workflow/Store，再对 `business.db` 与 `checkpoints.db` 分别使用 SQLite Backup API。两个分别一致的快照，只有在共同停写期间才构成应用级协调恢复点。记录相同时间点的 run 清单、proposal revision/hash、批准状态和 task IDs。

以下只示范已经停写后的文件复制方式；路径必须由操作者确认，不会自动运行到用户数据库：

```python
from pathlib import Path
import sqlite3

source_dir = Path("/path/to/stopped-runtime")
backup_dir = Path("/path/to/new-backup-directory")
backup_dir.mkdir(exist_ok=False)
for name in ("business.db", "checkpoints.db"):
    with sqlite3.connect(f"file:{source_dir / name}?mode=ro", uri=True) as source:
        with sqlite3.connect(backup_dir / name) as destination:
            source.backup(destination)
            assert destination.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
```

不要只裸复制正在运行的 `.db` 并忽略 WAL。恢复到一个新目录，重新打开两库，核对共同清单后再启用写入。实际测试同时核对业务记录、checkpoint_next、事件、批准 hash 与 task IDs，恢复后重复批准不增加任务。

## 回退与数据保留

关闭 `AGENT_REFACTOR_ENABLED` 只影响之后未显式选择新路径的新 run；不能关闭新版提案的鉴权、hash、来源和版本保护。显式新 scope/task_type 仍选择新路径。已开始的新 run 使用冻结契约继续，不通过旧执行器降级。

**旧应用二进制并不了解新版版本表。** 不要把旧代码直接指向已经有新版 run 的数据库来执行审批。优先向前修复；需要代码回滚时先停写、完整备份，使用隔离恢复目录验证兼容读取，并暂停新版 run 的写入执行。若要恢复旧快照，必须保存快照之后新增的任务、人工变更和审计数据并制定对账方案；恢复数据库不等于撤销已完成业务。

验证范围为单机、单 worker 与本地任务。没有验证不停机双库备份、多 worker、用户真实数据迁移或外部平台效果撤销。

## L4 修复后的模型阶段缓存兼容

本次增加独立 `refactor_contract_version=fields-v1.2026-10-07.r2`。之前新流程的未完成模型阶段若缺该字段或版本不同，会拒绝使用新合同继续复用输出缓存；请保留原 run，使用匹配的旧代码恢复，或用当前代码显式创建新 run 并重新审批。不要删账本、清计数或改旧 hash 来强行恢复。原 legacy 路径与既有批准快照不被自动重写；任何执行仍复核原文、主体和精确内容。本次只操作合成测试库。
