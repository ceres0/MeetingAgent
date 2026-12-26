"""Aggregate the 1.13 replay with real full/answer-only and source-transfer checks."""

import argparse
from collections import Counter
from pathlib import Path

from scripts.public_eval.bootstrap import PUBLIC, history
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import fingerprint
from scripts.public_eval.summarize import compare, load, validated, write

RUNS = HOME / "runs"


def outcomes():
    frozen = load(PUBLIC / "freeze-coverage.json")
    results = {}
    for split in ("train", "dev", "test", "environment"):
        data = results[split] = {}
        first = None
        for folder, subject in [
            ("comparison111", "initial"),
            ("comparison112", "first_candidate"),
            ("comparison113", "candidate"),
            ("strict113", "cautious"),
        ]:
            if split != "environment" and subject in ("initial", "first_candidate"):
                continue
            info = load(RUNS / folder / f"coverage-{split}.json")
            stamp = "candidate" if subject == "cautious" else subject
            if info["code"] != frozen[stamp]:
                raise ValueError("revision mismatch")
            if first and first != info["selection"]:
                raise ValueError("control drift")
            first = info["selection"]
            data[subject] = info["metrics"]
        data["signature"] = first
    return results


def benchmark():
    cfg = load(PUBLIC / "freeze-coverage.json")
    if fingerprint() != cfg["candidate"]:
        raise ValueError("use the specified release")
    headline = {"code": fingerprint(), "comparisons": outcomes()}
    total = Counter()
    stable = Counter()
    actual = {}
    for corpus, entry in history().items():
        for split, meta in entry["partitions"].items():
            a, b = validated(RUNS / "ship", corpus, split, meta)
            c, d = validated(RUNS / "production", corpus, split, meta)
            if (
                a["code"] != load(PUBLIC / "freeze-next.json")["candidate"]
                or c["code"] != fingerprint()
            ):
                raise ValueError("bad regression pair")
            compare(b, d)
            for old, new in zip(b, d, strict=True):
                total.update(
                    records=1,
                    imported=int("error" not in new),
                    questions=new["queries"],
                    indexed_refs=new.get("refs", 0),
                    unresolved=new.get("unknown_refs", 0),
                    summary_f1_changed=int(old.get("summary_f1") != new.get("summary_f1")),
                    actions_changed=int(
                        old["candidates"]["actions"] != new["candidates"]["actions"]
                    ),
                )
                for u, v in zip(old["qa"], new["qa"], strict=True):
                    if sorted(u["sources"]) != sorted(v["sources"]):
                        stable["membership_changed"] += 1
                        if v["intent"] == "dialogue":
                            stable["new_dialogue_route"] += 1
                    stable["hit5_changed"] += int(u["hit5"] != v["hit5"])
                    stable["hit1_changed"] += int(u["hit1"] != v["hit1"])
            keys = [
                "queries",
                "n_hit1",
                "n_hit5",
                "hit1",
                "hit5",
                "rr5",
                "no_refs",
                "summary_f1",
                "highlight_precision",
                "markers",
                "masked",
                "actions",
                "decisions",
                "query_p50_ms",
            ]
            actual[f"{corpus}-{split}"] = {k: c["stats"][k] for k in keys if k in c["stats"]}
    headline.update(
        replayed_counts=dict(total), question_changes=dict(stable), release_scores=actual
    )
    for split in ("train", "dev", "test"):
        assert (
            load(RUNS / "ship" / f"intake-{split}.json")["scores"]
            == load(RUNS / "production" / f"intake-{split}.json")["scores"]
        )
        if split != "train":
            assert load(RUNS / "ship" / f"controls-{split}.json") == load(
                RUNS / "production" / f"controls-{split}.json"
            )
    headline["intake_and_control_replay_unchanged"] = True
    semantic = {}
    for name in ("academic", "committee", "mot", "vcsum"):
        for split in ("dev", "test"):
            data = history()[name]["partitions"][split]
            a, b = validated(RUNS / "finalCross", name, split, data)
            c, d = validated(RUNS / "productionCross", name, split, data)
            assert a["cross"] and c["cross"] and c["code"] == fingerprint()
            paired = compare(b, d)
            semantic[f"{name}-{split}"] = {
                "hit1": c["stats"]["n_hit1"],
                "hit5": c["stats"]["n_hit5"],
                "n": c["stats"]["queries"],
                "changes": {
                    k: v["improved"] + v["worse"]
                    for k, v in paired.items()
                    if k in {"hit1", "hit5"}
                },
            }
    headline["optional_model_replay"] = semantic
    private = load(RUNS / "production" / "disclosure.json")
    assert (
        private["code"] == fingerprint()
        and private["total"] == load(PUBLIC / "disclosure.json")["total"]
    )
    headline["masking_replay_unchanged"] = True
    practice = load(RUNS / "production" / "journey.json")
    assert practice["code"] == fingerprint()
    headline["application_smoke"] = practice["cases"]
    return headline


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    write(args.out, benchmark())
