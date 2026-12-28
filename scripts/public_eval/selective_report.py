"""Recount the independent replication. Capture requires private replays, verification does not."""

import argparse
from collections import Counter
from functools import partial
from time import perf_counter_ns
from unittest.mock import patch

from meeting_agent.studio import claim_guard
from meeting_agent.studio import selective_review as policy
from scripts.public_eval import semantic_report as first
from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_replay import numbers, quantiles
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.route_history import fixed
from scripts.public_eval.route_replay import observed
from scripts.public_eval.selective_runner import (
    GRADE,
    HOME,
    LOCK,
    NOTES,
    SAMPLE,
    TYPES,
    generator,
)
from scripts.public_eval.semantic_inputs import RELATION
from scripts.public_eval.semantic_judge import ROOT
from scripts.public_eval.semantic_report import agreement, gate, state
from scripts.public_eval.semantic_runner import save

PIN = "8be4dada91adc4dbbe5b294c579014f0e39d86b9033539b4fd59926ad02997c4"
TABLE = PUBLIC / "selective-decisions.json"
REPORT = PUBLIC / "selective-evaluation.json"
ARMS = ("before", "old_strict", "fixed", "flat", "scan", "strict", "auto", "old_nli", "new_nli")
FIXED = ("old_strict", "fixed", "flat", "scan", "strict")
TOOLS = ("direction", "binding", "figures", "owners", "causes", "modality", "model")
FIELDS = (
    "model",
    "layer",
    "copy",
    "short",
    "link",
    "reason",
    "calls_old",
    "calls_new",
    "local_old",
    "local_new",
    "tools",
    "full",
    *ARMS,
)


