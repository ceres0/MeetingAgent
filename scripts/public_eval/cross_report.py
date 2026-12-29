"""Recount paired multi-turn decisions with no access to original meetings or checkpoints.

--capture and --release additionally require the local, sealed service replays.
"""

import argparse
from collections import Counter, defaultdict

from scripts.public_eval import cross_pdf
from scripts.public_eval import cross_wire as w
from scripts.public_eval.cross_assessment import SECOND, THRESHOLD
from scripts.public_eval.cross_inputs import SAMPLE
from scripts.public_eval.cross_metrics import METHODS, PRIMARY, SOURCES, STEPS, report
from scripts.public_eval.cross_service import NAMES, PROMPT
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, canonical, load, sha
from scripts.public_eval.enterprise_replay import quantiles
from scripts.public_eval.enterprise_verify import POLICY, require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.exchange_report import action
from scripts.public_eval.semantic_runner import save

TABLE = PUBLIC / "cross-decisions.json"
LIVE = PUBLIC / "cross-delivery.json"
REPORT = PUBLIC / "cross-evaluation.json"
FROZEN = "c6d6836568a7ec8e8c4f744ca058f079aac6fc4ddcf66e08409b800dbf6ee4a0"
COLS = (
    "group",
    "source",
    "ask",
    "turns",
    "people",
    "plain",
    "participant",
    "cause",
    "size",
    "state",
    "refs",
    "issue",
    "auto",
    "scan",
    *(k + "_calls" for k in PRIMARY),
    *METHODS,
)
MEASURE = {
    "base": ("base", "daily"),
    "first": ("first", "daily"),
    "candidate": ("candidate", "daily"),
    "strict": ("base", "strict"),
    "balanced": ("base", "balanced"),
    "first_strict": ("first", "strict"),
    "new_strict": ("candidate", "strict"),
    "new_balanced": ("candidate", "balanced"),
    "structure": ("candidate", "structural"),
    **{m + "_net": (m, "nli") for m in PRIMARY},
}
ISSUES = (
    "",
    "previous",
    "exchange_speaker",
    "exchange_join",
    "exchange_credit",
    "exchange_condition",
    "exchange_position",
    "measure_comparison",
)


def integrity():
    require(sha(w.LOCK.read_bytes()) == FROZEN, "incorrect candidate")
    for rel, stamp in load(w.LOCK)["files"].items():
        file = (ROOT / rel).resolve()
        # The 1.59 experiment remains pinned at 8411d6e. Permit only
        # the two separately fingerprinted dispatch/version files in later builds.
        allowed = {stamp}
        if rel in (
            "src/meeting_agent/studio/claim_guard.py",
            "src/meeting_agent/studio/intelligence.py",
        ):
            allowed.add(POLICY[rel])
        require(file.is_relative_to(ROOT) and sha(file.read_bytes()) in allowed, "drift " + rel)
    sample = load(SAMPLE)
    require(load(w.LOCK)["model_instruction"] == PROMPT, "unexpected instruction")
    first = load(PUBLIC / "exchange-pdf.json")
    records = cross_pdf.reader().archive()
    visits = PUBLIC / "cross-visits.json"
    require(
        sha(canonical(records)) == sample["archive"]
        and sha(visits.read_bytes()) == sample["visits"]
        and not set(first) & set(records),
        "source drift",
    )
    roster = load(visits)
    counts = sample["counts"]
    for group in ("team", "trade"):
        require(
            roster["counts"][group]
            == sample["sources"][group]["groups"] + counts[group + "_short"],
            "visit flow",
        )
    loss = sum(v for k, v in counts.items() if not k.endswith("_short"))
    require(loss + sample["sources"]["record"]["groups"] == len(records), "issuer flow")
    require(
        len(set(v[1][0] for v in roster["sessions"])) == len(roster["sessions"])
        and not {v[0] for v in load(PUBLIC / "exchange-visits.json")["records"]}
        & {v[1][0] for v in roster["sessions"]},
        "visit overlap",
    )
    dev = load(PUBLIC / "cross-development.json")
    fitted = dev["refit"]["prior"]
    for name in ("1.56", "1.58"):
        baseline = dev[name]["prior"]
        require(
            fitted["A"] == baseline["A"]
            and 100 * (fitted["false"] - baseline["false"]) <= 2 * baseline["A"],
            "past budget",
        )
    return sample


