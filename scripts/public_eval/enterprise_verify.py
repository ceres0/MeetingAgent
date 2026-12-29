"""Verify the public enterprise ledgers offline, without text, checkpoints or model calls.

The paired public tables allow recounting decisions and cluster intervals. Original text,
issuer identity and private replay hashes must be checked separately during collection.
For historical outputs only aggregate identities can be checked.
"""

import argparse
import re
from collections import Counter
from pathlib import Path

from meeting_agent.studio.qualifier_weights import COEFFICIENTS, THRESHOLD
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha
from scripts.public_eval.enterprise_archive import SOURCES, canonical, ordered
from scripts.public_eval.enterprise_replay import GENERATORS, pack, rate

FINAL = "1.46.0"
PRIOR = ("1.44.0", "1.45.0")
FIELDS = (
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
# Immutable pre-test source ledgers. Hash JSON values, independent of indentation.
PINS = {
    "archive": "f216526979671416d2dafc0953c727bbaf24d5c8b785f64f4d182ade9a99df6d",
    "long-archive": "6a14f95bcf8984006e321dd5892c04aaf20cc4f762b0d4cd941805bd8940790b",
    "sample": "8819513258abaed643dfafed3b7b1c0cf51fd00e61b76b236853ee2d89e8c7e9",
    "long-sample": "65a48dc600dc07b5f643b4e4cbdb58edf7b4415d42fddef1b3adaff8167d349d",
    "history": "abc00ad9b52a6dd2fcb150cd0be24cc9c71b026f8c2cf1c16c197e3053042d89",
    "bridge-reading": "79575a6bbf7d6de0705f1cae5d2b35fce958769fa64c077e4e8e7f024df69a6b",
    "freeze": "090cd1f8a96b44d6fae8d1947bd77c79eef0bee3c9583eb9d7213f0dfa20d891",
}
DIGEST = re.compile("[a-f0-9]{64}")
# Keep the historical ledger immutable. Compare changed product files
# against the shipped policy, not the 1.46 implementation at 79791fe.
# The intermediate opt-in implementation is separately pinned at 8e600fc.
POLICY = {
    "src/meeting_agent/studio/turn_alignment.py": "ff488622a772ae616c4d3e1ab82e2ba16dd69fba839b4209c051531e94ab9ca7",
    "src/meeting_agent/studio/claim_guard.py": "d7e1a0a4e2531d7316b900c2c38279590dfc0c2d6700292aeaad1f14736fc230",
    "src/meeting_agent/studio/intelligence.py": "a2816ae4605e76407cb53d5ee6b126d1ec6708df09b80267386ef946981b9971",
    "src/meeting_agent/studio/meaning.py": "880ccaea5474a38b41024b11dd3a20b2b16f9a823acca95237ff99b2f234d092",
    "src/meeting_agent/studio/rewrite.py": "4edd7f37b791ef44733bd339b71ce710fbc291dc389955a6eaf628272a703d39",
    "src/meeting_agent/studio/release_policy.py": "0e738d8fefcd9b51c3067a0844cafda899ab93bd4b826a745d494a419e4866a7",
    "scripts/public_eval/semantic_report.py": "8193781d2ec42208cb077613ef0a34d3958224edabd99b25a9ed7a9d4c4f627b",
    "scripts/public_eval/selective_report.py": "cd618bc6122d5198cbd37d3bb04922f03531d42283ce4069b36b9bd41d417fd0",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(name):
    result = load(PUBLIC / f"enterprise-{name}.json")
    if name in PINS:
        require(sha(canonical(result)) == PINS[name], f"changed ledger {name}")
    return result


def sources():
    seen, content, samples = set(), set(), {}
    for prefix, stages in [("", {"bridge", "sealed"}), ("long-", {"long"})]:
        raw, sample = read(prefix + "archive"), read(prefix + "sample")
        batches = sample["batches"]
        require(set(batches) == stages, "missing sample")
        for kind in SOURCES:
            records, counts = raw[kind], sample["counts"][kind]
            require(set(records) == set(ordered(kind, prefix)), "different source index")
            require(
                len(records) == counts["total"] and sum(counts.values()) == 2 * len(records),
                "sampling losses",
            )
            for url, stamp in records.items():
                key = (kind, Path(url).stem)
                require(key not in seen, "repeated activity or PDF number")
                seen.add(key)
                if DIGEST.fullmatch(stamp):
                    require(stamp not in content, "repeated content")
                    content.add(stamp)
            losses = Counter(
                "unavailable_" + s for s in records.values() if not DIGEST.fullmatch(s)
            )
            require(
                losses == {k: v for k, v in counts.items() if k.startswith("unavailable_")},
                "fetch losses",
            )
            require(
                sum(v["domains"][kind] for v in batches.values()) == counts["selected"],
                "source allocation",
            )
        for batch in batches.values():
            require(
                sum(batch["years"].values()) == sum(batch["domains"].values()) == batch["n"],
                "year or source totals",
            )
        samples.update(batches)
    require(len({s["input"] for s in samples.values()}) == len(samples), "reused input")
    return samples


def check_freeze(record, batches):
    fit = read("fit")
    require(
        record["version"] == FINAL and record["threshold"] == THRESHOLD == fit["threshold"],
        "candidate changed",
    )
    require(fit["coefficient_count"] == len(COEFFICIENTS), "coefficient count changed")
    require(
        record["files"].get("src/meeting_agent/studio/qualifier_weights.py") == fit["weights"],
        "fitted weights changed",
    )
    require(
        record["inputs"] == {s: batches[s]["input"] for s in ("long", "sealed")}, "input changed"
    )
    require("src/meeting_agent/studio/qualifiers.py" in record["files"], "missing qualifier pin")
    for name, digest in record["files"].items():
        path = (ROOT / name).resolve()
        require(
            any(
                path.is_relative_to(ROOT / p)
                for p in (
                    "scripts/public_eval",
                    "src/meeting_agent",
                    "docs/studio/field-validation",
                )
            ),
            "unexpected freeze path",
        )
        require(
            digest == read("freeze")["files"].get(name)
            and sha(path.read_bytes()) == POLICY.get(name, digest),
            f"candidate file changed {name}",
        )


def expand(table, review, sample):
    n, labels = sample["n"], review["labels"]
    require(review["input"] == sample["input"], "reading input")
    require(len(labels) == n and len(table) == 2 * n, "incomplete pairs")
    require(
        set(review["generations"]) == set(GENERATORS)
        and all(DIGEST.fullmatch(v) for v in review["generations"].values()),
        "generation receipts",
    )
    rows = []
    for i, label in enumerate(labels):
        pair = table[2 * i : 2 * i + 2]
        require(all(len(entry) == len(FIELDS) for entry in pair), "table width")
        require(pair[0][:2] == pair[1][:2] and pair[0][0] in SOURCES, "unpaired source")
        require({entry[2] for entry in pair} == set(GENERATORS), "unpaired models")
        require(
            re.fullmatch("[ARUX]{2}", label) and label == pair[0][3] + pair[1][3],
            "masked label drift",
        )
        for entry in pair:
            row = dict(zip(FIELDS, entry, strict=True), key=i)
            require(
                all(
                    type(row[f]) is bool
                    for f in ("cue", "copy", "short", "before_notice", "after_notice")
                ),
                "table flags",
            )
            require(not (row["copy"] and row["short"]), "copy counted as compressed")
            for arm in ("before", "after"):
                require(re.fullmatch("[a-z_]{1,64}", row[arm]), "invalid status")
                require(
                    not row[arm + "_notice"] or row[arm] == "pass", "warning counted as withheld"
                )
                require(row["label"] != "X" or row[arm] != "pass", "invalid answer passed")
            rows.append(row)
    require(Counter(r["domain"] for r in rows[::2]) == sample["domains"], "source counts")
    require(sum(r["cue"] for r in rows[::2]) == sample["cues"], "strata counts")
    return rows


def gate(groups):
    before, after = (groups["all"][k] for k in ("before", "after"))
    return {
        "fewer_misses": after["miss"] < before["miss"],
        "lower_equal_cost": after["miss"] + after["false"] < before["miss"] + before["false"],
        "false_cost_limit": after["false"] - before["false"] <= before["A"] // 50,
        "useful_limit": before["usable"] - after["usable"] <= before["n"] // 50,
        "sources": all(groups[k]["after"]["miss"] <= groups[k]["before"]["miss"] for k in SOURCES),
    }


def paired(report, review, sample):
    rows = expand(report["table"], review, sample)
    groups = pack(rows, old=False)
    require(
        canonical(groups) == canonical(report["groups"]), "paired outcomes or cluster intervals"
    )
    require(canonical(gate(groups)) == canonical(report["gate"]), "deployment criteria")
    costs = report["costs"]
    for size in GENERATORS:
        model = costs[size]
        require(model["generation_ms"]["n"] == sample["n"], "model calls")
        require(
            0 < model["input_tokens"] <= sample["n"] * 1200 and model["output_tokens"] >= 0,
            "model tokens",
        )
    eligible = sum(r["before"] == "pass" and not r["copy"] for r in rows)
    require(costs["projection_ms_on_residual"]["n"] == eligible, "residual denominator")
    # Reuse exactly the same responses, including left/right order and visible advice.
    return (
        report["baseline"],
        [entry[:7] + entry[8:9] for entry in report["table"]],
        [costs[k] for k in GENERATORS],
    )


def archive(report, history):
    require(report["baseline"] == history["digest"], "archive replay hash")
    require(
        report["costs"]["projection_ms_on_residual"]["n"] == history["groups"]["all"]["eligible"],
        "archive residual denominator",
    )
    require(set(report["groups"]) == {"all", "issuer", "retest", "six"}, "archive scope")
    for scope, group in report["groups"].items():
        old = history["groups"][scope]
        a, b = group["before"], group["after"]
        require(
            (a["false"], a["miss"], a["usable"]) == (old["false_stop"], old["miss"], old["useful"]),
            "baseline drift",
        )
        require(group["improvement_pp"]["clusters"] * 2 == old["n"], "historical clusters")
        for arm in (a, b):
            require(all(arm[k] == old.get(k, 0) for k in "ARUXn"), "historical population")
            miss, false = arm["miss"], arm["false"]
            require(arm["cost"] == [w * miss + false for w in (1, 3, 5)], "historical costs")
            require(
                arm["blocked"] == arm["R"] - miss + false + arm["uncertain_blocked"] + arm["X"],
                "historical withheld",
            )
            require(
                arm["miss_pct"] == rate(miss, arm["R"])
                and arm["false_pct"] == rate(false, arm["A"]),
                "historical rates",
            )
        delta = Counter()
        for name, count in group["transitions"].items():
            delta[name[0]] += count if name[1] == "+" else -count
        require(
            (delta["A"], delta["R"], delta["U"])
            == (
                b["false"] - a["false"],
                a["miss"] - b["miss"],
                b["uncertain_blocked"] - a["uncertain_blocked"],
            ),
            "historical transitions",
        )


def outcome(stage, version):
    report = read(stage + "-" + version.replace(".", ""))
    require((report["stage"], report["version"]) == (stage, version), "replay version")
    require(all(DIGEST.fullmatch(report[k]) for k in ("baseline", "pairs")), "replay receipts")
    require(
        all(report["costs"][k] == 0 for k in ("hosted", "extra_generation", "extra_encoder")),
        "unexpected inference cost",
    )
    return report


def verify_draft(record, version, stage, review, table):
    require(record["version"] == version and record["stage"] == stage, "draft version")
    require(
        record["generation"] == review["generations"]["small"]
        and record["input"] == review["input"],
        "draft identity",
    )
    small = [item[3] for item in table if item[2] == "small"]
    require(set(record["modes"]) == {"plain", "optional"}, "draft modes")
    for name, data in record["modes"].items():
        visible = data["visible"]
        require(len(visible) == len(small) and set(visible) <= set("10"), "draft decisions")
        total = Counter(small)
        shown = Counter(k for flag, k in zip(visible, small, strict=True) if flag == "1")
        count = data["tally"]
        for k in "RAUX":
            require(
                count.get(k, 0) == total[k] and count.get("draft_" + k, 0) == shown[k],
                "draft denominator",
            )
        hidden = sum(n for key, n in count.items() if key.startswith("source_only_"))
        require(
            shown["X"] == 0 and count["shown"] == sum(shown.values()) == len(small) - hidden,
            "draft coverage",
        )
        n = data["attempts"] - data["skipped"]
        require(0 <= n <= data["attempts"] <= len(small), "inference attempts")
        if name == "plain" or n == 0:
            require(n == 0 and not data["ms"] and not data["tokens"], "unexpected model use")
        else:
            require(
                n == data["ms"]["n"] and n <= data["tokens"] <= 384 * n, "inference denominator"
            )


def verify(*, development=False):
    samples, history = sources(), read("history")
    for name, field in [("alignment", "source"), ("encoders", "source"), ("fit", "input")]:
        require(read(name)[field] == history["digest"], "different training archive")
    versions = (*PRIOR, FINAL)
    check_freeze(read("freeze"), samples)
    for version in versions:
        archive(outcome("archive", version), history)
    seen = set()
    for stage in ["bridge"] if development else samples:
        review = read(stage + "-reading")
        for digest in review["generations"].values():
            require(digest not in seen, "reused generations")
            seen.add(digest)
        original = None
        for version in versions if stage == "bridge" else (FINAL,):
            report = outcome(stage, version)
            same = paired(report, review, samples[stage])
            require(original is None or original == same, "different baseline pairs")
            original = same
            scores = report["groups"]["all"]["after"]
            print(
                version,
                stage,
                scores["n"],
                scores["miss"],
                scores["false"],
                scores["usable"],
                all(report["gate"].values()),
            )
        for v in ("1.43.0", FINAL):
            draft = read("draft-" + stage + "-" + v.replace(".", ""))
            verify_draft(draft, v, stage, review, report["table"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--development",
        action="store_true",
        help="Verify the transfer replays and frozen candidate before final scoring.",
    )
    verify(development=parser.parse_args().development)