def replay(choose=policy.choose, extras=None):
    with patch.multiple(generator, HOME=HOME, SAMPLE_FILE=SAMPLE, GRADE=GRADE, LOCK=LOCK):
        signatures, pairs = generator.panel()
    grade = load(GRADE)
    require(signatures == grade["generations"], "different model answers")
    records = [(row, p) for row, pair in pairs for p in pair]
    versions = ("reference", "baseline", "candidate")
    usage = {v: load(HOME / f"{v}-telemetry.json") for v in versions}
    actual = [load(HOME / f"test-{v}.json") for v in versions]
    for v, group in zip(versions, actual, strict=True):
        require(sha(canonical(group)) == usage[v]["identity"], "changed service replay")
    times = {"before": [], "auto": [], "scan": []}
    out = []
    for i, ((row, (model, raw, status, claim)), ref, old, new) in enumerate(
        zip(records, *actual, strict=True)
    ):
        s = row[-1]
        for r in (ref, old, new):
            require(
                tuple(r[k] for k in ("key", "model", "status", "source", "claim", "layer", "label"))
                == (row[0], model, status, s, claim, row[4], grade["primary"][i // 2][i % 2]),
                "different inputs",
            )
            require((old["copy"], old["short"]) == (r["copy"], r["short"]), "changed draft size")
        reference = ref["normal"][0]
        if reference == "pass":
            reference = fixed(ref["strict"][0], s, claim)
        actions = {}
        for name, args in (
            ("auto", {}),
            ("scan", {"exhaustive": True}),
            ("flat", {"fixed": True, "exhaustive": True}),
        ):
            trace = []
            selector = policy.choose if name == "flat" else choose
            with patch.object(claim_guard, "choose", partial(selector, trace=trace, **args)):
                answer = observed(s, raw)
            if name != "flat":
                require(
                    canonical(answer) == canonical(new["normal"]),
                    "selection changed exhaustive verdict",
                )
            actions[name] = (state(answer), trace)
        if status == "ok" and not old["copy"]:
            order = list(times)
            for name in order[i % 3 :] + order[: i % 3]:
                func = policy.previous if name == "before" else choose
                kwargs = {"exhaustive": True} if name == "scan" else {}
                start = perf_counter_ns()
                func(s, claim, **kwargs)
                times[name].append((perf_counter_ns() - start) / 1e6)
        info = new["normal"][2]
        reason = info[0] if info and info[-1] == "semantic" else ""
        out.append(
            [
                model,
                row[4],
                old["copy"],
                old["short"],
                bool(RELATION.search(s)),
                reason,
                old["attempts"],
                new["attempts"],
                old["local"],
                new["local"],
                actions["auto"][1],
                actions["scan"][1],
                state(old["normal"]),
                state(old["strict"]),
                int(reference != "pass"),
                actions["flat"][0],
                actions["scan"][0],
                state(new["strict"]),
                state(new["normal"]),
                state(old["nli"]),
                state(new["nli"]),
                *(extras(i, s, raw, old) if extras else []),
            ]
        )
    with patch.object(first, "HOME", HOME):
        meta = {
            "generation": first.generation(),
            "nli": usage,
            "policy_ms": {k: quantiles(v) for k, v in times.items()},
        }
    if TABLE.exists():
        require(load(TABLE)["rows"] == out, "changed decisions")
        return
    save(
        TABLE,
        {
            "order": list(FIELDS),
            "rows": out,
            "meta": meta,
            "input": load(SAMPLE)["input"],
            "reading": sha(GRADE.read_bytes()),
            "types": sha(TYPES.read_bytes()),
            "notes": sha(NOTES.read_bytes()),
        },
    )


def decode(table, sample, labels, kinds, precision):
    require(table["order"] == list(FIELDS), "unexpected schema")
    require(table["input"] == sample["input"] == labels["input"], "input mismatch")
    groups = []
    for k, info in sample["groups"].items():
        sizes = info["clusters"]
        require(
            len(sizes) == info["issuers"]
            and sum(sizes) == info["n"]
            and all(1 <= v <= 3 for v in sizes),
            "malformed cluster",
        )
        groups.extend((k, (k, n)) for n, size in enumerate(sizes) for _ in range(size))
    require(
        len(set(key for _, key in groups)) == sample["issuers"] and len(groups) == sample["n"],
        "bad roster",
    )
    require(len(labels["primary"]) == len(labels["second"]) == len(groups), "invalid size")
    for k in ("primary", "second"):
        require(all(len(t) == 2 and set(t) <= set("ARUX") for t in labels[k]), "unknown tag")
    require(
        precision == sorted(set(precision))
        and all(1 <= i <= 2 * len(groups) and kinds["primary"][i - 1] == "S" for i in precision),
        "estimate sensitivity",
    )
    rows = []
    for i, (entry, a, b, kind, alt) in enumerate(
        zip(
            table["rows"],
            "".join(labels["primary"]),
            "".join(labels["second"]),
            kinds["primary"],
            kinds["second"],
            strict=True,
        )
    ):
        panel, key = groups[i // 2]
        r = dict(
            zip(FIELDS, entry, strict=True),
            key=key,
            label=a,
            other=b,
            kind=kind,
            panel=panel,
            approx=i + 1 in precision,
        )
        require((a == "X") == (b == "X"), "disagreeing return state")
        for x, y in ((a, kind), (b, alt)):
            require(y in (set("TSCO") if x == "R" else {"-"}), "incorrect error attribution")
        require(r["auto"] == r["scan"], "changed scan result")
        require(r["before"] != 1 or r["auto"] == 1, "relaxed prior")
        require(r["auto"] != 1 or r["strict"] == 1, "lost strict veto")
        require(r["reason"] in {"", *policy.policy.LABELS}, "unknown reason")
        require((r["auto"] == 1) == (r["before"] == 1) or r["reason"], "missing witness")
        require(0 <= r["calls_new"] <= r["calls_old"] <= 1, "added NLI call")
        require(
            set(r["tools"]) <= set(r["full"]) <= set(TOOLS)
            and (not r["full"] or tuple(r["full"]) == TOOLS),
            "bad tool trace",
        )
        require(len(r["tools"]) == len(set(r["tools"])), "duplicate tool")
        if r["model"] == "small":
            require(
                isinstance(r["local_old"], bool)
                and r["local_new"] == (r["local_old"] and r["auto"] != 1),
                "local draft mismatch",
            )
        else:
            require(r["local_old"] is None and r["local_new"] is None, "unexpected rewrite")
        for name in ARMS:
            value = r[name]
            require(
                type(value) is int and value in (0, 1, 2) and (value == 1 or a != "X"),
                "unexpected decision",
            )
            r[name] = "withhold" if value == 1 else "pass"
            r[name + "_notice"] = value == 2
        rows.append(r)
    for left, right in zip(rows[::2], rows[1::2], strict=True):
        require(
            {left["model"], right["model"]} == set(generator.GENERATORS)
            and left["layer"] == right["layer"]
            and left["link"] == right["link"],
            "not a paired test",
        )
    for k, info in sample["groups"].items():
        sub = [r for r in rows[::2] if r["panel"] == k]
        require(
            sum(r["link"] for r in sub) == info["links"]
            and Counter(r["layer"] for r in sub) == info["strata"],
            "strata mismatch",
        )
    return rows


def stats(rows):
    return {k: numbers(rows, k) for k in ARMS}


def summarize(rows):
    out = {}
    for key in ("one", "two", "main"):
        group = [r for r in rows if key == "main" or r["panel"] == key]
        results = stats(group)
        old, auto = results["before"], results["auto"]
        allowed = [k for k in FIXED if gate(old, results[k])["within_budget"]]
        best = (
            min(
                allowed,
                key=lambda k: (results[k]["miss"], results[k]["false"], -results[k]["usable"]),
            )
            if allowed
            else None
        )
        estimates = {
            k: interval(group, group, "auto", k)
            for k in dict.fromkeys(["before", "fixed", "flat", "scan", best])
            if k
        }
        consensus = [r for r in group if r["label"] == r["other"] and r["label"] in ("A", "R")]
        out[key] = {
            "scores": results,
            "gate": gate(old, auto),
            "best": best,
            "intervals": estimates,
            "dominates": bool(
                best
                and auto["miss"] < results[best]["miss"]
                and auto["cost"][0] <= results[best]["cost"][0]
            ),
            "types": {
                t: {"n": len(sub), **{k: sum(r[k] == "pass" for r in sub) for k in ARMS}}
                for t in "TSCO"
                for sub in [[r for r in group if r["kind"] == t]]
            },
            "reliability": agreement(group),
            "matrix": dict(Counter(r["label"] + r["other"] for r in group)),
            "second": stats([r | {"label": r["other"]} for r in group]),
            "without_approx": stats([r | {"label": "U"} if r["approx"] else r for r in group]),
            "consensus": stats(consensus),
            "cost": {
                k: sum(r[k] or 0 for r in group)
                for k in ("calls_old", "calls_new", "local_old", "local_new")
            },
            "counts": {k: dict(Counter(t for r in group for t in r[k])) for k in ("tools", "full")},
            "changed": dict(
                Counter(
                    r["reason"] + "." + r["label"] + "." + r["auto"] for r in group if r["reason"]
                )
            ),
        }
    out["main"]["cuts"] = {
        tag: stats(
            [r for r in rows if tag in (r["layer"], r["model"], "link" if r["link"] else "other")]
        )
        for tag in ("measured", "narrative", "dated", "small", "large", "link", "other")
    }
    ok = all(out["main"]["gate"].values())
    ref = out["main"]["best"]
    lower = out["main"]["intervals"][ref]["miss_reduction_pp"] if ref else None
    stable = bool(
        ok
        and lower
        and lower[0] > 0
        and all(out[k]["dominates"] and out[k]["gate"]["within_budget"] for k in ("one", "two"))
    )
    return {"panels": out, "activate": ok, "stable": stable}


def verify():
    require(sha(LOCK.read_bytes()) == PIN, "changed policy")
    spec = load(LOCK)
    for name, h in spec["files"].items():
        file = (ROOT / name).resolve()
        require(file.is_relative_to(ROOT), "invalid path")
        payload = file.read_bytes()
        if name == "src/meeting_agent/studio/release_policy.py":
            # Only the explicitly selected import may differ.
            for current in [
                b"market_review import choose as choose",
                b"market_review import advise as choose",
            ]:
                payload = payload.replace(current, b"selective_review import choose as choose")
        require(sha(payload) == h, "changed " + name)
    require(
        spec["cuts"] == [policy.SUPPORTED_CUT, policy.WEAK_CUT, policy.FLAT_CUT]
        and spec["signals"] == sorted(policy.MATCH),
        "changed thresholds",
    )
    sample = load(SAMPLE)
    require(
        sample["archive"] == sha(canonical(load(PUBLIC / "selective-pdf-archive.json"))),
        "changed receipt",
    )
    require(
        sum(sample["counts"].values()) == 2 * sample["counts"]["total"]
        and sample["counts"]["selected"] == sample["issuers"],
        "invalid selection",
    )
    return sample


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    sample = verify()
    if args.capture:
        replay()
    table = load(TABLE)
    for k, path in [("reading", GRADE), ("types", TYPES), ("notes", NOTES)]:
        require(table[k] == sha(path.read_bytes()), "changed blind labels")
    rows = decode(table, sample, load(GRADE), load(TYPES), load(NOTES)["precision_only"])
    for mode, k in [("baseline", "calls_old"), ("candidate", "calls_new")]:
        require(sum(r[k] for r in rows) == table["meta"]["nli"][mode]["calls"], "cost mismatch")
    outcome = summarize(rows) | {"table": sha(TABLE.read_bytes())}
    if args.capture:
        save(REPORT, outcome)
    require(outcome == load(REPORT), "invalid aggregate")
    for k, b in outcome["panels"].items():
        print(
            k,
            {
                name: [r["miss"], r["R"], r["false"], r["A"], r["usable"]]
                for name, r in b["scores"].items()
            },
        )
    print(outcome["activate"], outcome["stable"])


if __name__ == "__main__":
    main()
