"""Test whether successive answer paragraphs support the same Chinese question.

This development study uses no original question turns, answer boundaries,
speaker roles, answer text labels or speaker names in the ranking function.
"""

import argparse
import re
from collections import Counter

from meeting_agent.studio.evidence import EvidenceIndex, focused_text, terms
from scripts.public_eval.collect import HOME
from scripts.public_eval.negative_controls import controls
from scripts.public_eval.press import meetings
from scripts.public_eval.score import build
from scripts.public_eval.summarize import write

_START = re.compile(
    r"^(?:(?:感谢|谢谢).{0,12}(?:关注|提问|问题)|谢谢[。，]|(?:这个问题|关于.{1,10}的问题)|我来回答)"
)


def make_groups(turns):
    sections = []
    length = 0
    for i, t in enumerate(turns):
        if (
            i == 0
            or _START.search(t["text"])
            or t.get("speaker") != turns[i - 1].get("speaker")
            or t.get("part") != turns[i - 1].get("part")
            or length >= 3200
        ):
            sections.append([])
            length = 0
        sections[-1].append(i)
        length += len(t["text"])
    return sections


class Study:
    def __init__(self, r):
        self.doc, self.mapping = build(r)
        self.turns = self.doc["turns"]
        self.index = EvidenceIndex(self.turns)
        self.groups = make_groups(self.turns)
        self.group_idx = EvidenceIndex(
            [{"text": " ".join(self.turns[i]["text"] for i in group)} for group in self.groups]
        )
        self.gid = {i: g for g, group in enumerate(self.groups) for i in group}

    def predict(self, q):
        idx = self.index
        scores = idx.scores(q, context=0.08, people=1, phrases=0.2)
        order = [i for i in sorted(range(len(scores)), key=lambda i: -scores[i]) if scores[i] > 0]
        if not order:
            return []
        parent = self.group_idx
        group_scores = parent.scores(q, phrases=0.2)
        scaled = [score / max(1e-8, max(group_scores)) for score in group_scores]
        ratios = []
        for alpha in (0, 0.25, 0.5, 0.75, 1):
            mixed = sorted(
                order,
                key=lambda i: (
                    -((1 - alpha) * scores[i] / scores[order[0]] + alpha * scaled[self.gid[i]])
                ),
            )
            ratios.append([self.mapping[self.turns[i]["id"]] for i in mixed[:5]])
        strength = idx.support(q, order)
        secondary = parent.support(
            q, sorted(range(len(group_scores)), key=lambda i: -group_scores[i])
        )
        keys = set(terms(focused_text(q) or q))
        best = self.gid[order[0]]
        out = {
            "mass": strength,
            "block_mass": secondary,
            "match": len(set(parent.tf[best]) & keys),
            "cover": len(keys & set(parent.tf[best])) / max(1, len(keys)),
            "margin": (max(scaled) - sorted(scaled)[-2] if len(scaled) > 1 else 0),
            "eligible": sum(bool(_START.search(t["text"])) for t in self.turns) >= 2
            and len(q) >= 30,
            "positions": ratios,
        }
        return out


def gather(split):
    corpus = list(meetings(split, with_questions=False))
    fits = [Study(r) for r in corpus]
    rows = []
    for r, study in zip(corpus, fits, strict=True):
        for q in r.queries:
            a, b = q.spans[0]
            item = study.predict(q.question)
            if item:
                item["gold"] = [a, b]
                rows.append(item)
    for i, j, k in controls(corpus):
        row = fits[k].predict(corpus[i].queries[j].question)
        if row:
            rows.append({**row, "gold": None})
    return rows


def grade(rows, arm, rule):
    c = Counter()
    for r in rows:
        positive = r["gold"] is not None
        valid = r["mass"] >= 0.27
        if r["eligible"]:
            valid = rule(r, valid)
        if not positive:
            c.update(controls=1, rejected=int(not valid))
            continue
        c["questions"] += 1
        if not valid:
            c["abstained"] += 1
            continue
        order = r["positions"][arm if r["eligible"] else 0]
        a, b = r["gold"]
        c["top1"] += a <= order[0] <= b
        c["top5"] += any(a <= v <= b for v in order)
    return dict(c)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", choices=["train", "dev"], required=True)
    args = p.parse_args()
    rows = gather(args.split)
    result = {}
    for i in range(5):
        result[str(i)] = grade(rows, i, lambda r, v: v)
    for i in [0, 2]:
        for m in [3, 4, 6, 8, 10, 12, 15, 18]:
            for gap in [0, 0.12, 0.22, 0.32, 0.45]:
                result[f"pass-{i}-{m}-{gap}"] = grade(
                    rows,
                    i,
                    lambda r, v, m=m, gap=gap: v or (r["match"] >= m and r["margin"] >= gap),
                )
    write(HOME / "runs" / f"groups-{args.split}.json", result)
    print(list(result.items())[:5])
    print(
        sorted(
            [
                (k, v["top1"], v["top5"], v["rejected"])
                for k, v in result.items()
                if v["rejected"] >= result["0"]["rejected"] - 2
            ],
            key=lambda x: -x[1],
        )[:10]
    )
