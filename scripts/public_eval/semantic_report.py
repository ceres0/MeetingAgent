"""Recount the registered comparison from anonymized paired decisions.

--capture requires locked local generations, readings and three actual service
replays. Plain execution is text-free, offline and independent of ML packages.
"""

import argparse
from collections import Counter
from functools import partial
from time import perf_counter_ns
from unittest.mock import patch

from meeting_agent.studio import claim_guard
from meeting_agent.studio import semantic_policy as policy
from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_replay import numbers, quantiles
from scripts.public_eval.enterprise_verify import POLICY, require
from scripts.public_eval.route_history import fixed
from scripts.public_eval.route_replay import observed
from scripts.public_eval.semantic_inputs import RELATION
from scripts.public_eval.semantic_runner import (
    GRADE,
    HOME,
    LOCK,
    PANELS,
    ROOT,
    SAMPLE,
    TYPES,
    generator,
    save,
)

DIGEST = "4c0ac4cecfa4ebcd1d296d4638d1e38d13d5221e9a3627fd091a7080269f2ce4"
TABLE = PUBLIC / "semantic-decisions.json"
REPORT = PUBLIC / "semantic-evaluation.json"
MODES = ("before", "old_strict", "fixed", "auto", "scan", "strict", "old_nli", "new_nli")
CONTROLS = ("old_strict", "fixed", "scan", "strict")
FIELDS = (
    "domain",
    "layer",
    "model",
    "copy",
    "short",
    "link",
    "calls_old",
    "calls_new",
    "local_old",
    "local_new",
    "scores_auto",
    "scores_scan",
    "reason",
    *MODES,
)
# 0 = visible, 1 = withdrawn (or no valid answer), 2 = visible with warning.
SUBSETS = ("alpha", "beta", "main", "past")


def state(result):
    return 1 if result[0] != "pass" else 2 if result[1] else 0


def generation():
    costs = {}
    for name in generator.GENERATORS:
        group = load(HOME / f"test-{name}.json")
        costs[name] = {
            "calls": len(group),
            "input": sum(r["in"] for r in group),
            "output": sum(r["out"] for r in group),
            "saved": sum(r["prefix"] for r in group[1:]),
            "batch_ms": quantiles([r["batch_ms"] for r in group if r["batch_ms"]]),
            "prefill_ms": group[0]["warm_ms"],
        }
    return costs


