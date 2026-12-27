"""Use existing published questions, test punctuation loss and valid citations separately."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from meeting_agent.studio.meaning import meaning_issue
from scripts.public_eval.field_dialogue import SOURCES
from scripts.public_eval.field_qa import corpus
from scripts.public_eval.sources import digest

FILE = Path(__file__).resolve().parents[2] / "docs/studio/field-validation/question-claims.json"
QUESTION = re.compile(r"[^。！？!?；;\n]{6,140}[？?]")
POLAR = re.compile("是否|能否|可否|有沒有|有没有|会不会|會不會|[吗嗎呢][？?]$")
FLIP = {
    "是否": "",
    "能否": "能",
    "可否": "可",
    "有沒有": "有",
    "有没有": "有",
    "会不会": "会",
    "會不會": "會",
}
TERMS = re.compile(r"(?:是否|能否|可否|有沒有|有没有|会不会|會不會|[吗嗎呢]$)")


def inputs():
    seen = set()
    for name in SOURCES:
        recs, _ = corpus(name)
        for d in recs:
            for q in d.queries:
                matches = [
                    m[0].strip() for m in QUESTION.finditer(q.question) if POLAR.search(m[0])
                ]
                if not matches:
                    continue
                raw = matches[-1]
                if raw in seen:
                    continue
                seen.add(raw)
                altered = TERMS.sub(lambda m: FLIP.get(m[0], ""), raw[:-1]) + "。"
                answer = next(
                    (
                        s.strip() + "。"
                        for a, b in q.spans
                        for i in range(a, b + 1)
                        for s in re.split("[。？！？!]", d.turns[i][1])
                        if 10 <= len(s.strip()) <= 140
                    ),
                    None,
                )
                yield name, d.uid, raw, altered, answer


def measure():
    sig = []
    sources = set()
    counts = Counter()
    for name, uid, q, claim, answer in inputs():
        sig.append([name, uid, q, claim, answer])
        sources.add(uid)
        counts.update(
            questions=1,
            changed=bool(meaning_issue(claim, [q])),
            question_quoted=bool(meaning_issue(q, [q])),
            unchanged_punctuation_only=bool(meaning_issue(q[:-1] + "。", [q], decision=True)),
        )
        if answer:
            counts.update(
                answer_pairs=1,
                answer_with_question=bool(meaning_issue(answer, [q, answer])),
                answer_quoted=bool(meaning_issue(answer, [answer])),
            )
    return {
        "counts": dict(counts),
        "records": len(sources),
        "input": digest(json.dumps(sig, ensure_ascii=False)),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--measure", choices=["before", "after", "release"])
    opts = p.parse_args()
    report = json.loads(FILE.read_text()) if FILE.exists() else {}
    if opts.measure:
        stats = measure()
        if opts.measure in report and report[opts.measure] != stats:
            raise ValueError("keep the original comparison")
        report[opts.measure] = stats
        FILE.write_text(json.dumps(report, indent=2) + "\n")
    if "after" in report or not opts.measure:
        assert report["after"]["input"] == report["before"]["input"]
        a, b = (report[v]["counts"] for v in ("before", "after"))
        assert a["questions"] == b["questions"] >= b["changed"] > a["changed"]
        assert a["answer_pairs"] == b["answer_pairs"] and not b["answer_quoted"]
        assert not b["question_quoted"]
        if "release" in report:
            assert report["release"] == report["after"]
    print(report)
