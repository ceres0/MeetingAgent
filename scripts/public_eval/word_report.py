"""Validate the structural and query denominators without opening any source document in CI."""

import argparse
import json
from collections import Counter

from scripts.public_eval.field_archive import OUT, PUBLIC
from scripts.public_eval.word_archive import documents

DEST = PUBLIC / "word-reading.json"
STAGES = ("initial", "wide", "current")


def local():
    def load(folder, name):
        return json.loads((OUT / folder / (name + ".json")).read_text(encoding="utf-8"))

    before = load("word", "initial")
    final = load("word", "current")
    if (before["groups"], before["all"]) != (final["groups"], final["all"]):
        raise ValueError("the table experiment changed extraction")
    return {
        "word": final,
        "before": {k: before[k] for k in ("qa", "strict")},
        "queries": {k: load("word", "qa-" + k) for k in ("initial", "paired", "current")},
        "typed": {
            s: {k: load("typed-reading", k + "-" + s) for k in STAGES} for s in ("dev", "replay")
        },
    }


def require(value, reason):
    if not value:
        raise ValueError(reason)


def verify(report):
    docs = list(documents())
    require(len(docs) == 31 and len({d["sha256"] for d in docs}) == 31, "corpus")
    word = report["word"]
    sums = Counter()
    for name, row in word["groups"].items():
        require(row["files"] == sum(d["id"].startswith(name + "-") for d in docs), "group size")
        sums.update(row)
    require(dict(sums) == word["all"], "overall counts")
    require(
        sums["files"] == sums["converted_complete"] == sums["restored_complete"] == 31, "round trip"
    )
    require(sums["files_with_tables"] == 19 and sums["plain_complete"] == 12, "plain comparator")
    require(
        sums["restored_chars"] == sums["reference_chars"] == 288431
        and sums["plain_chars"] == 254891,
        "character agreement",
    )
    require(
        sums["rows"] == sums["row_matches"] == 493
        and sums["cell_slots"] == 2508
        and sums["extra_slots"] == 0,
        "table coverage",
    )
    require(
        sums["restored_slots"] == sums["paragraph_slots"] + sums["cell_slots"] == 5185,
        "source coverage",
    )
    require(
        sums["automatic_names"] == sums["automatic_times"] == 0
        and sums["short_link"] == word["groups"]["phila"]["short_link"] == 3,
        "source signals",
    )
    for mode in ("qa", "strict"):
        a, b = report["before"][mode], word[mode]
        require(
            a["rows"] == b["rows"] == 23 and a["empty"] == 20 and a["question_instead"] == 3,
            "query baseline",
        )
        require(a["first"] == 0 and b["first"] == 23 and b["other_row"] == 0, "answer cell")
    query = report["queries"]
    for key in ("initial", "paired", "current"):
        x = query[key]
        start = key == "initial"
        require(
            x["split_rows"] == (2 if start else 0)
            and x["pending_question_entries"] == (31 if start else 0),
            "chapter and summary",
        )
        require(x["paired"] == (0 if start else 23), "paired records")
        for q, item in x["queries"].items():
            require(item["probes"] == 23 and not item["any_outside_scope"], "query subset")
            if q == "unrelated":
                require(item["shown"] == (0 if key == "current" else 23), "invalid number requests")
            elif not start and (key == "current" or q in ("original", "chapter")):
                require(item["first"] == 23 and not item["outside_answer"], "source location")
            else:
                require(item["first"] == 0, "initial score")
    for name, versions in report["typed"].items():
        dev = name == "dev"
        require(len({versions[k]["signature"] for k in STAGES}) == 1, "prompt alignment")
        base, trial, final = [versions[k]["stats"] for k in STAGES]
        require(
            [v["strict_first"] for v in [base, trial, final]]
            == ([71, 51, 71] if dev else [316, 207, 314]),
            "strict trade-off",
        )
        for v in (base, trial, final):
            require(
                v["files"] == (70 if dev else 284) and v["all_questions"] == (653 if dev else 3819),
                "population",
            )
            require(
                v["eligible"] == (92 if dev else 480)
                and v["default_first"] == (89 if dev else 453),
                "selection",
            )
            require(
                v["strict_first"] + v["strict_wrong"] + v["strict_empty"] == v["eligible"],
                "strict references",
            )
            require(
                v["control_same"]
                == v["control_missing"]
                == v["control_changed"]
                == (103 if dev else 568),
                "paired controls",
            )
            require(v["control_same_warned"] == 0, "positive control")
        for t in ("amount", "calendar"):
            require(
                base[t + "_absent"] == final[t + "_absent"] == final[t + "_absent_warned"],
                "missing terms",
            )
            require(
                final[t + "_present_warned"] == 0 and base[t + "_absent_warned"] == 0,
                "visible controls",
            )
        require(
            final["control_changed_warned"]
            == final["control_missing_warned"]
            == final["control_changed"],
            "isolated checks",
        )
        require(final["strict_wrong"] == 0, "out of span")
    print("Verified 31 DOCX files, 23 answer rows and 572 real questions with quantities.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = local() if args.write else json.loads(DEST.read_text(encoding="utf-8"))
    verify(data)
    if args.write:
        DEST.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
