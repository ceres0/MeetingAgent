"""Check aggregate-only field results. Never read source documents or a user database."""

import re

from scripts.public_eval.field_archive import PUBLIC, path_for
from scripts.public_eval.summarize import load

ARCHIVES = {
    "apa": 152,
    "media": 52,
    "briefing": 111,
    "earlier": 41,
    "history": 23,
    "ir": 68,
    "fed": 57,
    "i18n": 164,
    "hk": 36,
    "hk2": 50,
}


def require(cond, reason):
    if not cond:
        raise ValueError(reason)


def check_sources():
    seen = set()
    for name, count in ARCHIVES.items():
        source = load(PUBLIC / f"{name}.json")
        require(
            set(source) == {"files", "skipped"} and not source["skipped"], "unknown document source"
        )
        require(len(source["files"]) == count, "source inventory")
        for entry in source["files"]:
            require(set(entry) == {"sha256", "url", "split"}, "unexpected source entries")
            path_for(name, entry["url"])
            require(entry["split"] in {"dev", "test", "later"}, "split")
            require(
                re.fullmatch("[0-9a-f]{64}", entry["sha256"]) and entry["sha256"] not in seen,
                "document changed or repeated",
            )
            seen.add(entry["sha256"])
    return len(seen)


def check_qa():
    first = load(PUBLIC / "qa-first.json")
    extra = load(PUBLIC / "qa-extended.json")
    split = load(PUBLIC / "qa-split.json")
    require(first["candidate"] == extra["candidate"] != split["candidate"], "wrong QA versions")
    require(first["baseline"] == extra["baseline"] == split["baseline"], "baseline")
    inputs = {**first["results"], **extra["results"]}
    require(set(inputs) == set(split["results"]), "qa sets")
    for name, row in inputs.items():
        other = split["results"][name]
        require(
            all(row[k] == other[k] for k in ("signature", "source", "skipped")),
            "mismatched evidence",
        )
        for mode in ("standard", "cautious"):
            x, y = row[mode], other[mode]
            require(
                x["before"] == y["before"] and x["selection"] == y["selection"], "QA controls drift"
            )
            for packet in (x, y):
                before = packet["before"]
                after = packet["after"]
                require(
                    all(after[k] == before[k] for k in ("records", "n", "controls")),
                    "question count",
                )
                require(
                    0 <= after["first"] <= after["five"] <= after["n"]
                    and 0 <= after["abstained"] <= after["controls"],
                    "score out of range",
                )
                for k, n in (("first", "n"), ("five", "n"), ("abstained", "controls")):
                    value = packet["differences"][k]
                    if before[n]:
                        require(
                            value["delta"] == round((after[k] - before[k]) / before[n], 6),
                            "incorrect paired delta",
                        )
    return first["candidate"], split["candidate"]


def check_numbers(old, reference):
    report = load(PUBLIC / "numbers.json")
    require(
        report["codes"]["baseline"] == old
        and report["reference_answers"]["codes"] == [reference, report["codes"]["candidate"]],
        "numerical guard versions",
    )
    require(
        sum(row["distinct_originals"] for row in report["inputs"].values()) == 1113,
        "reused originals",
    )
    for label, total in [("numbers", 2646), ("cross-numbers", 487), ("whole-numbers", 385)]:
        seen = 0
        for name, b in report[label]["candidate"].items():
            a = report[label]["baseline"][name]
            count = a["total"]["pairs"]
            require(
                b["total"]["pairs"]
                == count
                == sum(x.get("pairs", 0) for x in b["categories"].values()),
                "unpaired edits",
            )
            require(all(0 <= v <= count for v in b["total"].values()), "numeric count")
            if label == "numbers":
                require(
                    b["total"]["edited_repair"] == b["total"]["edited_exact_repair"],
                    "unexpected inaccurate edit",
                )
                require(not b["total"]["original_numeric"], "numeric control changed")
            seen += count
        require(total == seen, "changed number samples")
    for r in load(PUBLIC / "number-trials.json"):
        require(
            any(
                all(report[k]["signatures"][s] == v for s, v in r["signatures"].items())
                for k in ["numbers", "cross-numbers", "whole-numbers"]
            ),
            "intermediate input drift",
        )


