"""Local walkthrough using real import, approval and task history paths against temporary data."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from meeting_agent.storage import Store
from meeting_agent.studio.actions import Confirmation, Plan, confirm_tasks, preview_tasks
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.library import ingest
from meeting_agent.studio.sources import ImportRequest, Intake
from meeting_agent.studio.transcript import load_document

SPACE = "local"
ACTOR = "local-api"
PROJECT = "星程 · 门店自助取件"
TOPIC = "门店自助取件试点"
ISSUE = "demo-studio/kiosk#17"
METRICS = "新城店取件成功率92%，江湾店取件成功率86%。"
MIXED = "新城店取件成功率86%，江湾店取件成功率92%。"
PASSED = "复核无障碍通道宽度"
EXERCISE = (
    "说到取件台旁边的指引牌，我们今天又和两家门店确认了一遍。"
    "如果下次走查仍有顾客找不到取件码，门店才会考虑增加指引牌，目前还没有决定。"
)


class TourSettings(Settings):
    """The walkthrough does not depend on user environment, model keys or configured storage."""

    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings
    ):
        return (init_settings,)


def meetings(today):
    yield (
        "立项与试点范围",
        f"""罗宁：我负责{PASSED}，最迟在{(today - timedelta(days=14)).isoformat()}提交结果。
## 会议纪要
**议题1、{TOPIC}**
会议结论：
原则上同意新城店、江湾店先试行。
需要先完成无障碍验收，试行期间继续提供人工取件。
遗留问题：
补齐无障碍验收表，记录轮椅通行净宽。

