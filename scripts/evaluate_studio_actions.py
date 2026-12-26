"""Score a fixed synthetic set, using exact owner/date/condition and a subject phrase.

One-to-one matching counts each extracted action once. A meeting-level pass
requires every expected action, no extras and all four checked fields. No models,
credentials, local meetings or external services are accessed.
"""

import argparse
import hashlib
import json
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document

FIXTURE = Path(__file__).parents[1] / "data/eval/studio-actions-v1.json"


def evaluate():
    source = FIXTURE.read_bytes()
    dataset = json.loads(source)
    results = []
    correct = hits = found = expected = negative = false_alarms = 0
    for case in dataset["cases"]:
        raw = Intake(
            title=case["id"],
            meeting_date=case.get("meeting_date", dataset["default_date"]),
            meeting_timezone=dataset["meeting_timezone"],
            parts=[{"content": case["transcript"]}],
        )
        value, parts = normalize(raw)
        doc = document(value.model_dump(mode="json"), parts, [])
        actions = local_minutes(doc)["actions"]
        observations = [
            [a["text"], a["owner"], a["due_date"], bool(a["condition"])] for a in actions
        ]
        expected += len(case["expected"])
        found += len(actions)
        negative += not case["expected"]
        false_alarms += bool(not case["expected"] and actions)
        available = list(observations)
        missed = []
        for target in case["expected"]:
            match = next(
                (
                    item
                    for item in available
                    if target[0].lower() in item[0].lower() and item[1:] == target[1:]
                ),
                None,
            )
            if match:
                hits += 1
                available.remove(match)
            else:
                missed.append(target)
        passed = not missed and not available
        correct += passed
        results.append({"case": case["id"], "passed": passed, "missed": missed, "extra": available})
    return {
        "version": __version__,
        "fixture": FIXTURE.name,
        "fixture_sha256": hashlib.sha256(source).hexdigest(),
        "scope": dataset["scope"],
        "cases": len(results),
        "exact_cases": correct,
        "matched_actions": hits,
        "expected_actions": expected,
        "extracted_actions": found,
        "negative_cases": negative,
        "false_alarm_cases": false_alarms,
        "precision": round(hits / found, 4) if found else None,
        "recall": round(hits / expected, 4) if expected else None,
        "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--baseline", type=Path, help="Fail on any lost previously passing case or fixture drift."
    )
    args = parser.parse_args()
    packet = evaluate()
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        with args.output.open("x", encoding="utf-8") as f:
            f.write(json.dumps(packet, ensure_ascii=False, indent=2) + "\n")
    print({k: v for k, v in packet.items() if k != "results"})
    for case in packet["results"]:
        if not case["passed"]:
            print(case["case"], "missed", case["missed"], "extra", case["extra"])
    if args.baseline:
        reference = json.loads(args.baseline.read_text(encoding="utf-8"))

        def passed(p):
            return {v["case"] for v in p["results"] if v["passed"]}

        if reference["fixture_sha256"] != packet["fixture_sha256"] or passed(reference) - passed(
            packet
        ):
            raise SystemExit("fixture drift or lost action cases")


if __name__ == "__main__":
    main()
