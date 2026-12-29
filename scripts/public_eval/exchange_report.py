"""Recount a blinded multi-turn trial without any text or checkpoint by default.

Capture only after the primary ledger is sealed. Use the exact 1.57 service
tree for --capture and the shipping tree for --release. Verification is offline.
"""

import argparse
from collections import Counter
from time import perf_counter_ns
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import exchange_check
from scripts.public_eval.enterprise_replay import quantiles
from scripts.public_eval.enterprise_verify import POLICY, require
from scripts.public_eval.exchange_analysis import COLUMNS, analyze, decode, measure
from scripts.public_eval.exchange_assessment import FROZEN, SECOND, agreement_table, secondary
from scripts.public_eval.exchange_service import run
from scripts.public_eval.exchange_wire import (
    GRADE,
    HOME,
    LOCK,
    PUBLIC,
    QUESTIONS,
    ROOT,
    SAMPLE,
    canonical,
    instruction,
    load,
    panel,
    question,
    save,
    sha,
)

TABLE = PUBLIC / "exchange-decisions.json"
REPORT = PUBLIC / "exchange-evaluation.json"
RELEASE = PUBLIC / "exchange-delivery.json"


def verify():
    require(sha(LOCK.read_bytes()) == FROZEN, "bad lock")
    spec = load(LOCK)
    for name, h in spec["files"].items():
        file = (ROOT / name).resolve()
        require(
            file.is_relative_to(ROOT) and sha(file.read_bytes()) in (h, POLICY.get(name)),
            "changed policy " + name,
        )
    sample = load(SAMPLE)
    documents = load(PUBLIC / "exchange-pdf-archive.json")
    urls = load(PUBLIC / "exchange-pdf.json")
    index = load(PUBLIC / "exchange-index.json")
    visits = load(PUBLIC / "exchange-visits.json")
    require(
        sha(canonical(documents)) == sample["archive"]
        and set(documents) == set(urls)
        and sha(canonical(urls)) == index["urls"],
        "source drift",
    )
    require(
        sha((PUBLIC / "exchange-visits.json").read_bytes()) == sample["visits"], "different visits"
    )
    booked = {
        k: sum(s["sources"][k]["groups"] for s in sample["groups"].values())
        for k in ("talk", "record")
    }
    counters = sample["counts"]
    require(
        booked["talk"] + counters.get("talk_short", 0) == visits["counts"]["selected"],
        "missing team",
    )
    require(
        sum(counters.values()) - counters.get("talk_short", 0) + booked["record"] == len(urls),
        "missing issuer",
    )
    return sample


def action(item):
    value = item["decision"]
    require(value in ("warn", "stop", "invalid", "pass"), "unknown action")
    return 0 if value == "pass" else 2 if value == "warn" else 1


def service(version):
    wire = HOME / f"test-{version}-wire.json"
    perf = load(HOME / f"test-{version}-timing.json")
    require(
        sha(wire.read_bytes()) == perf["outputs"] and load(wire)["version"] == perf["version"],
        "invalid replay",
    )
    return load(wire), perf


def capture():
    require(__version__ == "1.57.0", "run capture using the archived 1.57 package")
    hashes, items = panel("test")
    grade = load(GRADE)
    pack = load(HOME / "test-pack.json")
    require(
        grade["generations"] == hashes == pack["generations"] and grade["input"] == pack["input"],
        "mismatched first answers",
    )
    (old, p), (candidate, q) = [service(key) for key in ("base", "proposal")]
    require(old["input"] == candidate["input"] == sha(canonical(pack)), "wire inputs differ")
    groups = {}
    records = []
    ms = {"auto": [], "scan": []}
    original = exchange_check.choose
    flat = [(s, r) for s, group in items for r in group]
    for i, ((sample, answer), before, after, request) in enumerate(
        zip(flat, old["rows"], candidate["rows"], pack["rows"], strict=True)
    ):
        name, raw, status, refs, _ = answer
        require(
            request["id"] == before["id"] == after["id"] == sample[0] + "-" + name
            and raw == request["raw"],
            "wrong replay pair",
        )
        require(before["status"] == after["status"] == status, "different format")
        _, domain, key, _, attrs, turns = sample
        group = groups.setdefault((domain, key), len(groups) + 1)
        prefix = [
            group,
            domain,
            "role" if question(sample) == QUESTIONS[0] else "relation",
            len(turns),
            *attrs,
            *name.split("-"),
            status,
            refs,
        ]
        if status != "ok":
            records.append([*prefix, "", 0, 0, [], [], *([1] * 8)])
            continue
        require(
            before["daily"]["prompt"] == sha(instruction("prior").encode())
            and after["daily"]["prompt"] == sha(instruction("joint").encode()),
            "unmeasured instruction",
        )
        tried = {}
        actions = {}
        for method in ["auto", "scan"] if i % 2 else ["scan", "auto"]:
            trace = []

            def check(*args, _method=method, _trace=trace, **kw):
                t = perf_counter_ns()
                result = original(*args, **kw, exhaustive=_method == "scan", trace=_trace)
                ms[_method].append((perf_counter_ns() - t) / 1e6)
                return result

            with patch.object(exchange_check, "choose", check):
                live = run(request)
            require(live == after["daily"], "early stop changed a reported answer")
            tried[method] = trace
            actions[method] = action(live)
        reason = after["daily"]["reason"]
        records.append(
            [
                *prefix,
                reason if reason.startswith("exchange_") else "",
                before["local"]["attempts"],
                after["local"]["attempts"],
                tried["auto"],
                tried["scan"],
                action(before["daily"]),
                action(before["balanced"]),
                action(before["strict"]),
                actions["auto"],
                actions["scan"],
                action(after["strict"]),
                action(before["local"]),
                action(after["local"]),
            ]
        )
    if TABLE.exists():
        require(load(TABLE)["records"] == records, "changed paired results")
        return
    save(
        TABLE,
        {
            "order": list(COLUMNS),
            "records": records,
            "input": grade["input"],
            "readings": sha(GRADE.read_bytes()),
            "usage": {"base": p, "candidate": q},
            "timing": {mode: quantiles(values) for mode, values in ms.items()},
        },
    )


