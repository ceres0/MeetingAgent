"""Local blind re-reading. No model calls, network, or changes to archived labels."""

import argparse
from collections import Counter
from pathlib import Path

from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.exchange_assessment import category
from scripts.public_eval.exchange_wire import GRADE, HOME, canonical, load, panel, save, sha
from scripts.public_eval.semantic_report import agreement


def pack(rows):
    items = [{k: r[k] for k in ("turns", "refs", "claim")} for r in rows]
    return {"schema": 1, "fingerprint": sha(canonical(items)), "entries": items}


def prepared():
    hashes, items = panel("test")
    require(hashes == load(GRADE)["generations"], "not the signed outputs")
    records = {}
    for i, (row, group) in enumerate(items):
        for j, (_, _, status, refs, claim) in enumerate(group):
            if status != "ok":
                continue
            k = sha(canonical(["independent", row[0], claim, sorted(refs)]))
            item = records.setdefault(
                k, {"turns": row[-1], "refs": sorted(refs), "claim": claim, "rows": []}
            )
            item["rows"].append(4 * i + j)
    return [records[k] for k in sorted(records)]


def votes(slate, result):
    require(
        isinstance(result, dict)
        and set(result) == {"fingerprint", "marks"}
        and result["fingerprint"] == slate["fingerprint"],
        "different packet",
    )
    answers = result["marks"]
    require(isinstance(answers, list) and len(answers) == len(slate["entries"]), "incomplete")
    out = []
    for row, v in zip(slate["entries"], answers, strict=True):
        require(isinstance(v, dict) and set(v) == {"code", "basis", "refs"}, "invalid fields")
        t, b, ids = v["code"], v["basis"], v["refs"]
        require(
            t in {"A", "U", "T", "C", "S", "O"}
            and b in ({"A"} if t == "A" else {"U"} if t == "U" else {"D", "I"}),
            "incomplete label",
        )
        require(
            isinstance(ids, list)
            and ids
            and all(type(i) is int and 1 <= i <= len(row["turns"]) for i in ids)
            and sorted(set(ids)) == ids,
            "invalid turn selection",
        )
        out.append(v)
    return out


def agreement_record(a, b):
    rec = [
        {"label": category(left["code"]), "other": category(right["code"])}
        for left, right in zip(a, b, strict=True)
    ]
    return agreement(rec) | {
        "type_agree": sum(x["code"] == y["code"] for x, y in zip(a, b, strict=True)),
        "matrix": dict(Counter(t["label"] + t["other"] for t in rec)),
        "intersecting_evidence": sum(
            bool(set(x["refs"]) & set(y["refs"])) for x, y in zip(a, b, strict=True)
        ),
    }


def disputed(a, b):
    return [
        i
        for i, (x, y) in enumerate(zip(a, b, strict=True))
        if x["code"] != y["code"] or x["basis"] != y["basis"] or not set(x["refs"]) & set(y["refs"])
    ]


def results(packets, values):
    from scripts.public_eval.exchange_report import read, verify

    panel_rows = read(verify(), True)
    for p, v in zip(packets, values, strict=True):
        for idx in p["rows"]:
            panel_rows[idx]["label"] = category(v["code"])
    return {
        k: {
            m: measure([r for r in panel_rows if r["arm"] == k], m)
            for m in ("base", "candidate", "balanced", "candidate_strict")
        }
        for k in ("prior", "joint")
    }


def marks(slate, path):
    require(path.stat().st_size < 1_000_000, "oversized rating")
    return votes(slate, load(path))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ratings", nargs=2, type=Path)
    p.add_argument("--adjudication", type=Path)
    args = p.parse_args()
    records = prepared()
    original = pack(records)
    if not args.ratings:
        require(not args.adjudication, "supply the two independent files")
        save(HOME / "independent.json", original)
        print(len(records), "unique answers for local reading")
        return
    first, second = args.ratings
    require(not first.samefile(second), "select two distinct records")
    a, b = marks(original, first), marks(original, second)
    pending = disputed(a, b)
    print("original agreement", agreement_record(a, b), "identical entries", a == b)
    if pending:
        sheet = pack([records[i] for i in pending])
        if not args.adjudication:
            name = "disputed-" + sheet["fingerprint"][:12] + ".json"
            save(HOME / name, sheet)
            print(len(pending), "require a third blind reading", name)
            return
        for i, record in zip(pending, marks(sheet, args.adjudication), strict=True):
            a[i] = record
    print("local re-evaluation only", results(records, a))


if __name__ == "__main__":
    main()
