"""Compare visible, line-level follow-up suggestions using frozen, pre-prediction judgments."""

import argparse
import hashlib
import json
import statistics
from collections import Counter, defaultdict
from math import ceil

from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.commitment_sample import DEST, LABELS, inventory, sources


def cases():
    selected, _ = inventory()
    if (
        hashlib.sha256(LABELS.read_bytes()).hexdigest()
        != "ef4f2bf33e76e5cf9c7cc5a39b77bc2c616c4b1c7619b632105decbb1483e74e"
    ):
        raise ValueError("changed annotation set")
    tags = json.loads(LABELS.read_text())
    by_key = defaultdict(list)
    for split in ("dev", "review"):
        subset = {k: v for k, v in selected.items() if v[0] == split}
        signature = hashlib.sha256(json.dumps(subset, sort_keys=True).encode()).hexdigest()
        if signature != tags[split]["sample"]:
            raise ValueError("sample mismatch")
        for i, (key, label) in enumerate(
            zip(sorted(subset), "".join(tags[split]["labels"]), strict=True), 1
        ):
            _, _, oid, line = selected[key]
            by_key[oid].append((i, line, label))
    return by_key


def material(text, fold=None):
    source, parts = normalize(
        Intake(parts=[{"name": "record.md", "format": "speaker_md", "content": text}])
    )
    d = document(source.model_dump(), parts, [])
    if fold:
        for t in d["turns"]:
            t["text"] = fold(t["text"])
            # A diagnostic copy only. The caller never saves this transformed view.
            t["quote"] = fold(t["quote"])
    return d


def predictions(doc, *, expanded=False):
    summary = local_minutes(doc)
    by_id = {t["id"]: t for t in doc["turns"]}
    actions = {}
    review = {}
    for entry in summary["actions"]:
        for ref in entry["refs"]:
            source = by_id[ref]
            actions[source["source_line"]] = entry
    for kind in (
        "review_cues",
        "request_cues",
        "recording_checks",
        "written_checks",
        "followup_cues",
    ):
        for entry in summary.get(kind, []):
            t = by_id[entry["ref"]]
            if "start" in entry and "quote" in entry:
                if t["text"][entry["start"] : entry["end"]] != entry["quote"]:
                    raise ValueError("bad highlight")
            if t["source_line"] not in actions:
                review[t["source_line"]] = entry.get("kind", kind)
    if expanded:
        for t in summary.get("followup_extra", []):
            row = by_id[t["ref"]]
            if row["text"][t["start"] : t["end"]] != t["quote"]:
                raise ValueError("changed source highlight")
            if row["source_line"] not in actions:
                review[row["source_line"]] = t["kind"]
    return actions, review


def aggregate(rows):
    result = {}
    for key in ("actions", "review", "combined"):
        counts = [v[key] for v in rows]
        result[key] = {
            "total": sum(counts),
            "active": sum(n > 0 for n in counts),
            "median": statistics.median(counts),
            "p95": sorted(counts)[ceil(len(counts) * 0.95) - 1],
            "max": max(counts),
        }
    return result


def run(label, fold, split):
    lookup = cases()
    summary = defaultdict(list)
    details = defaultdict(dict)
    full = defaultdict(Counter)
    for block, oid, body in sources(Counter()):
        if split not in ("all", block):
            continue
        d = material(body, fold)
        hard, soft = predictions(d, expanded=label in {"expanded", "restricted-plus"})
        summary[block].append(
            {"actions": len(hard), "review": len(soft), "combined": len(hard) + len(soft)}
        )
        full[block].update(files=1, owners=sum(bool(a.get("owner")) for a in hard.values()))
        for i, location, tag in lookup[oid]:
            strength = "action" if location in hard else "review" if location in soft else "none"
            row = {"label": tag, "channel": strength}
            if strength == "action":
                row["prefill"] = bool(hard[location].get("owner"))
            elif strength == "review":
                row["reason"] = soft[location]
            details[block][i] = row
        if len(summary[block]) % 80 == 0:
            print(block, len(summary[block]), flush=True)
    for group, rows in details.items():
        if len(rows) != 250:
            raise ValueError("insufficient labels")
        population = Counter(v["label"] for v in rows.values())
        c = Counter(v["label"] + "_" + v["channel"] for v in rows.values())
        c["owner_prefilled"] = sum(bool(v.get("prefill")) for v in rows.values())
        data = {
            "size": dict(population),
            "coverage": dict(c),
            "burden": aggregate(summary[group]),
            "observed": dict(full[group]),
            "predictions": [rows[k] for k in sorted(rows)],
        }
        path = DEST / f"signals-{label}-{group}.json"
        encoded = json.dumps(data, sort_keys=True, indent=2) + "\n"
        if label in ("original", "convert") and path.exists() and encoded != path.read_text():
            raise ValueError("reference was modified")
        path.write_text(encoded)
        print(label, group, c, data["burden"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "label",
        choices=[
            "original",
            "convert",
            "lead",
            "bounded",
            "restricted",
            "restricted-plus",
            "final",
            "expanded",
        ],
    )
    parser.add_argument("--split", choices=["dev", "review", "all"], default="all")
    opt = parser.parse_args()
    fold = None
    if opt.label == "convert":
        from importlib.metadata import version

        from opencc import OpenCC

        if version("opencc") != "1.4.2":
            raise ValueError("unexpected conversion data")
        fold = OpenCC("t2s").convert
    run(opt.label, fold, opt.split)


if __name__ == "__main__":
    main()