**议题2、断网后取件**
会议结论：暂缓，保留人工核验。
遗留问题：跟进断网恢复和重复出单风险。详见 {ISSUE}。""",
    )
    yield (
        "到店路径走查",
        "温岚：两家店的取件台都靠近入口，但江湾店的立牌挡住了转弯位置。\n程帆：建议先挪动立牌再测量净宽。\n罗宁：最终决定本周先完成动线走查。",
    )
    yield (
        "终端界面评审",
        "罗宁：长按按钮对部分用户不友好。\n程帆：最终决定改用单击确认，保留撤销入口。\n温岚：风险是前台会听到两次提示音。",
    )
    yield (
        "异常订单核对",
        "程帆：首次联调时发现订单可能重复打印，见 https://github.com/demo-studio/kiosk/issues/17 。\n温岚：恢复网络后能不能按订单号查重？\n罗宁：我建议在人工核验前暂停自动补发。",
    )
    yield (
        "门店培训准备",
        "温岚：店员手册要分别写出顾客端和收银台的操作。\n程帆：先录一段异常取件的屏幕演示。\n罗宁：最终决定在培训中加入行动不便顾客的实地走查。",
    )
    yield (
        "离线流程前置条件",
        "程帆：如果门店网络验收通过，我负责安排断网恢复演练。\n温岚：条件没有满足时，店员继续使用纸质凭证。\n罗宁：暂时不承诺自动补打。",
    )
    yield (
        "首轮观察",
        "温岚：晚高峰顾客经常把付款码当成取件码。\n罗宁：最终决定调整扫码区域上方的说明。\n程帆：门店手册也需要同步更新。",
    )
    yield (
        "第二轮交互评审",
        "罗宁：最终决定使用高对比度按钮和大字提示。\n温岚：这个版本保留人工呼叫按钮。\n程帆：风险是旧设备的可视高度不够。",
    )
    yield (
        "重试逻辑联调",
        f"程帆：订单查重已在测试环境启用，跟进 {ISSUE}。\n温岚：目前只验证过单台设备，后续要用两台终端同时重试。\n罗宁：双机测试通过前，仍保留人工核验。",
    )
    yield (
        "现场培训复盘",
        "温岚：我负责整理门店培训反馈。\n程帆：有三位同事希望错误页增加重试提示。\n罗宁：下次看现场记录再定。",
    )
    yield (
        "异常提示改版",
        "温岚：整理门店培训反馈已经完成。\n程帆：最终决定在缺货和重复扫码时使用不同提示。\n罗宁：需要保留可读的失败原因。",
    )
    yield (
        "试点服务时间",
        "罗宁：之前只观察了上午的使用情况。\n温岚：最终决定将观察范围扩展到晚高峰。\n程帆：先保持原有两家门店不变。",
    )
    yield (
        "培训手册定稿",
        "程帆：终端的音量键与维护入口已经分开。\n罗宁：最终决定按门店各自的营业时间分批培训。\n温岚：新同事需要单独演练一次。",
    )
    yield (
        "试点复盘准备",
        f"温岚：我负责整理双店访谈纪要，{(today + timedelta(days=2)).isoformat()}之前交付。\n程帆：同一笔订单的首次响应和补发响应需要分开看。\n罗宁：两家店的数据分开列。",
    )
    yield (
        "门店取件 · 阶段复盘",
        [
            ("罗宁", "今天只讨论新城店和江湾店。项目名是星程，请用会议登记表里的写法。"),
            ("温岚", METRICS),
            ("程帆", "新城项目的终端版本已经更新，取件页保留了人工呼叫。"),
            ("罗宁", "先看顾客没有取件码的情况。两家店都保留人工核验。"),
            ("温岚", "江湾店希望把新城项目的提示音再调低一档。"),
            ("程帆", f"断网恢复测试的编号是 {ISSUE}。双机重试仍在复测，暂时不要开放自动补发。"),
            ("罗宁", f"{PASSED}已经完成。现场记录和尺寸表都已提交。"),
            (
                "温岚",
                "目前的风险是晚高峰仍会有人误扫付款码。店员记录了当时的排队情况。具体原因还要核实。",
            ),
            ("罗宁", "最终决定只保留两家试点，不扩大到全部门店。"),
            ("程帆", "我负责补充双机重试记录，下周一交付。"),
            ("温岚", EXERCISE),
        ],
    )


def _save(store, project, week, title, content, day):
    if isinstance(content, str):
        part = {"name": f"week-{week}.md", "format": "text", "content": content}
    else:
        parts = [
            {"speaker": speaker, "text": s, "timestamp_start": n * 15, "timestamp_end": n * 15 + 12}
            for n, (speaker, s) in enumerate(content)
        ]
        part = {
            "name": "review.json",
            "format": "json",
            "content": json.dumps({"turns": parts}, ensure_ascii=False),
        }
    payload = Intake(
        project_id=project,
        title=title,
        meeting_date=day,
        meeting_timezone="Asia/Shanghai",
        parts=[part],
    )
    plan = ingest(store, SPACE, payload)
    result = ingest(
        store,
        SPACE,
        ImportRequest(
            **payload.model_dump(),
            preview_hash=plan["preview_hash"],
            idempotency_key=f"tour-week-{week}",
        ),
    )
    return load_document(store, SPACE, result["meeting_id"])


def _task(store, doc, title, owner, *, due=None):
    entry = next(v for v in doc["turns"] if title in v["text"] and v["speaker"] == owner)
    payload = Plan(
        source_revision=doc["source_revision"],
        base_revision=doc["revision"],
        items=[{"title": title, "owner": owner, "refs": [entry["id"]], "due_date": due}],
    )
    mid = doc["meeting_id"]
    prepared = preview_tasks(store, SPACE, mid, payload, ACTOR)
    review = Confirmation(
        **payload.model_dump(), decision="approve", preview_hash=prepared["preview_hash"]
    )
    result = confirm_tasks(store, SPACE, mid, review, ACTOR)
    return result["task_ids"][0]


def seed(store, today):
    project = store.create_project(
        SPACE, PROJECT, "合成的门店试点演练。所有姓名、编号和数据仅供练习。"
    )["project_id"]
    docs = [
        _save(store, project, i, name, body, today - timedelta(weeks=15 - i))
        for i, (name, body) in enumerate(meetings(today), 1)
    ]
    accessibility = _task(store, docs[0], PASSED, "罗宁", due=today - timedelta(days=14))
    waiting = _task(store, docs[5], "安排断网恢复演练", "程帆")
    done = _task(store, docs[9], "整理门店培训反馈", "温岚")
    store.update_task_progress(
        SPACE,
        done,
        1,
        {"status": "completed"},
        "演练记录已核对培训反馈。",
        idempotency_key="tour-history",
    )
    working = _task(store, docs[13], "整理双店访谈纪要", "温岚", due=today + timedelta(days=2))
    store.update_task_progress(
        SPACE,
        working,
        1,
        {"status": "in_progress"},
        "演练记录刚收到第二家门店的访谈。",
        idempotency_key="tour-interviews",
    )
    store.record_decision(
        SPACE, project, docs[11]["meeting_id"], "试点观察扩展到晚高峰", "保留两个现有门店。"
    )
    store.record_decision(
        SPACE,
        project,
        docs[-1]["meeting_id"],
        "只保留两家试点",
        "无障碍验收完成前继续保留人工服务。",
    )
    return {
        "project_id": project,
        "latest": docs[-1]["meeting_id"],
        "first": docs[0]["meeting_id"],
        "blocked_task": waiting,
        "check_task": accessibility,
        "issue": ISSUE,
        "topic": TOPIC,
        "draft": MIXED,
        "rewrite_ref": next(t["id"] for t in docs[-1]["turns"] if t["text"] == EXERCISE),
        "started": docs[0]["meeting_date"],
        "date": today.isoformat(),
        "weeks": len(docs),
    }


def summary(store, sample):
    d = load_document(store, SPACE, sample["latest"])
    words = [v["text"] for v in d["turns"]]
    return {
        **sample,
        "corrected": sum(v.count("星程项目") for v in words),
        "preserved": sum(v.count("新城店") for v in words),
        "latest_revision": d["content_revision"],
    }


def walkthrough(directory: Path, today=None, *, planner=None, rewriter=None, verifier=None):
    from meeting_agent.api import create_app

    if not directory.is_dir() or any(directory.iterdir()):
        raise ValueError("walkthrough requires an empty temporary directory")
    config = TourSettings(
        _env_file=None,
        provider="fake",
        data_dir=directory,
        api_tokens={},
        retrieval_mode="bm25",
        jev_mode="off",
        chunking_backend="lexical",
        model_reranker="none",
    )
    store = Store(directory / "business.db")
    try:
        with store._connection() as db:
            db.executescript(SCHEMA)
        sample = seed(store, today or datetime.now(ZoneInfo("Asia/Shanghai")).date())
    finally:
        store.close()
    app = create_app(
        config, FakeModel(), offline=True, planner=planner, rewriter=rewriter, verifier=verifier
    )
    app.state.tour = sample
    return app
