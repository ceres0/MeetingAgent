"""Paired evaluation at the Studio boundary. Publish decisions without inputs or drafts."""

import argparse
import json
import statistics
import time
from collections import Counter

from meeting_agent import __version__
from meeting_agent.studio.measure_links import measure_issue
from meeting_agent.studio.qualifiers import review_change
from scripts.public_eval.blind_report import interval
from scripts.public_eval.blind_sources import PUBLIC, load, sha
from scripts.public_eval.enterprise_archive import WORK, canonical
from scripts.public_eval.enterprise_generate import GENERATORS, STUDIES, input_rows, panel, receipt
from scripts.public_eval.enterprise_history import BATCHES, OLD_STAGES, doubles, entry, single


def archived():
    for stage in OLD_STAGES:
        yield from single(stage)
    for batch in BATCHES.values():
        yield from doubles(batch)


def fresh(stage):
    record = load(receipt(stage))
    hashes, generations = panel(stage)
    if record["generations"] != hashes:
        raise ValueError("generator mismatch")
    for (k, kind, source, pair), labels in zip(generations, record["labels"], strict=True):
        for (model, raw, state, text), label in zip(pair, labels, strict=True):
            yield entry(stage, k, model, kind, model, source, text, label, raw, state, True)


def rate(n, d):
    return round(100 * n / d, 2) if d else None


def numbers(rows, target):
    c = Counter(r["label"] for r in rows)
    blocked = [r for r in rows if r[target] != "pass"]
    bad = Counter(r["label"] for r in blocked)
    stops = bad["A"]
    misses = c["R"] - bad["R"]
    short = sum(r["label"] == "A" and r["short"] and r[target] == "pass" for r in rows)
    edited = sum(r["label"] == "A" and not r["copy"] for r in rows)
    edited_bad = sum(r["label"] == "A" and not r["copy"] for r in blocked)
    return {
        "n": len(rows),
        **{k: c[k] for k in "ARUX"},
        "miss": misses,
        "miss_pct": rate(misses, c["R"]),
        "false": stops,
        "false_pct": rate(stops, c["A"]),
        "noncopy": edited,
        "noncopy_false": edited_bad,
        "noncopy_false_pct": rate(edited_bad, edited),
        "usable": short,
        "blocked": len(blocked),
        "uncertain_blocked": bad["U"],
        "warned": sum(bool(r[target + "_notice"]) and r[target] == "pass" for r in rows),
        "cost": [w * misses + stops for w in (1, 3, 5)],
    }


def comparison(rows, ci=True):
    result = {k: numbers(rows, k) for k in ("before", "after")}
    if ci:
        result["improvement_pp"] = interval(rows, rows, "after", "before")
    result["transitions"] = dict(
        Counter(
            r["label"]
            + ("+" if r["before"] == "pass" else "-")
            + (r["after"] if r["before"] == "pass" else r["before"])
            for r in rows
            if (r["before"] == "pass") != (r["after"] == "pass")
        )
    )
    return result


def acceptable(groups):
    a, b = (groups["all"][k] for k in ("before", "after"))
    # Compare integer counts against the frozen percentage point limits.
    return {
        "fewer_misses": b["miss"] < a["miss"],
        "lower_equal_cost": b["cost"][0] < a["cost"][0],
        "false_cost_limit": 100 * (b["false"] - a["false"]) <= 2 * a["A"],
        "useful_limit": 100 * (a["usable"] - b["usable"]) <= 2 * a["n"],
        "sources": all(
            groups[k]["after"]["miss"] <= groups[k]["before"]["miss"] for k in ("pdf", "web")
        ),
    }


def pack(rows, old):
    buckets = {"all": rows}
    if old:
        buckets.update(
            issuer=[r for r in rows if r["domain"] == "issuer"],
            retest=[r for r in rows if r["stage"] == "retest"],
            six=[r for r in rows if r["stage"] == "retest" and r["domain"] == "issuer"],
        )
    else:
        for key in ["web", "pdf", "large", "small", "cue", "plain"]:
            buckets[key] = [
                r for r in rows if key in (r["domain"], r["model"], "cue" if r["cue"] else "plain")
            ]
    return {
        k: comparison(v, k in {"all", "six", "retest", "issuer", "pdf", "web"})
        for k, v in buckets.items()
    }


