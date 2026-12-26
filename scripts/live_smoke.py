"""Small real-provider check using ONLY the repository's synthetic fixture.

Run explicitly: .venv/bin/python scripts/live_smoke.py
No old meeting data is read, no external notification is sent. Reports contain
synthetic prompts, parsed outputs, known token counts and safe error codes.
"""

import argparse
import hashlib
import json
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from meeting_agent.config import Settings
from meeting_agent.provider import make_model
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=None,
                        help="Write a separate report; default preserves the historical CLI behavior.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    settings = Settings()
    if not settings.is_real_provider:
        raise SystemExit("Set HARNESS_PROVIDER=deepseek, openai-codex, or mimo for this real-provider check; no fake fallback.")
    fixture = root / "data/examples/launch-review.json"
    raw = fixture.read_bytes()
    cases = [
        ("decision_revision", "最终上线时间和发布范围是什么？请说明最初建议与最终决定的变化。", "qa"),
        ("confirmed_actions", "整理已经确认的行动、负责人和截止时间，供我审核。", "actions"),
        ("unanswerable", "本次项目批准的预算金额是多少？", "qa"),
    ]
    report = {"kind": "real_provider_smoke_not_benchmark", "created_at": datetime.now(UTC).isoformat(),
              "python": platform.python_version(), "provider": settings.provider, "model": settings.effective_model,
              "provider_endpoint": settings.provider_endpoint,
              "thinking": settings.effective_thinking, "reasoning_effort": settings.effective_reasoning_effort,
              "max_output_tokens": settings.effective_max_output_tokens,
              "provider_package_versions": settings.provider_package_versions,
              "timeout_seconds": settings.llm_timeout_seconds,
              "fixture_sha256": hashlib.sha256(raw).hexdigest(), "cases": [],
              "source_sha256": {name: hashlib.sha256((root / "src/meeting_agent" / name).read_bytes()).hexdigest()
                                for name in ["provider.py", "model_transport.py", "codex_transport.py", "config.py",
                                             "prompts.py", "workflow.py", "retrieval.py", "validation.py"]},
              "limitations": ["三个公开合成样例，非盲测、非生产效果评估。", "引用匹配不等于语义蕴含；结果需要人工审阅。", "只生成提案，不批准真实模型的行动。"]}
    with TemporaryDirectory(prefix="decisionops-live-") as directory:
        store = Store(Path(directory) / "business.db")
        meeting = store.create_meeting("smoke", MeetingInput.model_validate_json(raw))
        flow = Workflow(store, make_model(settings), Path(directory) / "checkpoints.db",
                        max_context_chars=settings.max_context_chars)
        try:
            for name, question, mode in cases:
                started = time.monotonic()
                run = flow.start("smoke", RunRequest(meeting_id=meeting["meeting_id"], question=question, mode=mode))
                result = run.get("result") or {}
                draft = result.get("draft") or {}
                if name == "decision_revision":
                    claims = " ".join(c["text"] for c in draft.get("answer", []))
                    accepted = run["status"] == "completed" and "9月15日" in claims and "灰度" in claims and "9月12日" in claims
                elif name == "confirmed_actions":
                    actions = draft.get("actions", [])
                    expected = {("李明", "9月13日"), ("王芳", "9月14日")}
                    accepted = run["status"] == "awaiting_approval" and {(a["owner"], a["due_date"]) for a in actions} == expected and len(actions) == 2
                else:
                    accepted = run["status"] == "insufficient_evidence" and not draft.get("answer") and not draft.get("actions")
                row = {"name": name, "question": question, "status": run["status"],
                       "smoke_assertion_passed": accepted, "latency_ms": round((time.monotonic()-started)*1000, 2),
                       "error": run.get("error"), "result": result}
                report["cases"].append(row)
                print(json.dumps({key: row[key] for key in ["name", "status", "smoke_assertion_passed", "latency_ms"]}, ensure_ascii=False), flush=True)
                if run["status"] == "failed":
                    # Provider failure makes more paid calls unhelpful; preserve partial report.
                    break
        finally:
            flow.close()
    report["all_passed"] = len(report["cases"]) == len(cases) and all(c["smoke_assertion_passed"] for c in report["cases"])
    output = args.output or root / "reports/live-smoke.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {output}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
