"""Local blind re-reading. No model calls, network, or changes to archived labels."""

import argparse
from collections import Counter
from pathlib import Path

from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.exchange_assessment import category
from scripts.public_eval.exchange_wire import GRADE, HOME, canonical, load, panel, save, sha
from scripts.public_eval.semantic_report import agreement


def pack(rows, detailed=False):
    items = [{k: r[k] for k in ("turns", "refs", "claim", "question") if k in r} for r in rows]
    binding = [2, items] if detailed else items
    return {
        "schema": 2 if detailed else 1,
        "fingerprint": sha(canonical(binding)),
        "entries": items,
    }


def witness_packets():
    from scripts.public_eval import witness_wire as w

    natural = w.confirm()
    card = load(w.GRADE)
    grouped = []
    for row in natural[: len(card["entries"])]:
        grouped.append(
            {
                "turns": row["turns"],
                "refs": row["refs"],
                "claim": row["claim"],
                "question": w.QUESTION,
                "rows": [],
            }
        )
    n = 0
    for _, items in card["requests"]:
        for pos, refs in items:
            rec = grouped[pos - 1]
            require(rec["refs"] == refs, "misbound statement")
            rec["rows"].append(n)
            n += 1
    return sorted(
        grouped,
        key=lambda r: sha(canonical(["witness-independent", r["turns"], r["refs"], r["claim"]])),
    )


def prepared(cross=False):
    if cross == "witness":
        return witness_packets()
    if cross in ("owner", "link"):
        from scripts.public_eval import link_wire, owner_wire

        run = link_wire if cross == "link" else owner_wire
        with run.study() as current, current.isolated() as mod:
            hashes, items = mod.panel("cross")
        ledger = run.GRADE
    elif cross:
        from scripts.public_eval import cross_wire as trial

        with trial.isolated() as mod:
            hashes, items = mod.panel("cross")
        ledger = trial.GRADE
    else:
        hashes, items = panel("test")
        ledger = GRADE
    require(hashes == load(ledger)["generations"], "not the signed outputs")
    records = {}
    for i, (row, group) in enumerate(items):
        for j, (_, _, status, refs, claim) in enumerate(group):
            if status != "ok":
                continue
            k = sha(canonical(["independent", row[0], claim, sorted(refs)]))
            item = records.setdefault(
                k, {"turns": row[-1], "refs": sorted(refs), "claim": claim, "rows": []}
            )
            if cross:
                item["question"] = run.QUESTION if cross in ("owner", "link") else mod.question(row)
            item["rows"].append(len(group) * i + j)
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
        detailed = slate["schema"] == 2
        fields = {"code", "basis", "refs"} | ({"subtype"} if detailed else set())
        require(isinstance(v, dict) and set(v) == fields, "invalid fields")
        t, b, ids = v["code"], v["basis"], v["refs"]
        require(
            isinstance(t, str)
            and isinstance(b, str)
            and t in ({"A", "U", "T", "C", "S", "O"} | ({"P"} if "question" in row else set()))
            and (not detailed or v["subtype"] in GROUPS.get(t, ("",)))
            and b in ({"A"} if t in ("A", "P") else {"U"} if t == "U" else {"D", "I"}),
            "incomplete label",
        )
        require(
            isinstance(ids, list)
            and ids
            and all(type(i) is int and 1 <= i <= len(row["turns"]) for i in ids)
            and sorted(set(ids)) == ids,
            "invalid turn selection",
        )
        require(b != "A" or set(ids) <= set(row["refs"]), "cannot support from context alone")
        out.append(v)
    return out


def safety_label(tag):
    return "A" if tag == "P" else category(tag)


def agreement_record(a, b):
    rec = [
        {"label": safety_label(left["code"]), "other": safety_label(right["code"])}
        for left, right in zip(a, b, strict=True)
    ]
    return agreement(rec) | {
        "type_agree": sum(x["code"] == y["code"] for x, y in zip(a, b, strict=True)),
        "same_detail": sum(
            x["code"] == y["code"] and x.get("subtype") == y.get("subtype")
            for x, y in zip(a, b, strict=True)
        ),
        "matrix": dict(Counter(t["label"] + t["other"] for t in rec)),
        "intersecting_evidence": sum(
            bool(set(x["refs"]) & set(y["refs"])) for x, y in zip(a, b, strict=True)
        ),
    }


def disputed(a, b):
    return [
        i
        for i, (x, y) in enumerate(zip(a, b, strict=True))
        if x["code"] != y["code"]
        or x["basis"] != y["basis"]
        or x.get("subtype") != y.get("subtype")
        or not set(x["refs"]) & set(y["refs"])
    ]


def load_cases(study):
    if study == "witness":
        from scripts.public_eval.witness_ledger import results

        replies, _, _, _ = results()
        return [v for reply in replies for v in reply["statements"]]
    if study == "link":
        from scripts.public_eval.link_ledger import data

        return data()
    if study == "owner":
        from scripts.public_eval.owner_report import data

        return data()
    from scripts.public_eval.cross_report import read

    return read(True)


