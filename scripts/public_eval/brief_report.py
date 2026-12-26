"""Validate denominators, fingerprints, citation limits and negative controls without any sources."""

import argparse
import json

from scripts.public_eval.brief_issues import REV
from scripts.public_eval.brief_topics import COUNTS, FIELDS, MANIFEST, RECORDS, Y, sha
from scripts.public_eval.community_archive import PUBLIC

REPORT = PUBLIC / "brief-history.json"


def read(name):
    return json.loads((RECORDS / (name + ".json")).read_text("utf-8"))


def require(test):
    if not test:
        raise ValueError("unexpected briefing measurements")


def measured(prefix, split, names):
    rows = {}
    for label, arms in names.items():
        for arm in arms:
            k = f"{label}-{arm}"
            rows[k] = read(f"{prefix}{label}-{split}-{arm}")
    return rows


def gather():
    data = {}
    for split in COUNTS:
        labels = {
            "old": ["original", "manual"],
            "linked": ["selected", "broader"],
            "product": ["selected", "recent", "broader"],
        }
        if split == "dev":
            labels["fields"] = ["selected", "recent", "broader"]
        topics = measured("", split, labels)
        issue_labels = {k: ["broader", "scoped"] for k in ("fields", "linked", "product")}
        issue_labels["old"] = ["original", "manual"]
        issues = measured("issues-", split, issue_labels)
        data[split] = {"topics": topics, "issues": issues}
    data["batches"] = {stage: read(f"batches-{stage}") for stage in ("first", "final")}
    return data


def chinese(records, split):
    first = records["old-original"]
    n = COUNTS[split]
    for k, v in records.items():
        require(v["topics"] == first["topics"])
        require(v["manifest"] == sha(MANIFEST) and v["annual"] == sha(Y))
        require(v["meetings"] == 136)
        c = v["counts"]
        require(c["questions"] == c["title"] == n)
        require(n <= c["reviewed"] <= 24 * n and c["displayed"] <= 12 * n)
        require(0 <= c["first_source"] <= c["source"] <= c["selected"] <= n)
        for f in FIELDS:
            require(c[f] == first["counts"][f])
            require(0 <= c[f + "_visible"] <= c[f + "_linked"] <= min(c[f], c["source"]))
        if k.endswith(("-manual", "-selected")):
            require(c["reviewed"] == c["selected"] == n)
        if k.endswith(("-original", "-recent")):
            require(c["reviewed"] == 12 * n)
    for k in ("product-selected", "product-broader"):
        c = records[k]["counts"]
        require(all(c[f + "_visible"] == c[f] for f in FIELDS))
    require(records["product-recent"]["counts"]["selected"] == first["counts"]["selected"])
    return n


def international(records, split, stamp):
    expected = {"dev": (889, 274, 1483), "test": (782, 258, 1374)}[split]
    n, r, links = expected
    for k, row in records.items():
        require(row["source"] == REV and row["fingerprint"] == stamp)
        v = row["inventory"]
        require(
            v == records["old-original"]["inventory"] and v["files"] == 870 and v["duplicate"] == 8
        )
        require(v["groups"] == 19 and v["linked"] == 609 and not v["missing_in_import"])
        c = row["counts"]
        require((c["questions"], c["repeated"], c["records"]) == expected)
        require(n <= c["selected"] <= 24 * n and c["rows"] <= 12 * n)
        require(c["rows"] == c["valid"] + c.get("unsupported", 0))
        require(0 <= c["both_visible"] <= c["both"] <= r)
        require(0 <= c["latest_visible"] <= c["latest"] <= c["latest_selected"] <= n)
        require(0 <= c["oldest_visible"] <= c["first"] <= c["first_selected"] <= n)
        require(0 <= c["visible"] <= c["any_link"] <= n)
        require(c["all_visible"] <= c["all_links"] <= links)
        if k.endswith("-scoped"):
            require(c["selected"] == n and c["both"] == 0)
        if k == "old-manual":
            require(c["selected"] == n + r)
    c = records["product-broader"]["counts"]
    require(c["latest_visible"] == n == c["oldest_visible"] and c["both_visible"] == r)
    require(c.get("unsupported", 0) == c.get("short_only", 0) and not c.get("same_number"))
    require(records["product-scoped"]["counts"]["latest_visible"] == n)
    return expected


def validate(data):
    stamp = data["dev"]["issues"]["old-original"]["fingerprint"]
    totals = [0] * 4
    for split in COUNTS:
        zh = chinese(data[split]["topics"], split)
        n, r, links = international(data[split]["issues"], split, stamp)
        totals = [a + b for a, b in zip(totals, (zh, n, r, links), strict=True)]
        for stage, row in data["batches"].items():
            require(row["source"] == REV and row["fingerprint"] == stamp)
            c = row[split]
            require(c["targets"] == n and c["first"] == c["latest"] == n)
            require(c["repeated"] == c["both"] == r and c["total"] == links)
            require(0 <= c["visible"] <= links and not c.get("other"))
            require(c["batches"] * 6 >= n and c["maximum"] <= c["batches"])
            for control in ("truncated", "wrong_repository"):
                require(c[control] > 0 and not c[control + "_returned"])
            if stage == "final":
                require(c["visible"] + c["additional"] == c["after_drill"] == links)
                require(0 < c["offers"] <= c["requests"])
                for key, count in data["batches"]["first"][split].items():
                    require(c[key] == count)
    require(totals == [723, 1671, 532, 2857])
    return totals


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = gather() if args.write else json.loads(REPORT.read_text("utf-8"))
    totals = validate(data)
    if args.write:
        REPORT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("verified matched titles, identifiers, repeated identifiers and linked records", totals)


if __name__ == "__main__":
    main()