def wire(mode, pack):
    file = w.HOME / f"cross-{mode}-wire.json"
    replay = load(file)
    require(
        NAMES[replay["version"]] == mode
        and replay["input"] == sha(canonical(pack))
        and replay["nli"],
        "unknown service",
    )
    for req, r in zip(pack["rows"], replay["rows"], strict=True):
        require(req["id"] == r["id"] and req["status"] == r["state"], "row order mismatch")
        if r["state"] != "ok":
            continue
        require(
            all(r[m]["prompt"] == PROMPT for m in ("daily", "strict", "balanced", "nli")),
            "changed service prompt",
        )
    return replay["rows"], sha(file.read_bytes())


def record_decisions(path, record):
    """Keep the first wall clock and timing-dependent private replay receipt.
    A re-run must match all decisions, costs and input receipts."""
    if not path.exists():
        save(path, record)
        return
    stored = load(path)
    require(
        set(stored) == set(record)
        and all(
            stored[k] == v for k, v in record.items() if k not in {"timing", "replays", "replay"}
        ),
        "different service output",
    )

    def sizes(v):
        return v["n"] if "n" in v else {k: row["n"] for k, row in v.items()}

    require(sizes(stored["timing"]) == sizes(record["timing"]), "different timing count")


def capture():
    w.check()
    pack, order = w.packet()
    reading = load(w.GRADE)
    require(
        reading["pack"] == sha(canonical(pack))
        and reading["order"] == sha(canonical(order))
        and w.stats() == load(w.GEN),
        "unpaired verdicts",
    )
    groups = {}
    wires = {}
    stamps = {}
    times = defaultdict(list)
    for m in PRIMARY:
        wires[m], stamps[m] = wire(m, pack)
    items = []
    with w.isolated() as mod:
        hashes, examples = mod.panel("cross")
    require(reading["generations"] == hashes, "different responses")
    for sample, arms in examples:
        _, source, cluster, _, (people, plain, cause, participant), turns = sample
        number = groups.setdefault((source, cluster), len(groups) + 1)
        question = "role" if w.wire.question(sample) == w.wire.QUESTIONS[0] else "relation"
        for tag, _, status, refs, _ in arms:
            prefix = [
                number,
                source,
                question,
                len(turns),
                people,
                plain,
                participant,
                cause,
                tag.split("-")[0],
                status,
                refs,
            ]
            i = len(items)
            require(pack["rows"][i]["id"] == sample[0] + "-" + tag, "incorrect row index")
            if status != "ok":
                items.append([*prefix, "", [], [], 0, 0, 0, *[1 for _ in METHODS]])
                continue
            live = wires["candidate"][i]
            for name in PRIMARY:
                times[name].append(wires[name][i]["timing"]["daily"])
            for mode in ("auto", "scan"):
                times[mode].append(live["timing"][mode])
            reason = live["daily"]["reason"]
            fields = [
                reason if reason in ISSUES else "previous",
                live["auto"]["trace"],
                live["scan"]["trace"],
            ]
            calls = [wires[n][i]["nli"]["attempts"] for n in PRIMARY]
            outcomes = [action(wires[n][i][mode]) for n, mode in (MEASURE[k] for k in METHODS)]
            items.append([*prefix, *fields, *calls, *outcomes])
    record_decisions(
        TABLE,
        {
            "columns": list(COLS),
            "records": items,
            "timing": {k: quantiles(v) for k, v in times.items()},
            "replays": stamps,
            "grades": sha(w.GRADE.read_bytes()),
            "generation": sha(w.GEN.read_bytes()),
        },
    )


