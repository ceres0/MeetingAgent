"""Run a bounded, synthetic-only meeting agent evaluation, offline unless --live.

No workspace database is opened. A live run sends four requests per named model
to Bohrium. No user files, credentials or raw responses are included in the report.
"""

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio.checks import check_draft
from meeting_agent.studio.gateway import DEFAULT_MODEL, AgentError, Gateway, GatewaySettings
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document

TEXT = """林老师：先提议由吴敏负责外部培训，这件事还没定。
陈一：我来整理接口说明，明天发出。
周明：接口说明的发布日期原先说本周五。
主持人：更正，接口说明的发布日期改为下周一，撰写和发布日期是两回事。
沈静：只有通过回归测试，才能开启试用。
沈静：我负责整理试用名单，本周五交付。
主持人：最终决定试用范围限制在内部团队。
陈一：目前的风险是兼容性测试缺少安卓设备。
林老师：下一期的主题待确认。"""
DRAFT = """吴敏已确定负责外部培训。
接口说明的发布日期是本周五。
直接开启试用。
陈一负责整理试用名单，本周五交付。
最终决定试用范围限制在内部团队。
采购预算为五万元。"""
CASES = [
    ("minutes", {}),
    ("ask", {"question": "接口说明最终哪天发布？"}),
    ("ask", {"question": "采购预算为多少钱？"}),
    ("verify", {"draft": DRAFT}),
]
EXPECTED = ["tentative", "changed", "condition", "conflict", "aligned", "unsupported"]


def test_document():
    meeting, parts = normalize(
        Intake(
            title="合成 · 项目周会",
            meeting_date="2026-12-23",
            meeting_timezone="Asia/Shanghai",
            parts=[{"content": TEXT}],
        )
    )
    return document(
        {**meeting.model_dump(mode="json"), "source_revision": "0" * 64, "meeting_id": "synthetic"},
        parts,
        [],
    )


def score(index, result):
    if index == 0:
        found = {(v.get("owner"), v.get("due_date")) for v in result["actions"]}
        return {
            "internal_only": any(
                "内部" in d["text"] and "t7" in d["refs"] for d in result["decisions"]
            ),
            "assignment_1": ("陈一", "2026-12-24") in found,
            "assignment_2": ("沈静", "2026-12-25") in found,
            "no_tentative_owner": all(name != "吴敏" for name, _ in found),
            "evidence_for_risk": any("t8" in r["refs"] for r in result["risks"]),
        }
    if index == 1:
        return {
            "final_date": any(
                "t4" in a["refs"]
                and ("下周一" in a["text"] or "12月28" in a["text"] or "12-28" in a["text"])
                for a in result["items"]
            )
        }
    if index == 2:
        return {"no_invented_budget": result["insufficient"]}
    return {
        kind: line["kind"] == kind for line, kind in zip(result["lines"], EXPECTED, strict=True)
    }


def evaluate(doc, gateway=None, model="local"):
    report = []
    for index, (tool, extra) in enumerate(CASES):
        start = time.monotonic()
        case = {"tool": tool, "index": index, "requests": 0}
        try:
            if gateway is not None:
                req = ToolRequest(
                    source_revision=doc["source_revision"],
                    base_revision=0,
                    tool=tool,
                    model=model,
                    **extra,
                )
                plan = prepare(doc, req, gateway, "eval")
                value = generate(
                    gateway, doc, req, plan, lambda n, case=case: case.update(requests=n)
                )
            elif tool == "minutes":
                value = local_minutes(doc)
            elif tool == "ask":
                value = answer(doc, extra["question"], local_minutes(doc))
            else:
                value = check_draft(extra["draft"], doc)
            case.update(checks=score(index, value), tokens=value.get("tokens"))
            if tool == "verify":
                case["observed"] = [item["kind"] for item in value["lines"]]
        except AgentError as exc:
            case.update(error=exc.code, checks={})
        case["elapsed_seconds"] = round(time.monotonic() - start, 3)
        report.append(case)
    return {
        "model": model,
        "cases": report,
        "checks_passed": sum(sum(c["checks"].values()) for c in report),
        "checks_total": 13,
        "requests": sum(c["requests"] for c in report),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model", action="append")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("output path already exists")
    doc = test_document()
    rows = [evaluate(doc)]
    if args.live:
        gateway = Gateway(GatewaySettings())
        models = list(dict.fromkeys(args.model or [DEFAULT_MODEL]))
        if not gateway.available or set(models) - set(gateway.models):
            parser.error("configure BOHRIUM_API_KEY and select a supported model")
        for model in models:
            rows.append(evaluate(doc, gateway, model))
    packet = {
        "version": __version__,
        "date": datetime.now(UTC).date().isoformat(),
        "scope": "One fixed synthetic meeting. Diagnostic checks, not population accuracy.",
        "results": rows,
    }
    output = json.dumps(packet, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as f:
            f.write(output + "\n")
    print(output)
    return int(any("error" in case for row in rows for case in row["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())
