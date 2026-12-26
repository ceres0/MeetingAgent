"""Measure raw JSON compatibility without importing answers into the analysis.

QMSum includes reference annotations alongside the transcript. MeetingBank has
JSONL, so one source segment is tested as one JSON object; no label is used
to choose an excerpt. The normalized QA score is a separate experiment.
"""

import argparse
import json
from collections import Counter

from pydantic import ValidationError

from meeting_agent.studio.sources import Intake, SourceError, normalize
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import fingerprint
from scripts.public_eval.sources import BANK_ORIGINAL, DATA, DOMAINS, SPLITS, VCSUM, lines


def raw_inputs(corpus, split):
    if corpus == "vcsum":
        selected = {row["av_num"] for row in lines(VCSUM / f"long_{split}.txt")}
        for row in lines(VCSUM / "overall_context.txt"):
            if row["av_num"] not in selected:
                continue
            pairs = [
                ("".join(values), "发言人" + str(who))
                for values, who in zip(row["context"], row["speaker"], strict=True)
            ]
            keep = [(text, who) for text, who in pairs if text.strip()]
            yield (
                json.dumps(row, ensure_ascii=False),
                "\n".join(t for t, _ in keep),
                [n for _, n in keep],
                len(pairs) - len(keep),
            )
    elif corpus == "bank":
        from scripts.public_eval.sources import BANK_CITIES

        for part in BANK_ORIGINAL:
            for row in lines(DATA / f"meetingbank-{part}.json"):
                if row["uid"].split("_")[0] in BANK_CITIES[split]:
                    yield json.dumps(row, ensure_ascii=False), row["transcript"], None, 0
    else:
        for path in sorted((DATA / "QMSum/data" / DOMAINS[corpus] / SPLITS[split]).glob("*.json")):
            text = path.read_text(encoding="utf-8")
            raw = json.loads(text)["meeting_transcripts"]
            used = [turn for turn in raw if turn["content"].strip()]
            yield (
                text,
                "\n".join(t["content"] for t in used),
                [t["speaker"].strip() or None for t in used],
                len(raw) - len(used),
            )


def audit(split):
    scores = {}
    for corpus in (*DOMAINS, "bank", "vcsum"):
        counts = Counter()
        for content, text, names, empty in raw_inputs(corpus, split):
            counts["records"] += 1
            counts["empty_source_turns"] += empty
            try:
                m, parts = normalize(Intake(parts=[{"format": "json", "content": content}]))
            except (SourceError, ValidationError) as exc:
                counts[getattr(exc, "code", "invalid_request")] += 1
                continue
            counts["accepted"] += 1
            counts["exact_text"] += m.transcript == text
            if names is not None:
                counts["exact_speakers"] += [s.speaker for s in m.segments] == names
            counts["reported_skips"] += sum(p.get("skipped_blank", 0) for p in parts)
        scores[corpus] = dict(counts)
    return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--split", choices=tuple(SPLITS), default="dev")
    parser.add_argument("--frozen")
    args = parser.parse_args()
    if not args.run.isalnum() or (args.split == "test" and args.frozen != fingerprint()):
        parser.error("use an alphanumeric run name and freeze the selected code before testing")
    packet = {
        "code": fingerprint(),
        "split": args.split,
        "format": "single_source_json",
        "scores": audit(args.split),
    }
    out = HOME / "runs" / args.run
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"intake-{args.split}.json").open("x", encoding="utf-8") as f:
        json.dump(packet, f, indent=2)
    print(packet)


if __name__ == "__main__":
    main()
