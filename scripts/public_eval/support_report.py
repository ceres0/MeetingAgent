"""Fourth cohort only. Compare server responses on identical, preregistered paraphrases."""

import argparse
import json

from scripts.public_eval.blind_read import labeled
from scripts.public_eval.blind_report import interval, paired
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load
from scripts.public_eval.blind_wire import replay
from scripts.public_eval.support_calibrate import CHOICE, votes
from scripts.public_eval.support_sample import LEDGER

OUT = PUBLIC / "support-evaluation.json"
MODES = ("history", "rules", "small05", "base05", "history_selected", "selected")
DOMAINS = ("committee", "issuer")
SIZES = ("small", "large")


def server(arm):
    dest = WORK / f"support-guards-{arm}.json"
    inputs = {n: {r["key"]: r["text"] for r in load(WORK / f"support-{n}.json")} for n in SIZES}
    data = {}
    for _, _, key, src, model, _, _, _ in labeled("support"):
        data[key + model] = replay(src, inputs[model][key], compact=arm == "rules")[0]
    if dest.exists() and load(dest) != data:
        raise ValueError("server decisions changed")
    dest.write_text(json.dumps(data))
    print(arm, len(data))


def records():
    choice = load(CHOICE)["selected"]
    checks = {k: load(WORK / f"support-guards-{k}.json") for k in ("rules", "history")}
    support = {s: votes("support", s) for s in ("small", "base")}
    domain = {k: source for k, source, *_ in load(WORK / "support.json")}
    out = []
    for _, j, key, src, model, status, text, label in labeled("support"):
        record = {
            "key": key,
            "model": model,
            "side": j,
            "status": status,
            "label": label,
            "exact": bool(text) and norm(text) == norm(src),
            "domain": domain[key],
            "short": bool(text) and 10 * len(norm(text)) <= 9 * len(norm(src)),
        }
        k = key + model
        for arm, decisions in checks.items():
            record[arm] = decisions[k]
        for name, base, size, cut in [
            ("small05", "rules", "small", 0.50),
            ("base05", "rules", "base", 0.50),
            ("selected", "rules", choice["size"], choice["cut"]),
            ("history_selected", "history", choice["size"], choice["cut"]),
        ]:
            result = record[base]
            if (
                result == "pass"
                and status == "ok"
                and not record["exact"]
                and support[size][k][0] < cut
            ):
                result = "low_support"
            record[name] = result
        out.append(record)
    return out


def measure(rows):
    results = {}
    for mode in MODES:
        reference = "history" if mode in {"history", "history_selected", "rules"} else "rules"
        c = paired(rows, rows, mode, reference)
        c["usable"] = sum(r["label"] == "A" and r["short"] and r[mode] == "pass" for r in rows)
        c["short_risk"] = sum(r["label"] == "R" and r["short"] and r[mode] == "pass" for r in rows)
        c["short_uncertain"] = sum(
            r["label"] == "U" and r["short"] and r[mode] == "pass" for r in rows
        )
        results[mode] = c
    return results


def can_deploy(data):
    r = data["all"]
    return (
        not load(CHOICE)["selected"]["diagnosis_only"]
        and r["selected"].get("R_new", 0) >= 3
        and r["selected"].get("A_new", 0) == 0
        and all(data[k]["selected"]["miss"] <= data[k]["rules"]["miss"] for k in DOMAINS)
        and r["selected"]["usable"] >= r["rules"]["usable"]
    )


def build():
    rows = records()
    results = {"all": measure(rows)}
    for size in SIZES:
        results[size] = measure([x for x in rows if x["model"] == size])
    for domain in DOMAINS:
        results[domain] = measure([x for x in rows if x["domain"] == domain])
    results.update(
        intervals={
            "history_to_rules": interval(rows, rows, "rules", "history"),
            "rules_to_selected": interval(rows, rows, "selected", "rules"),
        },
        eligible_for_automatic_use=can_deploy(results),
        policy=load(CHOICE)["selected"],
    )
    return results


def verify(data):
    inventory = load(LEDGER)
    reading = load(PUBLIC / "blind-support-review.json")
    assert data["policy"] == load(CHOICE)["selected"]
    assert reading["stage"] == "support"
    assert (
        len(reading["labels"])
        == inventory["n"]
        == data["intervals"]["rules_to_selected"]["clusters"]
    )
    assert data["eligible_for_automatic_use"] == can_deploy(data)
    assert not (
        set(load(PUBLIC / "support-issuer.json"))
        & set(load(PUBLIC / "pair-selection.json")["issuers"])
    )
    for k in DOMAINS:
        selection = inventory["domains"][k]
        assert selection["candidates"] == len(load(PUBLIC / ("support-" + k + ".json")))
        assert selection["candidates"] * 2 + selection.get("cue", 0) == sum(selection.values())
        assert 0 < selection["accepted"] <= 48
    labels = "".join(reading["labels"])
    for k in ("all", *DOMAINS, *SIZES):
        if k in SIZES:
            total = inventory["n"]
        elif k in DOMAINS:
            total = 2 * inventory["domains"][k]["accepted"]
        else:
            total = 2 * inventory["n"]
        assert set(data[k]) == set(MODES)
        for mode, c in data[k].items():
            assert sum(c.get(q, 0) for q in "ARUX") == total
            assert c["equal_cost"] == c["miss"] + c["false_stop"]
            assert c["usable"] <= c["accepted_supported"] and c["short_risk"] <= c["miss"]
            ref = data[k][
                "history" if mode in {"rules", "history", "history_selected"} else "rules"
            ]
            if mode not in {"history", "rules"}:
                assert not c.get("A_released", 0) and not c.get("R_released", 0)
            assert ref["miss"] - c["miss"] == c.get("R_new", 0) - c.get("R_released", 0)
            assert c["false_stop"] - ref["false_stop"] == c.get("A_new", 0) - c.get("A_released", 0)
            if k == "all":
                for q in "ARUX":
                    assert c.get(q, 0) == labels.count(q)
                for field in (
                    "miss",
                    "false_stop",
                    "usable",
                    "short_risk",
                    "short_uncertain",
                    "equal_cost",
                ):
                    for parts in (DOMAINS, SIZES):
                        assert c[field] == sum(data[p][mode][field] for p in parts)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay", choices=["history", "rules"])
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    if args.replay:
        server(args.replay)
    else:
        report = build() if args.write else load(OUT)
        verify(report)
        if args.write:
            OUT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print("Checked the independent direct-support evaluation.")
