"""Offline audit of the value of conditional retrieval. Ships no queries or meeting text."""

import argparse
import json
from collections import Counter

from scripts.public_eval.blind_sources import PUBLIC, load
from scripts.public_eval.blind_topics import CORPUS, SERIES
from scripts.public_eval.tool_frontier import summary

OUT = PUBLIC / "tool-value.json"
TIMELINE = {
    "before": [
        "old_1",
        "old_2",
        "old_3",
        "recent_1",
        "recent_2",
        "older_1",
        "older_2",
        "combined_1",
    ],
    "after": [
        "adaptive_1",
        "adaptive_2",
        "adaptive_3",
        "recent_1",
        "recent_2",
        "older_1",
        "older_2",
        "combined_1",
        "ends_1",
    ],
}
HOPS = {
    "hops": [
        f"{name}_{budget}"
        for name in ("ordered", "ranked", "batched", "agent")
        for budget in (2, 3)
    ],
    "final-hops": [
        f"{name}_{budget}" for name in ("batched", "preselected", "agent") for budget in (2, 3)
    ],
}
COMPARISONS = {
    "timeline": [
        ("before.old_3", "after.recent_2"),
        ("before.combined_1", "after.combined_1"),
        ("after.recent_1", "after.adaptive_1"),
        ("after.older_1", "after.adaptive_1"),
        ("after.recent_2", "after.adaptive_2"),
        ("after.combined_1", "after.adaptive_2"),
        ("after.combined_1", "after.ends_1"),
    ],
    "tickets": [
        ("hops.ordered_3", "hops.ranked_3"),
        ("hops.ranked_3", "hops.agent_3"),
        ("hops.agent_2", "final-hops.agent_2"),
        ("final-hops.batched_2", "final-hops.agent_2"),
        ("final-hops.preselected_3", "final-hops.agent_3"),
        ("final-hops.agent_2", "final-hops.agent_3"),
    ],
}


def diff(first, second):
    if first.keys() != second.keys():
        raise ValueError("different question set")
    x = Counter()
    for k, v in first.items():
        other = second[k]
        if v["category"] != other["category"] or any(len(r["ms"]) != 3 for r in [v, other]):
            raise ValueError("sampling changed")
        a, b = v["flags"], other["flags"]
        x.update(
            n=1,
            gained=int(a["success"] < b["success"]),
            lost=int(a["success"] > b["success"]),
            fewer_steps=int(a["steps"] > b["steps"]),
            more_steps=int(a["steps"] < b["steps"]),
            calls_saved=a["steps"] - b["steps"],
            fewer_reads=int(
                a.get("opened", a.get("documents")) > b.get("opened", b.get("documents"))
            ),
        )
    return dict(x)


def build():
    data = {}
    for name, sets, splits in (("timeline", TIMELINE, SERIES), ("tickets", HOPS, ("dev", "test"))):
        data[name] = {}
        for split in splits:
            methods = {}
            rows = {}
            for phase, arms in sets.items():
                for arm in arms:
                    path = CORPUS / f"{phase}-{split}-{arm}.json"
                    rec = load(path)
                    key = phase + "." + arm
                    methods[key] = rec["summary"]
                    rows[key] = rec["rows"]
                    if name == "timeline" and phase == "after":
                        timed = load(CORPUS / f"timing-{split}-{arm}.json")
                        if any(
                            timed["rows"][k]["flags"] != r["flags"]
                            or timed["rows"][k]["trace"] != r["trace"]
                            for k, r in rec["rows"].items()
                        ):
                            raise ValueError("timing replay changed the behavior")
                        verified = summary(timed["rows"])
                        if verified != timed["summary"]:
                            raise ValueError("incorrect replay median")
                        methods[key]["no_generation"] = {
                            k: verified[k] for k in ("p50_ms", "p95_ms")
                        }
                    for r in rec["rows"].values():
                        if len(r["trace"]) > int(arm[-1]) or len(r["trace"]) != r["flags"]["steps"]:
                            raise ValueError("wrong budget")
                    if {k: v for k, v in methods[key].items() if k != "no_generation"} != summary(
                        rows[key]
                    ):
                        raise ValueError("counts changed")
            pairs = [{"a": a, "b": b, **diff(rows[a], rows[b])} for a, b in COMPARISONS[name]]
            data[name][split] = {"arms": methods, "paired": pairs}
    return data


def verify(report):
    for name, sets, splits in (("timeline", TIMELINE, SERIES), ("tickets", HOPS, ("dev", "test"))):
        assert set(report[name]) == set(splits)
        for split, info in report[name].items():
            arms = info["arms"]
            assert set(arms) == {phase + "." + a for phase, group in sets.items() for a in group}
            assert len({v["keys"] for v in arms.values()}) == 1
            expected = {"dev": 344, "test": 294, "pfcc": 144, "ppsigs": 144}[split]
            for k, block in arms.items():
                n = block["total"]
                counts = block["counts"]
                assert n == expected and 0 <= counts["success"] <= n and not counts["wrong"]
                assert all(type(v) is int and v >= 0 for v in counts.values())
                assert 0 <= block["p50_ms"] <= block["p95_ms"]
                assert 0 <= counts["steps"] <= int(k[-1]) * n
                assert sum(t["total"] for t in block["groups"].values()) == n
                assert sum(t["success"] for t in block["groups"].values()) == counts["success"]
                if name == "timeline":
                    assert all(
                        block["groups"][v]["total"] == 48 for v in ["repeat", "single", "absent"]
                    )
                    assert counts["prefilter"] == n * (62 if split == "pfcc" else 29)
                    assert counts["opened"] <= counts["prefilter"]
                    if k.startswith("after."):
                        isolated = block["no_generation"]
                        assert 0 <= isolated["p50_ms"] <= isolated["p95_ms"]
                else:
                    assert (
                        counts["questions"] == n
                        and not counts["direct_mismatch"]
                        and not counts["chain_mismatch"]
                    )
                    assert counts["possible"] == (60 if split == "dev" else 38)
                    if "target_count" in counts:
                        assert (
                            counts["independent"]
                            <= counts["targets_displayed"]
                            <= counts["target_count"]
                        )
            assert [(p["a"], p["b"]) for p in info["paired"]] == COMPARISONS[name]
            for pair in info["paired"]:
                a, b = (arms[pair[i]]["counts"] for i in ("a", "b"))
                assert pair["n"] == expected
                assert b["success"] - a["success"] == pair["gained"] - pair["lost"]
                assert a["steps"] - b["steps"] == pair["calls_saved"]
                assert pair["gained"] + pair["lost"] <= pair["n"]
                assert pair["fewer_steps"] + pair["more_steps"] <= pair["n"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    opts = p.parse_args()
    report = build() if opts.write else load(OUT)
    verify(report)
    if opts.write:
        OUT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("Matched source identities, budgets, direction of changes and unique multi-hop evidence.")
