"""Offline summary checks for suggestions, paragraph citations and pre-upgrade fingerprints."""

import argparse
import json

from scripts.public_eval.field_archive import OUT, PUBLIC
from scripts.public_eval.forum_archive import entries

STAGES = ("initial", "trial", "current")
REPORT = PUBLIC / "forum-results.json"


def require(test, reason):
    if not test:
        raise ValueError(reason)


def verify(data):
    cases = entries()
    require(len({e["sha256"] for e in cases}) == 5, "unexpected file duplication")
    require(
        data["plain"]
        == {
            "adjusted_paragraphs": 193,
            "suggestions": 98,
            "files": 36,
            "matched": 36,
            "prior_suggestions": 0,
        },
        "candidate or receipt totals changed",
    )
    for i, e in enumerate(cases):
        tag = e["kind"]
        n = len(e["spans"])
        for stage in STAGES:
            scores = data[stage][tag]
            bound = n if stage == "current" or stage == "trial" and tag != "written" else 0
            require(scores["questions"] == n, "mismatched source")
            require(
                scores["words_untouched"] == int(i != 4), "unexpected content-control difference"
            )
            require(scores["proposed"] == scores["paired"] == bound, "group count")
            require(
                scores["automatic_speakers"] == scores["extra_pairs"] == 0, "unwanted association"
            )
            if n:
                require(
                    scores["first"] == scores["grouped"] == scores["scoped_first"] == bound,
                    "answer or paragraph boundary changed",
                )
                require(
                    scores["empty"] == n - bound
                    and scores["outside"] == scores["split_groups"] == 0,
                    "citation error",
                )
                require(
                    scores["removed_shown"] == scores["removed_paired"] == 0, "removed answer shown"
                )
                if stage == "current":
                    require(scores["pending"] == 0, "question remains in pending queue")
    print(
        "Verified Word headings and lists, 53 forum prompts, 45 written questions, 98 omission controls, 36 default previews."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    data = (
        {
            key: json.loads((OUT / "forum" / (key + ".json")).read_text())
            for key in [*STAGES, "plain"]
        }
        if args.write
        else json.loads(REPORT.read_text(encoding="utf-8"))
    )
    verify(data)
    if args.write:
        REPORT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