def validate_reading(row, entry):
    tag, basis, places = entry
    if row["state"] == "ok":
        require(tag != "X", "unknown exclusion")
        require(
            tag in ("A", "P", "U", "T", "C", "O", "S")
            and basis in ({"A"} if tag in ("A", "P") else {"U"} if tag == "U" else {"D", "I"}),
            "rating type",
        )
        require(
            isinstance(places, str)
            and places
            and sorted(set(places)) == list(places)
            and all(k in "12345678" and int(k) <= row["turns"] for k in places),
            "invalid turn basis",
        )
        if basis == "A":
            require(set(map(int, places)) <= set(row["refs"]), "unquoted support")
    else:
        require((tag, basis, places) == ("X", "", "") and not row["refs"], "unexpected label")
    row["grade"] = tag
    row["label"] = "A" if tag in ("A", "P") else tag if tag in ("U", "X") else "R"
    row["basis"] = basis


def set_mode(r, method, code):
    require(
        type(code) is int and code in (0, 1, 2) and (r["state"] == "ok" or code == 1),
        "illegal action",
    )
    r[method] = "stop" if code == 1 else "pass"
    r[method + "_notice"] = code == 2


def decode(sample, table, reading, gen, second=None):
    tags = reading["grades"]
    require(
        table["columns"] == list(COLS)
        and reading["input"] == sample["input"]
        and len(table["records"]) == len(tags) == 2 * sample["n"],
        "different panel size",
    )
    require(
        set(gen) == {"small", "large"}
        and {k + "-prior": v["digest"] for k, v in gen.items()} == reading["generations"],
        "generation coverage",
    )
    if second:
        require(
            second["threshold"] == THRESHOLD
            and second["generations"] == reading["generations"]
            and len(second["codes"]) == len(tags)
            and second["cost"]["calls"] == 2 * reading["unique"],
            "reviewer coverage",
        )
    rows = []
    for i, (vals, tag) in enumerate(zip(table["records"], tags, strict=True)):
        r = dict(zip(COLS, vals, strict=True))
        require(
            type(r["group"]) is int
            and r["group"] > 0
            and r["source"] in SOURCES
            and r["ask"] in ("role", "relation"),
            "unexpected source",
        )
        require(
            type(r["turns"]) is int
            and 4 <= r["turns"] <= 8
            and 2 <= r["people"] <= r["turns"]
            and all(type(r[k]) is bool for k in ("plain", "participant", "cause")),
            "turn facts",
        )
        require(
            r["state"] in ("ok", "format", "multiple", "empty") and r["issue"] in ISSUES,
            "unrecognized state",
        )
        require(
            bool(r["refs"]) == (r["state"] == "ok")
            and len(r["refs"]) == len(set(r["refs"])) <= 5
            and all(type(x) is int and 1 <= x <= r["turns"] for x in r["refs"]),
            "unrecognized citations",
        )
        require(
            all(
                type(r[k + "_calls"]) is int and 0 <= r[k + "_calls"] <= int(r["state"] == "ok")
                for k in PRIMARY
            ),
            "request count",
        )
        for key in ("auto", "scan"):
            require(
                all(t in STEPS for t in r[key]) and r[key] == [t for t in STEPS if t in r[key]],
                "repeated or unknown checks",
            )
        require(
            set(r["auto"]) <= set(r["scan"]) and (not r["scan"] or r["scan"] == list(STEPS)),
            "invalid stage coverage",
        )
        validate_reading(r, tag)
        r["key"] = (r["source"], r["group"])
        for k in METHODS:
            set_mode(r, k, r[k])
        require(r["base"] != "stop" or r["candidate"] == "stop", "removed fixed checks")
        require(
            r["structure"] != "stop" or r["candidate"] == "stop", "ranking bypassed direct evidence"
        )
        require(r["candidate"] != "stop" or r["new_strict"] == "stop", "strict relaxed")
        if second:
            vote = second["codes"][i]
            require(
                (
                    vote == "XXXX"
                    if tag[0] == "X"
                    else len(vote) == 4 and set(vote) <= set("ARU") and vote[1] in "AR"
                ),
                "invalid second reading",
            )
            r.update(raw=vote[0], other=vote[1], consistent=vote[2] == vote[3])
        rows.append(r)
    for i in range(0, len(rows), 2):
        a, b = rows[i : i + 2]
        require(
            {a["size"], b["size"]} == set(gen) and all(a[k] == b[k] for k in COLS[:8]),
            "unpaired generator answers",
        )
    total = sum(r["state"] == "ok" for r in rows)
    require(
        0 < reading["unique"] <= total and all(v["n"] == total for v in table["timing"].values()),
        "timing coverage",
    )
    require(len({r["group"] for r in rows}) == len({r["key"] for r in rows}), "group collision")
    for size, info in gen.items():
        group = [r for r in rows if r["size"] == size]
        require(
            len(group) == info["requests"]
            and Counter(r["state"] for r in group) == info["state"]
            and sum(len(r["refs"]) > 1 for r in group) == info["multiple_refs"],
            "different first answer statuses",
        )
    for k, v in sample["sources"].items():
        items = [r for r in rows[::2] if r["source"] == k]
        groups = Counter(r["key"] for r in items)
        require(
            len(items) == v["n"]
            and len(groups) == v["groups"]
            and max(groups.values()) <= (1 if k == "record" else 2),
            "inconsistent clustering",
        )
        require(
            Counter(str(r["turns"]) for r in items) == v["turns"]
            and sum(r["plain"] for r in items) == v["without_digits"]
            and sum(r["people"] >= 3 for r in items) == v["three_speakers"]
            and sum(r["participant"] for r in items) == v["participant_cue"]
            and sum(r["cause"] for r in items) == v["causal_cue"],
            "changed cohort",
        )
    return rows


