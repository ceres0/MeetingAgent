"""Secondary diagnostic on older frozen journey fixtures, independent of the new 40 cases.

Only the action fields of three full-scope cases are scored. Substring matching
is intentionally narrow. This cannot substitute for the original human rubric.
"""

import argparse
import hashlib
import json
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio.gateway import DEFAULT_MODEL, Gateway, GatewaySettings
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document

FIXTURE = Path(__file__).parents[1] / "data/eval/journey-v1.json"
DIGEST = "3f51c9f8f724478c5786001c7e83f56f4a90aff416bd5585bab7522521c5be32"
TOPICS = {
    "发送参加指南": "参加指南",
    "检查无障碍通道": "无障碍通道",
    "联系搬运车辆": "搬运车辆",
    "核对展架数量": "展架数量",
    "检查出口标识": "出口标识",
    "复测东侧照度": "东侧照度",
}


def evaluate(gateway=None):
    raw = FIXTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise SystemExit("The synthetic journey fixture changed. No request sent.")
    data = json.loads(raw)
    selected = [case for case in data["cases"] if case["id"] in {"JV04", "JV05", "JV06"}]
    results = []
    calls = hits = expected = found = 0
    tokens = []
    for case in selected:
        meeting = next(m for m in data["meetings"] if m["id"] == case["meeting_id"])
        value, parts = normalize(
            Intake(
                title=meeting["title"],
                meeting_date=meeting["meeting_date"],
                meeting_timezone=meeting["meeting_timezone"],
                parts=[{"content": meeting["transcript"]}],
            )
        )
        doc = document(
            {
                **value.model_dump(mode="json"),
                "meeting_id": meeting["id"],
                "source_revision": DIGEST,
            },
            parts,
            [],
        )
        if gateway is None:
            result = local_minutes(doc)
        else:
            req = ToolRequest(
                tool="minutes", model=DEFAULT_MODEL, source_revision=DIGEST, base_revision=0
            )
            plan = prepare(doc, req, gateway, "synthetic")
            assert plan.preview["max_requests"] == 1
            result = generate(gateway, doc, req, plan, lambda _: None)
            calls += result["requests"]
            tokens.append(result["tokens"])
        candidates = result["actions"].copy()
        found += len(candidates)
        missing = []
        matches = []
        for goal in case["expected"]["actions"]:
            expected += 1
            match = next(
                (
                    a
                    for a in candidates
                    if TOPICS[goal["title"]] in a["text"]
                    and a["owner"] == goal["owner"]
                    and a["due_date"] == goal["due_date"]
                    and bool(a["condition"]) == bool(goal["condition"])
                ),
                None,
            )
            if match:
                hits += 1
                candidates.remove(match)
                matches.append(goal["id"])
            else:
                missing.append(goal["id"])
        results.append(
            {
                "case": case["id"],
                "matched": matches,
                "missed": missing,
                "extra_or_mismatch": len(candidates),
                "mismatched_fields": [
                    {
                        k: item.get(k)
                        for k in ("text", "refs", "owner", "due_raw", "due_date", "condition")
                    }
                    for item in candidates
                ],
            }
        )
    return {
        "version": __version__,
        "fixture_sha256": DIGEST,
        "model": DEFAULT_MODEL if gateway else "local",
        "requests": calls,
        "tokens": sum(tokens) if None not in tokens else None,
        "results": results,
        "expected": expected,
        "observed": found,
        "matched": hits,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Send only three fixed synthetic meetings to Bohrium."
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("output path already exists")
    records = [evaluate()]
    if args.live:
        records.append(evaluate(Gateway(GatewaySettings())))
    output = json.dumps(records, indent=2, ensure_ascii=False)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(output + "\n")
    print(output)


if __name__ == "__main__":
    main()