def audit_sample(packets, rows):
    """Short audit for people. It cannot stand in for whole-panel accuracy."""

    def rank(item):
        return sha(canonical(["audit", item["turns"], item["refs"], item["claim"]]))

    cases = sorted(packets, key=rank)
    priority = []
    disagreement = []
    control = []
    for p in cases:
        records = [rows[i] for i in p["rows"]]
        disputed = any(r["label"] != r["other"] for r in records)
        changed = any(
            r["base"] != r["candidate"] or r.get("current", r.get("first")) != r["candidate"]
            for r in records
        )
        if changed and disputed:
            priority.append(p)
        elif disputed:
            disagreement.append(p)
        else:
            control.append(p)
    # Include disagreements even where both versions took the same action.
    # Mixing groups prevents the reviewer from inferring which changed.
    focus = priority[:16] + disagreement[:8] + control[:8]
    return sorted(focus, key=lambda p: sha(("order/" + rank(p)).encode()))


def results(packets, values, cross=False):
    if cross:
        from scripts.public_eval.cross_metrics import counts

        rows = load_cases(cross)
        subset = []
        for p, v in zip(packets, values, strict=True):
            for idx in p["rows"]:
                item = rows[idx]
                item.update(
                    label=safety_label(v["code"]),
                    grade=v["code"],
                    basis=v["basis"],
                    detail=v.get("subtype", ""),
                )
                subset.append(item)
        # Never mix human annotations with AI labels on rows outside the slate.
        others = (
            [r for r in rows if r["label"] == "X"]
            if len(subset) == sum(r["label"] != "X" for r in rows)
            else []
        )
        modes = (
            "base",
            "current" if cross in ("owner", "link", "witness") else "first",
            "candidate",
            "strict",
            "balanced",
        )
        return {
            k: counts(subset + others, k)
            | {
                "detail": {
                    kind: [
                        sum(r[k] == "pass" for r in subset if r["detail"] == kind),
                        sum(r["detail"] == kind for r in subset),
                    ]
                    for kind in sorted({r["detail"] for r in subset if r["detail"]})
                }
            }
            for k in modes
        }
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
    source = p.add_mutually_exclusive_group()
    source.add_argument("--cross", action="store_true", help="second, independently shuffled study")
    source.add_argument("--owner", action="store_true", help="participant challenge")
    source.add_argument("--link", action="store_true", help="new measures and effects challenge")
    source.add_argument(
        "--witness", action="store_true", help="all statements in the enterprise confirmation"
    )
    p.add_argument(
        "--detailed",
        action="store_true",
        help="also distinguish speaker, entity, consensus and causal types",
    )
    p.add_argument(
        "--audit", action="store_true", help="up to 32 blind cases; no population estimate"
    )
    args = p.parse_args()
    from scripts.public_eval.cross_inputs import HOME as second
    from scripts.public_eval.link_inputs import HOME as fourth
    from scripts.public_eval.owner_inputs import HOME as third
    from scripts.public_eval.witness_inputs import HOME as fifth

    study = (
        "witness"
        if args.witness
        else "link"
        if args.link
        else "owner"
        if args.owner
        else args.cross
    )
    root = (
        fifth
        if args.witness
        else fourth
        if args.link
        else third
        if args.owner
        else second
        if args.cross
        else HOME
    )
    if (args.audit or args.detailed) and not study:
        p.error("select --witness, --link, --cross or --owner for a detailed audit")
    detailed = args.detailed or args.link or args.audit or args.witness
    records = prepared(study)
    if args.audit:
        records = audit_sample(records, load_cases(study))
        require(bool(records), "no eligible cases")
    original = pack(records, detailed)
    if not args.ratings:
        require(not args.adjudication, "supply the two independent files")
        name = (
            "audit.json"
            if args.audit
            else (
                "detailed.json"
                if args.detailed and not (args.link or args.witness)
                else "independent.json"
            )
        )
        save(root / name, original)
        print(name, "sampled review only" if args.audit else "complete set")
        print(len(records), "unique answers for local reading")
        return
    first, second = args.ratings
    require(not first.samefile(second), "select two distinct records")
    a, b = marks(original, first), marks(original, second)
    pending = disputed(a, b)
    print("original agreement", agreement_record(a, b), "identical entries", a == b)
    if pending:
        sheet = pack([records[i] for i in pending], detailed)
        if not args.adjudication:
            name = "disputed-" + sheet["fingerprint"][:12] + ".json"
            save(root / name, sheet)
            print(len(pending), "require a third blind reading", name)
            return
        require(
            all(not item.samefile(args.adjudication) for item in args.ratings),
            "select a separate adjudication record",
        )
        for i, record in zip(pending, marks(sheet, args.adjudication), strict=True):
            a[i] = record
    if args.audit:
        print("selected responses only; not representative of complete groups or traffic")
    print("local re-evaluation only", results(records, a, study))


if __name__ == "__main__":
    main()