def check_dialogue():
    qa = load(PUBLIC / "compound.json")
    first = load(PUBLIC / "compound-first.json")
    stats = load(PUBLIC / "dialogue.json")
    require(
        qa["candidate"] == stats["after"] and qa["baseline"] == stats["before"],
        "question revisions",
    )
    for name, row in first["results"].items():
        other = qa["results"][name]
        require(
            row["signature"] == other["signature"]
            and row["standard"]["selection"] == other["standard"]["selection"],
            "compound pairing",
        )
    require(
        sum(v["records"] for v in stats["sources"].values()) == stats["groups"] == 354,
        "dialogue count",
    )
    for label in ("before", "after"):
        for metric, counts in stats["counts"][label].items():
            for key, n in counts.items():
                require(
                    sum(v[label][metric].get(key, 0) for v in stats["sources"].values()) == n,
                    "overall dialogue metric",
                )
    for trial in load(PUBLIC / "dialogue-trials.json"):
        for name, counts in trial["counts"].items():
            require(
                all(
                    v.get("n") == stats["sources"][name]["before"][k].get("n")
                    for k, v in counts.items()
                ),
                "modified prompts",
            )
    require(stats["counts"]["after"]["full"]["n"] == 4472, "prompt count")


def check_pdf():
    data = load(PUBLIC / "pdf.json")
    documents = pages = tests = blanks = 0
    for group in ("ir-dev", "ir-test", "fed-dev", "fed-test"):
        files = data[group]["import"]
        qa = data[group]["questions"]
        primary = files["totals"]["paragraphs"]
        require(
            not files["failures"] and files["code"] == qa["code"] == data["code"], "PDF pipeline"
        )
        require(
            files["files"] == qa["files"] == primary["accepted"] == primary["page_match"],
            "PDF page count",
        )
        require(
            files["pages"] == primary["pages"] and primary["retained"] <= primary["grams"],
            "PDF text",
        )
        documents += files["files"]
        pages += primary["pages"]
        controls = len(files["controls"])
        require(
            files["files"] + controls
            == sum(
                r["split"] == group.split("-")[1]
                for r in load(PUBLIC / (group.split("-")[0] + ".json"))["files"]
            ),
            "PDF selection",
        )
        before, after = qa["metrics"]["paste"], qa["metrics"]["paragraphs"]
        require(
            before["n"] == after["n"] and after["first"] <= after["five"] <= after["n"],
            "PDF probes",
        )
        tests += after["n"]
        if "removed" in data[group]:
            block = data[group]["removed"]
            require(
                block["code"] == data["code"]
                and block["counts"]["n"] >= block["counts"]["abstained"],
                "PDF gaps",
            )
            blanks += block["counts"]["n"]
    require([documents, pages, tests, blanks] == [122, 1780, 1912, 228], "PDF coverage")
    for stage in load(PUBLIC / "pdf-trials.json"):
        for g, values in stage["results"].items():
            for kind, entry in values.items():
                require(entry["signature"] == data[g][kind]["signature"], "PDF probe drift")


def check_receipts():
    report = load(PUBLIC / "receipts.json")
    require(
        report["whole"]["code"] == report["after"]
        and report["before"] == load(PUBLIC / "pdf.json")["code"],
        "receipt versions",
    )
    observed = 0
    for value in report["sources"].values():
        a = value["before"]
        b = value["after"]
        for mode, row in b.items():
            require(
                all(row[k] == a[mode][k] for k in ("meetings", "marked", "pairs")),
                "receipt group changed",
            )
            require(row["extracted"] + row.get("review_match", 0) <= row["marked"], "cue overlap")
        require(
            b["human"]["id_match"] == b["unmarked"]["id_match"] == 0,
            "receipts leaked into blind input",
        )
        require(
            b["full"]["id_match"] == b["full"]["pairs"] and b["full"]["automatic_deadline"] == 0,
            "registration fields",
        )
        observed += b["human"]["pairs"]
    counts = report["whole"]["apa"]["counts"]
    require(
        observed == 320 and counts["retry_actions"] == 1 and counts["retry_traces"] == 2,
        "receipt inventory",
    )
    for group, row in report["transfer"]["before"].items():
        after = report["transfer"]["after"][group]
        require(
            row["selection"] == after["selection"] and row["prior_cues"] == after["prior_cues"],
            "lost previous cues",
        )


def check_chronology():
    history = load(PUBLIC / "chronology.json")
    for team in ("i18n", "apa"):
        for result in history.values():
            for field in ("selection", "observations"):
                require(
                    result[team][field] == history["original"][team][field],
                    "different chronological replay",
                )
        before = history["separate"][team]["counts"]
        after = history["final"][team]["counts"]
        require(before["eligible"] == after["eligible"] == after["linked"], "missed task links")
        require(
            after["can_resolve"] <= after["eligible_fields"]
            and not after["unsafe"]
            and not after["unrelated_resolution"],
            "unsupported registration edit",
        )
    require(
        history["original"]["apa"]["counts"]["rejected"] == 4
        and history["separate"]["apa"]["counts"]["separate_reviews"] == 2,
        "independent work confirmation",
    )


if __name__ == "__main__":
    total = check_sources()
    check_numbers(*check_qa())
    check_dialogue()
    check_pdf()
    check_receipts()
    check_chronology()
    print(
        "Field checks passed:",
        total,
        "pinned files, paired QA, numeric controls and original references.",
    )