def read(second):
    sample = integrity()
    data = load(TABLE)
    require(
        data["grades"] == sha(w.GRADE.read_bytes())
        and data["generation"] == sha(w.GEN.read_bytes()),
        "changed panel",
    )
    return decode(sample, data, load(w.GRADE), load(w.GEN), load(SECOND) if second else None)


def delivered(rows, expected, build):
    if build:
        pack = load(w.HOME / "cross-pack.json")
        require(sha(canonical(pack)) == load(w.GRADE)["pack"], "different inputs")
        results, stamp = wire("release", pack)
        entries = []
        for r in results:
            if r["state"] != "ok":
                entries.append([1, 1, 1, 1, 0])
                continue
            entries.append(
                [action(r[k]) for k in ("daily", "strict", "balanced", "nli")]
                + [r["nli"]["attempts"]]
            )
        record_decisions(
            LIVE,
            {
                "replay": stamp,
                "entries": entries,
                "expected": expected,
                "timing": quantiles([v["timing"]["daily"] for v in results if v["state"] == "ok"]),
            },
        )
    actual = load(LIVE)
    require(actual["expected"] == expected, "shipping branch mismatch")
    for entry, r in zip(actual["entries"], rows, strict=True):
        for method, v in zip(("daily", "tight", "middle", "net"), entry[:-1], strict=True):
            set_mode(r, method, v)
        require(
            r["daily"] == r[expected] and r["net"] == r[expected + "_net"],
            "delivery changed release decision",
        )
        require(entry[-1] == r[expected + "_calls"], "changed inference count")
        if expected == "candidate":
            require(
                r["middle"] == r["new_balanced"]
                and r["tight"] == r["new_strict"]
                and r["daily_notice"] == r["candidate_notice"],
                "different opt-in modes or notices",
            )
    return {k: measure(rows, k) for k in ("daily", "middle", "tight", "net")}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    opt = p.add_mutually_exclusive_group()
    for name in ("capture", "primary", "second", "release"):
        opt.add_argument("--" + name, action="store_true")
    a = p.parse_args()
    if a.capture:
        capture()
    incomplete = a.primary or a.capture
    rows = read(not incomplete)
    result = report(rows, not incomplete)
    result["table"] = sha(TABLE.read_bytes())
    for k, v in result["scores"].items():
        print(
            k,
            *[v[t] for t in ("miss", "R", "false", "A", "useful", "partial", "U", "X")],
            v["miss_by_type"],
        )
    print(result["gate"], result["release"], result["calls"])
    if incomplete:
        save(w.HOME / "cross-primary.json", result)
        return
    result["secondary"] = sha(SECOND.read_bytes())
    if a.second:
        save(REPORT, result)
    require(load(REPORT) == result, "different paired metrics")
    if not a.second:
        print("shipped", delivered(rows, result["release"], a.release)["daily"])


if __name__ == "__main__":
    main()