def quantiles(ms):
    return {
        "n": len(ms),
        "p50": round(statistics.median(ms), 3),
        "p95": round(sorted(ms)[int(len(ms) * 0.95)], 3),
        "total": round(sum(ms), 2),
    }


def generation_costs(stage):
    summary = {}
    for size in GENERATORS:
        data = load(WORK / f"{stage}-{size}.json")
        summary[size] = {
            "generation_ms": quantiles([r["ms"] for r in data]),
            "input_tokens": sum(r["in"] for r in data),
            "output_tokens": sum(r["out"] for r in data),
        }
    return summary


def replay(stage):
    path = WORK / (stage + "-rows.json")
    base = load(path)
    old = stage == "archive"
    flags = {} if old else {r[0]: r[4] for r in input_rows(stage)}
    compared = []
    timing = []
    for previous, now in zip(base, archived() if old else fresh(stage), strict=True):
        if any(previous[k] != v for k, v in now.items() if k not in {"before", "notice"}):
            raise ValueError("responses must be identical")
        if previous["before"] == "pass" and now["status"] == "ok" and not previous["copy"]:
            start = time.perf_counter_ns()
            issue = (
                measure_issue(now["source"], now["claim"])[0]
                or review_change(now["source"], now["claim"])[0]
            )
            timing.append((time.perf_counter_ns() - start) / 1e6)
            if __version__ == "1.44.0" and now["before"] != (issue or "pass"):
                raise ValueError("alignment score and server disagree")
        r = {k: v for k, v in previous.items() if k not in {"source", "claim", "notice"}}
        r.update(
            before_notice=previous["notice"],
            after=now["before"],
            after_notice=now["notice"],
            cue=flags.get(now["key"]),
        )
        compared.append(r)
    groups = pack(compared, old)
    costs = {
        "hosted": 0,
        "extra_generation": 0,
        "extra_encoder": 0,
        "projection_ms_on_residual": quantiles(timing),
    }
    result = {
        "version": __version__,
        "stage": stage,
        "baseline": sha(path.read_bytes()),
        "pairs": sha(canonical(compared)),
        "groups": groups,
        "costs": costs,
    }
    if not old:
        costs.update(generation_costs(stage))
        result["gate"] = acceptable(groups)
        result["table"] = [
            [
                r[k]
                for k in (
                    "domain",
                    "cue",
                    "model",
                    "label",
                    "copy",
                    "short",
                    "before",
                    "after",
                    "before_notice",
                    "after_notice",
                )
            ]
            for r in compared
        ]
    out = WORK / (stage + "-" + __version__ + "-pairs.json")
    if out.exists() and load(out) != compared:
        raise ValueError("different decisions")
    out.write_bytes(canonical(compared))
    return result


def save(stage):
    result = replay(stage)
    path = PUBLIC / ("enterprise-" + stage + "-" + __version__.replace(".", "") + ".json")
    if path.exists():
        frozen = load(path)
        result["costs"]["projection_ms_on_residual"] = frozen["costs"]["projection_ms_on_residual"]
        if result != frozen:
            raise ValueError("do not overwrite an earlier experiment")
    else:
        if "table" in result:
            table = result.pop("table")
            compact = ",\n".join("    " + json.dumps(row) for row in table)
            output = (
                json.dumps(result, sort_keys=True, indent=2)[:-2]
                + ',\n  "table": [\n'
                + compact
                + "\n  ]\n}"
            )
        else:
            output = json.dumps(result, sort_keys=True, indent=2)
        if json.loads(output) != result | ({"table": table} if not stage == "archive" else {}):
            raise ValueError("cannot serialize outcome")
        path.write_text(output + "\n")
    for k, v in result["groups"].items():
        print(
            k,
            [
                (v[j]["miss"], v[j]["R"], v[j]["false"], v[j]["A"], v[j]["usable"], v[j]["n"])
                for j in ("before", "after")
            ],
        )
    print(result.get("gate"), result["costs"]["projection_ms_on_residual"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("archive", *STUDIES))
    save(p.parse_args().stage)
