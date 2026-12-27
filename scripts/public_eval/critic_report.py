"""Extra review beyond a fixed guard. All materials and model responses stay local."""

import argparse
import json
import statistics
import time
from collections import Counter

from scripts.public_eval.blind_nli import model
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.critic_pair import question
from scripts.public_eval.pair_generate import ARMS, BATCHES, digest_answers, records

OUT = PUBLIC / "critic-checks.json"
BATCH = BATCHES["council"]
SCREEN = WORK / "council-screen.json"
DEVELOPMENT = ("pilot", "transfer")
MODELS = ("small", "large")
LIMIT = 0.10


def screen():
    if SCREEN.exists():
        raise ValueError("preserve screening scores")
    digest = digest_answers(BATCH)
    if load(BATCH.reviews)["output"] != digest:
        raise ValueError("freeze the reading before scoring")
    base = {row["key"]: row for row in load(BATCH.decisions("release"))}
    net = model("int8")
    scores = {}
    flagged = []
    for _, key, _, _, source, pair in records(BATCH):
        for arm, _, status, claim in pair:
            x = base[key][arm]
            if status != "ok" or not x["pass"] or x["copy"]:
                continue
            tick = time.perf_counter()
            vector = net.score([source], claim)
            if vector is None:
                raise ValueError("unscored quote")
            scores[key + arm] = [vector, round(1000 * (time.perf_counter() - tick), 3)]
            if vector[0] < LIMIT:
                flagged.append(key + arm)
    SCREEN.write_text(json.dumps({"output": digest, "scores": scores, "flagged": sorted(flagged)}))
    print("screened", len(scores), "second opinions", len(flagged))


def audit(stage, which):
    data = load(WORK / f"{stage}-elect-{which}.json")
    if data["prompt"] != sha(str(question("", "", "AB")).encode()):
        raise ValueError("changed examples")
    votes = data["votes"]
    timed = [v[1] for v in votes.values()]
    result = {
        "votes": len(votes),
        "p50_ms": round(statistics.median(timed), 2) if timed else None,
        "forward_passes": 2 * len(votes),
    }
    groups = {}
    if stage in DEVELOPMENT:
        nli = load(WORK / f"{stage}-int8.json")
        if nli["generations"] != data["input"] or nli["rows"].keys() != votes.keys():
            raise ValueError("unmatched NLI and forced-choice samples")
        counts = Counter(risk_agree=0, support_agree=0, uncertain=0, low=0)
        for row in load(WORK / f"{stage}-results-candidate.json"):
            if row["label"] == "X":
                counts["X"] += 1
                continue
            k = row["key"] + row["model"]
            pair = votes[k][0]
            same = min(pair) > 0
            counts["risk_agree" if same else "support_agree" if max(pair) < 0 else "uncertain"] += 1
            if row["rules"] == "pass" and not row["exact"]:
                rates(counts, row["label"], nli["rows"][k][0][0] < LIMIT, same)
        groups["all"] = dict(counts)
    else:
        sample = load(SCREEN)
        if sample["output"] != data["input"] or set(votes) != set(sample["flagged"]):
            raise ValueError("wrong gated input")
        result["screened"] = len(sample["scores"])
        result["nli_p50_ms"] = round(statistics.median(t for _, t in sample["scores"].values()), 2)
        for arm in ARMS:
            counts = Counter(low=0, lost_usable=0)
            for row in load(BATCH.decisions("release")):
                x = row[arm]
                if not x["pass"] or x["copy"]:
                    continue
                k = row["key"] + arm
                low = sample["scores"][k][0][0] < LIMIT
                if (k in votes) != low:
                    raise ValueError("unregistered router")
                bad = low and min(votes[k][0]) > 0
                rates(counts, x["label"], low, bad)
                counts["lost_usable"] += int(x["goal"] and bad)
            groups[arm] = dict(counts)
    result["groups"] = groups
    return result


def rates(counts, label, low, risk):
    counts["candidates"] += 1
    counts["remaining_" + label] += 1
    if low:
        counts["low_" + label] += 1
        counts["low"] += 1
        if risk:
            counts["cascade_" + label] += 1
    if risk:
        counts["voted_" + label] += 1


def build():
    return {stage: {m: audit(stage, m) for m in MODELS} for stage in (*DEVELOPMENT, "council")}


def verify(data):
    previous = load(PUBLIC / "blind-evaluation.json")
    fresh = load(BATCH.evaluation)
    assert set(data) == set(DEVELOPMENT) | {"council"}
    for stage, models in data.items():
        assert set(models) == set(MODELS)
        for value in models.values():
            assert value["forward_passes"] == value["votes"] * 2
            if stage in DEVELOPMENT:
                c = value["groups"]["all"]
                assert c["risk_agree"] + c["support_agree"] + c["uncertain"] == value["votes"]
                base = previous[stage]["versions"]["candidate"]["rules"]
                assert c["remaining_R"] == base["miss"]
                assert c["remaining_A"] == base["substantive"] - base["substantive_false_stop"]
            else:
                groups = value["groups"]
                assert set(groups) == set(ARMS)
                assert sum(c["low"] for c in groups.values()) == value["votes"]
                assert sum(c["candidates"] for c in groups.values()) == value["screened"]
                for arm, c in groups.items():
                    base = fresh["all"][arm + "_release"]
                    assert c["remaining_R"] == base["leaked"]
                    assert c["remaining_A"] == base["noncopy_supported"] - base["noncopy_stopped"]
                    assert c["lost_usable"] <= c.get("cascade_A", 0)
            for group, c in value["groups"].items():
                assert sum(c.get("remaining_" + k, 0) for k in "ARU") == c["candidates"]
                assert sum(c.get("low_" + k, 0) for k in "ARU") == c["low"]
                for label in "ARU":
                    assert (
                        0
                        <= c.get("cascade_" + label, 0)
                        <= c.get("low_" + label, 0)
                        <= c.get("remaining_" + label, 0)
                    )
                    assert c.get("cascade_" + label, 0) <= c.get("voted_" + label, 0)
                    assert c.get("low_" + label, 0) == models["large"]["groups"][group].get(
                        "low_" + label, 0
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen", action="store_true")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.screen:
        screen()
    else:
        data = build() if args.write else load(OUT)
        verify(data)
        if args.write:
            OUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        print("Verified paired-vote disagreement, selective recall, errors and cost.")
