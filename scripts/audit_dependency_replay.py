"""Independent interval audit of dependency replay artifacts (standard library)."""

import argparse
import hashlib
import json
from pathlib import Path


def covered(start, end, spans):
    cursor = start
    for span in sorted(spans, key=lambda s: s["char_start"]):
        low, high = span["char_start"], span["char_end"]
        if high <= cursor:
            continue
        if low > cursor:
            break
        cursor = max(cursor, high)
        if cursor >= end:
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--replay", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases = {
        c["question_id"]: c
        for c in map(json.loads, (args.baseline / "cases.jsonl").read_text().splitlines())
    }
    count = 0
    for row in map(json.loads, (args.replay / "per_question.jsonl").read_text().splitlines()):
        case = cases[row["question_id"]]
        hierarchy = json.loads(
            (args.baseline / "hierarchies" / f"{case['meeting_id']}.json").read_text()
        )
        text = hierarchy["transcript"]
        assert hashlib.sha256(text.encode()).hexdigest() == hierarchy["source_sha256"]
        ids = [arm["candidate_sha256"] for arm in row["arms"].values()]
        assert len(set(ids)) == 1
        for arm in row["arms"].values():
            m = arm["metrics"]
            spans = sorted(m["source_spans"], key=lambda s: s["char_start"])
            assert len(spans) <= 6
            assert all(0 <= s["char_start"] < s["char_end"] <= len(text) for s in spans)
            assert all(
                a["char_end"] <= b["char_start"] for a, b in zip(spans, spans[1:], strict=False)
            )
            length = len("".join(text[s["char_start"] : s["char_end"]] for s in spans))
            assert length == m["chars"] and length <= 6000
            flags = [covered(g["char_start"], g["char_end"], spans) for g in case["gold_spans"]]
            assert flags == [s["complete"] for s in m["spans"]]
            assert m["complete"] == (all(flags) if flags else None)
            assert m["span_recall"] == (sum(flags) / len(flags) if flags else None)
            assert arm["runtime_pack_source_parity"]
            count += 1
    feasible = 0
    for row in map(
        json.loads, (args.baseline / "oracle_diagnostics.jsonl").read_text().splitlines()
    ):
        for key in ("O2", "O3"):
            result = row[key]
            if result["status"] == "feasible":
                spans = result["source_spans"]
                assert all(
                    covered(g["char_start"], g["char_end"], spans)
                    for g in cases[row["question_id"]]["gold_spans"]
                )
                assert (
                    len(spans) <= 6
                    and sum(s["char_end"] - s["char_start"] for s in spans)
                    == result["rendered_source_chars"]
                    <= 6000
                )
                feasible += 1
            elif result["status"] == "infeasible_proven":
                assert result["reason"] in {
                    "required_source_outside_available_parent_union",
                    "more_than_six_distinct_required_parents",
                }
    result = {
        "status": "passed",
        "case_arm_results": count,
        "feasible_oracle_witnesses_checked": feasible,
        "scope": "independent interval scores, no overlap, character budgets, candidate fingerprints and oracle witnesses; no human semantic validation",
        "replay_sha256": hashlib.sha256(
            (args.replay / "per_question.jsonl").read_bytes()
        ).hexdigest(),
    }
    with args.output.open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