def capture():
    with patch.multiple(generator, HOME=HOME, SAMPLE_FILE=SAMPLE, GRADE=GRADE, LOCK=LOCK):
        signatures, pairs = generator.panel()
    require(signatures == load(GRADE)["generations"], "changed first answers")
    rows = []
    times = {"auto": [], "scan": [], "before": []}
    versions = ("reference", "baseline", "candidate")
    telemetry = {k: load(HOME / f"{k}-telemetry.json") for k in versions}
    data = [load(HOME / f"test-{k}.json") for k in versions]
    for group, version in zip(data, versions, strict=True):
        require(sha(canonical(group)) == telemetry[version]["identity"], "replay mismatch")
    prompts = [(row, p) for row, pair in pairs for p in pair]
    for i, ((row, (model, raw, status, t)), ref, a, b) in enumerate(
        zip(prompts, *data, strict=True)
    ):
        s = row[-1]
        for item in (ref, a, b):
            require(
                all(
                    item[k] == a[k]
                    for k in (
                        "id",
                        "model",
                        "status",
                        "key",
                        "copy",
                        "short",
                        "label",
                        "layer",
                        "domain",
                        "source",
                        "claim",
                    )
                ),
                "mismatched pairs",
            )
        require(
            (row[0], row[1], row[4], s, t, model, status)
            == tuple(
                a[k] for k in ("key", "domain", "layer", "source", "claim", "model", "status")
            ),
            "wire drift",
        )
        require(a["label"] == load(GRADE)["primary"][i // 2][i % 2], "label mismatch")
        control = ref["normal"][0]
        if control == "pass":
            control = fixed(ref["strict"][0], s, t)
        values = []
        for exhaustive in [False, True]:
            with (
                patch.object(policy, "margin", wraps=policy.margin) as score,
                patch.object(claim_guard, "choose", partial(policy.choose, exhaustive=exhaustive)),
            ):
                res = observed(s, raw)
            require(canonical(res) == canonical(b["normal"]), "changed answer under full scan")
            values.append((state(res), score.call_count))
        if status == "ok" and not a["copy"]:
            order = list(times)
            for key in order[i % 3 :] + order[: i % 3]:
                func = policy.previous if key == "before" else policy.choose
                opts = {"exhaustive": True} if key == "scan" else {}
                t0 = perf_counter_ns()
                func(s, t, **opts)
                times[key].append((perf_counter_ns() - t0) / 1e6)
        reason = b["normal"][2]
        category = reason[0] if reason and reason[-1] == "semantic" else ""
        rows.append(
            [
                row[1],
                row[4],
                model,
                a["copy"],
                a["short"],
                bool(RELATION.search(s)),
                a["attempts"],
                b["attempts"],
                a["local"],
                b["local"],
                values[0][1],
                values[1][1],
                category,
                state(a["normal"]),
                state(a["strict"]),
                int(control != "pass"),
                values[0][0],
                values[1][0],
                state(b["strict"]),
                state(a["nli"]),
                state(b["nli"]),
            ]
        )
    meta = {
        "generation": generation(),
        "nli": telemetry,
        "policy_ms": {k: quantiles(v) for k, v in times.items()},
    }
    if TABLE.exists():
        saved = load(TABLE)
        require(rows == saved["rows"], "changed results")
        return
    save(
        TABLE,
        {
            "order": FIELDS,
            "rows": rows,
            "meta": meta,
            "input": load(SAMPLE)["input"],
            "reading": sha(GRADE.read_bytes()),
            "errors": sha(TYPES.read_bytes()),
        },
    )


def decode(table, sample, grade, kinds):
    require(table["order"] == list(FIELDS), "schema mismatch")
    require(table["input"] == grade["input"] == sample["input"], "changed sample")
    groups = [p for p in PANELS for _ in range(sample["batches"][p]["n"])]
    require(len(groups) == sample["n"] == len(grade["primary"]) == len(grade["second"]), "counts")
    require(
        all(len(x) == 2 and set(x) <= set("RAUX") for k in ["primary", "second"] for x in grade[k]),
        "pair labels",
    )
    rows = []
    for i, (row, y, other, typ, alt) in enumerate(
        zip(
            table["rows"],
            "".join(grade["primary"]),
            "".join(grade["second"]),
            kinds["primary"],
            kinds["second"],
            strict=True,
        )
    ):
        for tag, kind in ((y, typ), (other, alt)):
            require(kind in (set("TSCO") if tag == "R" else {"-"}), "missing risk type")
        require((y == "X") == (other == "X"), "invalid mismatch")
        r = dict(
            zip(FIELDS, row, strict=True),
            key=i // 2,
            panel=groups[i // 2],
            label=y,
            other=other,
            kind=typ,
        )
        require(r["reason"] in {"", *policy.LABELS}, "unexpected product code")
        require(
            r["scores_auto"] in (0, 1) and r["scores_auto"] <= r["scores_scan"] <= 1, "score count"
        )
        require(r["calls_new"] in (0, 1) and r["calls_new"] <= r["calls_old"] <= 1, "NLI count")
        require(r["auto"] == r["scan"], "full scan diverged")
        require(r["before"] != 1 or r["auto"] == 1, "hard veto relaxed")
        require(r["auto"] != 1 or r["strict"] == 1, "strict mode drift")
        require((r["before"] == 1) == (r["auto"] == 1) or r["reason"], "unexplained veto")
        # Local rewrite shares the single-source guard and additionally
        # requires a valid, sufficiently short draft. It cannot re-admit
        # an earlier rejection or lose a draft without an added veto.
        if r["model"] == "small":
            require(
                isinstance(r["local_old"], bool) and isinstance(r["local_new"], bool),
                "missing local replay",
            )
            require(
                r["local_new"] == (r["local_old"] and r["auto"] != 1), "unexpected local draft loss"
            )
        else:
            require(r["local_old"] is None and r["local_new"] is None, "unexpected local model")
        for name in MODES:
            require(r[name] in (0, 1, 2) and (y != "X" or r[name] == 1), "invalid action")
            r[name + "_notice"] = r[name] == 2
            r[name] = "withhold" if r[name] == 1 else "pass"
        rows.append(r)
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        require({a["model"], b["model"]} == set(generator.GENERATORS), "unpaired")
        require(all(a[k] == b[k] for k in ["domain", "layer", "link"]), "inconsistent sources")
    for p in PANELS:
        block = [r for r in rows[::2] if r["panel"] == p]
        batch = sample["batches"][p]
        require(
            Counter(r["domain"] for r in block) == batch["sources"]
            and Counter(r["layer"] for r in block) == batch["strata"]
            and sum(r["link"] for r in block) == batch["links"],
            "strata mismatch",
        )
    return rows


def gate(a, b):
    return {
        "fewer_misses": b["miss"] < a["miss"],
        "within_budget": 100 * (b["false"] - a["false"]) <= 2 * a["A"],
        "lower_cost": b["cost"][0] < a["cost"][0],
        "short_loss_ok": 100 * (a["usable"] - b["usable"]) <= 2 * a["n"],
    }


def best(stats):
    controls = [k for k in CONTROLS if gate(stats["before"], stats[k])["within_budget"]]
    return (
        min(controls, key=lambda k: (stats[k]["miss"], stats[k]["false"], -stats[k]["usable"]))
        if controls
        else None
    )


def scores(rows):
    return {mode: numbers(rows, mode) for mode in MODES}


def by_type(rows):
    return {
        kind: dict(n=len(chosen), **{k: sum(r[k] == "pass" for r in chosen) for k in MODES})
        for kind in "TSCO"
        for chosen in [[r for r in rows if r["kind"] == kind]]
    }


def agreement(group):
    left = Counter(r["label"] for r in group)
    right = Counter(r["other"] for r in group)
    n = len(group)
    same = sum(r["label"] == r["other"] for r in group)
    expected = sum(left[t] * right[t] for t in left)
    return {
        "total": n,
        "same": same,
        "kappa": round((same * n - expected) / (n * n - expected), 4) if n * n > expected else None,
    }


def analyze(rows):
    main = [r for r in rows if r["panel"] != "past"]
    block = {}
    for tag in SUBSETS:
        group = main if tag == "main" else [r for r in rows if r["panel"] == tag]
        results = scores(group)
        a, b = results["before"], results["auto"]
        control = best(results)
        arms = ["before", "fixed"]
        if control and control not in arms:
            arms.append(control)
        estimates = {c: interval(group, group, "auto", c) for c in arms}
        second = [r | {"label": r["other"]} for r in group]
        agreed = [r for r in group if r["label"] == r["other"] and r["label"] in ("A", "R")]
        block[tag] = {
            "scores": results,
            "gate": gate(a, b),
            "best": control,
            "intervals": estimates,
            "dominates": bool(
                control
                and b["miss"] < results[control]["miss"]
                and b["cost"][0] <= results[control]["cost"][0]
            ),
            "errors": by_type(group),
            "reliability": agreement(group),
            "agreement": dict(Counter(r["label"] + r["other"] for r in group)),
            "second": scores(second),
            "consensus": scores(agreed),
            "cost": {
                k: sum(r[k] or 0 for r in group)
                for k in (
                    "calls_old",
                    "calls_new",
                    "scores_auto",
                    "scores_scan",
                    "local_old",
                    "local_new",
                )
            },
            "transitions": dict(
                Counter(
                    r["reason"]
                    + "."
                    + r["label"]
                    + ("." + "pass" if r["auto"] == "pass" else ".stop")
                    for r in group
                    if r["reason"]
                )
            ),
        }
    for tag, subset in [("main", main), ("past", [r for r in rows if r["panel"] == "past"])]:
        block[tag]["cuts"] = {
            key: scores(
                [
                    r
                    for r in subset
                    if key
                    in (r["layer"], r["domain"], r["model"], "link" if r["link"] else "other")
                ]
            )
            for key in (
                "narrative",
                "dated",
                "measured",
                "link",
                "other",
                "pdf",
                "web",
                "small",
                "large",
            )
        }
    safety = block["past"]
    ok = (
        all(block["main"]["gate"].values())
        and safety["gate"]["within_budget"]
        and safety["scores"]["before"]["cost"][0] >= safety["scores"]["auto"]["cost"][0]
    )
    ref = block["main"]["best"]
    lower = block["main"]["intervals"][ref]["miss_reduction_pp"] if ref else None
    stable = bool(
        ok
        and lower
        and lower[0] > 0
        and all(
            block[tag]["dominates"] and block[tag]["gate"]["within_budget"]
            for tag in ["alpha", "beta"]
        )
    )
    return {"panels": block, "activate": ok, "stable": stable}


def verify_version():
    require(sha(LOCK.read_bytes()) == DIGEST, "invalid experiment lock")
    frozen = load(LOCK)
    for name, digest in frozen["files"].items():
        target = (ROOT / name).resolve()
        # The trial remains pinned. Only the caller's import changed at release.
        if name == "src/meeting_agent/studio/claim_guard.py":
            digest = POLICY[name]
        require(
            target.is_relative_to(ROOT) and sha(target.read_bytes()) == digest,
            "changed file " + name,
        )
    require(frozen["cuts"] == [policy.LOCAL_CUT, policy.INDIRECT_CUT], "score drift")
    require(
        sorted(policy.DIRECT) == frozen["direct"] and sorted(policy.LOCAL) == frozen["local"],
        "mismatched edges",
    )
    panel = load(SAMPLE)
    batches = (
        load(PUBLIC / "semantic-sample.json")["batches"]
        | load(PUBLIC / "semantic-time-sample.json")["batches"]
    )
    require(panel["panels"] == list(PANELS) and panel["batches"] == batches, "changed cohort")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    verify_version()
    if args.capture:
        capture()
    table = load(TABLE)
    require(
        table["reading"] == sha(GRADE.read_bytes()) and table["errors"] == sha(TYPES.read_bytes()),
        "changed reading",
    )
    rows = decode(table, load(SAMPLE), load(GRADE), load(TYPES))
    outcome = analyze(rows)
    result = outcome | {"identity": sha(TABLE.read_bytes())}
    for tag, block in outcome["panels"].items():
        print(
            tag,
            {
                k: [v["miss"], v["R"], v["false"], v["A"], v["usable"]]
                for k, v in block["scores"].items()
            },
        )
    print("activate", outcome["activate"], "stable", outcome["stable"])
    if args.capture:
        save(REPORT, result)
    require(result == load(REPORT), "report changed")


if __name__ == "__main__":
    main()
