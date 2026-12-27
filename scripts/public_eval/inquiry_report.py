"""Publish aggregate tool comparisons only. Default mode needs no meetings or models."""

import argparse
import json
import re
from collections import Counter

from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.inquiry_archive import WORK

REPORT = PUBLIC / "inquiry.json"
ARMS = {
    "tasks": ("fixed", "final"),
    "topics": ("brief", "ordered", "final", "model"),
    "route": ("latest", "local", "model"),
    "route2": ("latest", "local", "model"),
    "route3": ("latest", "local", "model"),
    "gate1": ("local", "hybrid"),
    "gate2": ("local", "hybrid"),
    "gate3": ("latest", "local", "model", "hybrid"),
    **{f"release{n}": ("local", "hybrid") for n in range(1, 4)},
}


def arms(group, split):
    if split == "dev" and group == "topics":
        return (*ARMS[group], "fixed", "first", "adaptive")
    return ARMS[group]


def read(path):
    return json.loads(path.read_text())


def build():
    data = {}
    for group in ARMS:
        data[group] = {}
        for split in ("dev", "test"):
            data[group][split] = {}
            for arm in arms(group, split):
                packet = read(WORK / f"{group}-{split}-{arm}.json")
                summary = packet["summary"]
                if group in {"topics", "tasks"}:
                    totals = Counter()
                    for counts, trace in packet["cases"].values():
                        if len(trace) != counts.get("steps", 0):
                            raise ValueError("wrong tool count")
                        totals.update(counts)
                    if dict(totals) != summary["counts"]:
                        raise ValueError("incorrect summary")
                else:
                    details = packet["details"]
                    if (
                        len(details) != 64
                        or sum(v[-1] for v in details) != summary["counts"]["hits"]
                    ):
                        raise ValueError("incomplete routing comparison")
                data[group][split][arm] = summary
    data["chat"] = {}
    for source in ("previous", "extra"):
        for scope in ("chat", "strict"):
            data["chat"][source + "_" + scope] = {
                arm: read(WORK.parent / f"{scope}-{source}-{arm}.json")
                for arm in ("initial", "revised")
            }
    return data


def check(data):
    for group in ARMS:
        for split in ("dev", "test"):
            rows = data[group][split]
            assert set(rows) == set(arms(group, split))
            field = "keys" if group in {"tasks", "topics"} else "fingerprint"
            assert len({row[field] for row in rows.values()}) == 1
            for arm, row in rows.items():
                c = row["counts"]
                assert re.fullmatch(r"[a-f0-9]{64}", row[field])
                assert all(type(v) is int and v >= 0 for v in c.values())
                assert 0 <= row["p50_ms"] <= row["p95_ms"]
                if group == "tasks":
                    assert row["task_state_unchanged"] and not c["wrong"] and not c["inferred_done"]
                    assert (
                        c["with_event"] + c["without_event"]
                        == c["questions"]
                        == c["origin"]
                        == (279 if split == "dev" else 50)
                    )
                    assert c["event"] == c["with_event"] and c["no_event_ok"] == c["without_event"]
                    assert c["steps"] <= 5 * c["questions"]
                elif group == "topics":
                    assert row["task_state_unchanged"] and c["questions"] == (
                        344 if split == "dev" else 294
                    )
                    assert c["endpoints"] == c["matched"]
                    if arm == "brief":
                        assert not c["independent"]
                    else:
                        assert c["steps"] <= 3 * c["questions"]
                    assert c["no_eligible"] + c["possible"] == c["questions"]
                    assert c["independent"] <= c["possible"] <= c["linked"] <= c["questions"]
                    assert not c["direct_mismatch"] and not c["chain_mismatch"]
                    if arm == "final":
                        assert (
                            c["independent"] == c["possible"] and c["no_eligible"] == c["no_follow"]
                        )
                        assert not c["repeated_pair"]
                else:
                    assert c["hits"] == c["earliest"] + c["latest"] <= c["total"] == 64
                    assert c["earliest"] <= 32 and c["latest"] <= 32
                    assert c.get("locate_first", 0) + c.get("locate_last", 0) == 64
                    assert c["fallback"] <= c["calls"] <= 64
                    if arm in ("latest", "local"):
                        assert c["calls"] == 0
    for split in ("dev", "test"):
        for n in (1, 2, 3):
            ids = [
                data[group][split]["local"]["fingerprint"]
                for group in [
                    f"gate{n}",
                    f"release{n}",
                    "route3" if n == 2 else "gate3" if n == 3 else "route2",
                ]
            ]
            assert len(set(ids)) == 1
    files = read(PUBLIC / "inquiry-logs.json")["files"]
    assert len(files) == 125
    for source, rows in data["chat"].items():
        before, after = [v["counts"] for v in (rows["initial"], rows["revised"])]
        assert rows["initial"]["fingerprint"] == rows["revised"]["fingerprint"]
        assert (
            before["meetings"] == after["meetings"] == (125 if source.startswith("extra") else 153)
        )
        assert before["queries"] == after["queries"] and before["repeated"] == after["repeated"]
        assert before["paired"] == after["paired"] >= after["context"] >= before["context"]
        for c in (before, after):
            assert (
                c["approved"] + c.get("unapproved", 0) + c.get("no_named_speaker", 0)
                == c["declarations"]
            )
            assert c["found"] <= c["repeated"] <= c["queries"] and c["reported"] == 0
        if source.endswith("strict"):
            assert not after["unexpected"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    results = build() if args.write else read(REPORT)
    check(results)
    if args.write:
        REPORT.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    print(
        "Verified public-only investigation counts, time endpoints, routing pairs and adjacent quotes."
    )