def read(sample, with_second):
    table = load(TABLE)
    grade = load(GRADE)
    require(
        table["input"] == sample["groups"]["test"]["input"] == grade["input"]
        and table["readings"] == sha(GRADE.read_bytes()),
        "changed reading",
    )
    generation = load(PUBLIC / "exchange-test-generation.json")
    require(
        {k: v["digest"] for k, v in generation.items()} == grade["generations"], "response mismatch"
    )
    other = load(SECOND) if with_second else None
    rows = decode(table, grade, sample, other)
    for k, item in generation.items():
        matches = [r for r in rows if r["size"] + "-" + r["arm"] == k]
        require(
            len(matches) == item["requests"]
            and Counter(r["state"] for r in matches) == item["state"]
            and sum(len(r["refs"]) > 1 for r in matches) == item["multiple_refs"],
            "wrong output population",
        )
    for key, field in (("base", "local_base"), ("candidate", "local_new")):
        require(
            table["usage"][key]["local_calls"] == sum(r[field] for r in rows),
            "wrong inference count",
        )
    if other:
        require(
            2 * len(set(other["codes"])) <= other["cost"]["calls"] <= 2 * len(rows),
            "inconsistent reader cost",
        )
    return rows


def report(sample, with_second):
    rows = read(sample, with_second)
    result = analyze(rows)
    if with_second:
        result["readers"] = agreement_table("".join(load(GRADE)["labels"]), load(SECOND)["codes"])
        result["secondary"] = sha(SECOND.read_bytes())
    return result | {"table": sha(TABLE.read_bytes())}


def delivered(sample, build):
    rows = read(sample, True)
    report = load(REPORT)
    actual = "joint" if report["joint"] else "prior"
    if build:
        wire, usage = service("release")
        require(usage["version"] == "1.58.0", "expected final delivery")
        values = []
        for row in wire["rows"]:
            if row["status"] != "ok":
                values.append([1, 1, 1, 1, 0])
                continue
            require(
                row["daily"]["prompt"] == sha(instruction(actual).encode()), "wrong default prompt"
            )
            values.append(
                [
                    *[action(row[m]) for m in ("daily", "balanced", "strict", "local")],
                    row["local"]["attempts"],
                ]
            )
        if RELEASE.exists():
            stored = load(RELEASE)
            # A rerun on another host has its own timer. The wire hash,
            # request counts, decisions and generator selection must agree.
            require(
                stored["states"] == values
                and all(
                    stored["usage"][k] == v
                    for k, v in usage.items()
                    if k not in ("p50_ms", "p95_ms")
                ),
                "changed 1.58 replay",
            )
        else:
            save(RELEASE, {"states": values, "usage": usage, "actual": actual})
    ledger = load(RELEASE)
    require(ledger["actual"] == actual, "unregistered generated prompt")
    for record, values in zip(rows, ledger["states"], strict=True):
        for name, value in zip(("daily", "hand", "tight", "optional"), values[:4], strict=True):
            require(value in (0, 1, 2), "bad service outcome")
            record[name] = "stop" if value == 1 else "pass"
            record[name + "_notice"] = value == 2
        require(
            record["daily"] == record["candidate" if report["activate"] else "base"],
            "changed shipping withdrawal",
        )
        require(
            record["optional"] == record["candidate_nli" if report["activate"] else "base_nli"],
            "changed optional decision",
        )
        require(values[-1] == record["local_base"], "changed inference count")
    return {
        mode: measure([r for r in rows if r["arm"] == actual], mode)
        for mode in ("daily", "hand", "tight", "optional")
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    for name in ("capture", "primary", "second", "release"):
        g.add_argument("--" + name, action="store_true")
    a = p.parse_args()
    sample = verify()
    if a.capture:
        capture()
    if a.second:
        save(SECOND, secondary("test"))
    out = report(sample, not (a.capture or a.primary))
    if a.second:
        save(REPORT, out)
    for k, b in out["arms"].items():
        print(
            k,
            {
                n: [r["miss"], r["R"], r["false"], r["A"], r["usable"], r["X"]]
                for n, r in b["scores"].items()
            },
        )
    print("activate", out["activate"], "joint", out["joint"])
    if a.primary or a.capture:
        save(HOME / "primary-result.json", out)
        return
    require(out == load(REPORT), "results changed")
    if not a.second:
        print("delivered", delivered(sample, a.release)["daily"])


if __name__ == "__main__":
    main()
