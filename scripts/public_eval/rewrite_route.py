"""Offline shadow comparison. A policy never receives labels or an unrequested generation."""

import argparse
import json
from collections import Counter

from scripts.public_eval.blind_read import labeled
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load
from scripts.public_eval.pair_report import delta
from scripts.public_eval.support_report import DOMAINS, LEDGER, SIZES, records

POLICIES = ("small", "large", "fixed", "fallback", "ranked", "adaptive")
OUT = PUBLIC / "rewrite-routing.json"
RETAIN = 0.85


def common(source, target):
    # Normalized, ordered character overlap is a routing hint only.
    a = norm(source)
    b = norm(target)
    previous = [0] * (len(b) + 1)
    for char in a:
        row = [0]
        for j, other in enumerate(b):
            row.append(previous[j] + 1 if char == other else max(previous[j + 1], row[-1]))
        previous = row
    return previous[-1] / max(1, len(b))


def choose(policy, request):
    """Read only the decision fields returned by each explicitly made call."""
    if policy in SIZES:
        return policy if request(policy)[0] else None
    eligible, similarity = request("small")
    if eligible and (policy == "fallback" or policy == "adaptive" and similarity >= RETAIN):
        return "small"
    other, value = request("large")
    if eligible and (policy == "fixed" or not other or similarity >= value):
        return "small"
    return "large" if other else None


def observations():
    raw = {k: {x["key"]: x for x in load(WORK / f"support-{k}.json")} for k in SIZES}
    grouped = {}
    for (i, j, key, src, model, status, text, label), row in zip(
        labeled("support"), records(), strict=True
    ):
        if (key, model, j) != (row["key"], row["model"], row["side"]):
            raise ValueError("mismatched generation")
        eligible = row["rules"] == "pass" and row["short"] and status == "ok" and bool(norm(text))
        options = grouped.setdefault(key, {"group": row["domain"], "id": i})
        options[model] = (eligible, common(src, text), label, raw[model][key], row["rules"])
    for item in grouped.values():
        results = {}
        for mode in POLICIES:
            log = []

            def query(name, log=log, options=item):
                if name in log:
                    raise ValueError("duplicate call")
                log.append(name)
                return options[name][:2]

            selected = choose(mode, query)
            if selected and selected not in log:
                raise ValueError("choice did not run")
            if len(log) > 2:
                raise ValueError("budget")
            label = item[selected][2] if selected else ""
            results[mode] = {
                "total": 1,
                "goal": int(label == "A"),
                "leaked": int(label == "R"),
                "unclear": int(label == "U"),
                "invalid": int(label == "X"),
                "source_only": int(not selected),
                "selected_small": int(selected == "small"),
                "selected_large": int(selected == "large"),
                "calls": len(log),
                "second": len(log) - 1,
                "in": sum(item[k][3]["in"] for k in log),
                "out": sum(item[k][3]["out"] for k in log),
                "blocked_supported_first": int(
                    item["small"][2] == "A" and item["small"][4] != "pass"
                ),
                "rescued": int(
                    selected == "large"
                    and label == "A"
                    and item["small"][2] == "A"
                    and item["small"][4] != "pass"
                ),
            }
        yield item["group"], results


def eligible(data):
    c = data["all"]
    x = c["adaptive"]
    return (
        x["goal"] > c["fallback"]["goal"]
        and x["goal"] >= c["ranked"]["goal"]
        and x["leaked"] <= min(c["fallback"]["leaked"], c["ranked"]["leaked"])
        and x["calls"] < c["ranked"]["calls"]
    )


def build():
    values = list(observations())
    sets = {}
    for split in ("all", *DOMAINS):
        subset = [v for name, v in values if split in ("all", name)]
        sets[split] = {}
        for mode in POLICIES:
            c = Counter()
            for row in subset:
                c.update(row[mode])
            sets[split][mode] = dict(c)
    pairs = []
    for a, b in [
        ("small", "fallback"),
        ("fixed", "fallback"),
        ("large", "ranked"),
        ("fallback", "adaptive"),
        ("ranked", "adaptive"),
    ]:
        rows = [(v[a], v[b]) for _, v in values]
        pairs.append(
            {"from": a, "to": b, **{k: delta(rows, k) for k in ("goal", "leaked", "second")}}
        )
    return {**sets, "paired": pairs, "deploy": eligible(sets), "retention": RETAIN}


def verify(data):
    inventory = load(LEDGER)
    verifier = load(PUBLIC / "support-evaluation.json")
    assert data["retention"] == RETAIN and data["deploy"] == eligible(data)
    for name in ("all", *DOMAINS):
        n = inventory["n"] if name == "all" else inventory["domains"][name]["accepted"]
        arms = data[name]
        assert set(arms) == set(POLICIES)
        for mode, c in arms.items():
            assert (
                c["total"]
                == n
                == sum(c[k] for k in ("goal", "leaked", "unclear", "invalid", "source_only"))
            )
            assert c["invalid"] == 0 and c["calls"] == n + c["second"] <= 2 * n
            assert c["selected_small"] + c["selected_large"] + c["source_only"] == n
            assert c["rescued"] <= c["blocked_supported_first"]
            if name == "all":
                for k, v in c.items():
                    assert v == sum(data[z][mode][k] for z in DOMAINS)
            if mode in SIZES:
                assert c["calls"] == n
                if name == "all":
                    baseline = verifier[mode]["rules"]
                    assert c["goal"] == baseline["usable"]
                    assert c["leaked"] == baseline["short_risk"]
                    assert c["unclear"] == baseline["short_uncertain"]
        assert arms["fixed"]["calls"] == arms["ranked"]["calls"] == 2 * n
        assert arms["fixed"]["goal"] == arms["fallback"]["goal"]
        assert arms["fixed"]["leaked"] == arms["fallback"]["leaked"]
        assert arms["fallback"]["calls"] <= arms["adaptive"]["calls"] <= arms["ranked"]["calls"]
    for pair in data["paired"]:
        for metric in ("goal", "leaked", "second"):
            m = pair[metric]
            assert (
                m["up"] - m["down"]
                == m["difference"]
                == data["all"][pair["to"]][metric] - data["all"][pair["from"]][metric]
            )
            assert m["n"] == inventory["n"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    result = build() if args.write else load(OUT)
    verify(result)
    if args.write:
        OUT.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print("Verified model escalation, fixed fallbacks and all source-level outcomes.")
