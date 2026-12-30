"""Derive de-identified path observations for the first ten closed studies.

Only the extra columns and the new cohort are written. Old measurements must
have the same provenance, order, outcomes and full numeric representation.
"""

import argparse
from collections import Counter

from meeting_agent.studio import (
    claim_chain,
    claim_resolution,
    claim_sequence,
    exchange_check,
    predicate_review,
)
from scripts.public_eval import round_features as prior
from scripts.public_eval import turns_history as history
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

DATA = PUBLIC / "turns-training.json"
HISTORY = "3dec1711980042affc447d004fc19c26afe508463f1a93c1996736b30d6ba566"
OLD_SIZE = 3405
TOTAL = 3689
FAMILY = "chain_"


def earlier():
    return {row[0]: row for row in prior.validate(prior.decode(load(prior.DATA)))}


def extract():
    records = history.study()
    require(sha(canonical([r.description() for r in records])) == HISTORY, "different history")
    old = earlier()
    status = (
        load(PUBLIC / "round-history.json")["runs"]["off"]
        + load(PUBLIC / "round-run-delivery.json")["results"]["delivery"]["actions"]
    )
    rows = []
    rejected = Counter()
    n = 0
    for r, (result, actions) in zip(records, status, strict=True):
        require(r.previous == actions, "changed outcome")
        for j, turns, refs, text, (g, d, _basis, opinion) in r.statements():
            n += 1
            if result != "ok" or g == "U":
                rejected["early" if result != "ok" else "uncertain"] += 1
                continue
            pos = {t["id"]: k for k, t in enumerate(turns)}
            local = exchange_check.nearby(turns, pos, refs)
            held = actions[j] == 1
            meta = [n, r.panel, int(r.key), g, d, opinion, held]
            if n <= OLD_SIZE:
                if n not in old:
                    rejected["earlier_exclusion"] += 1
                    continue
                require(old[n][:7] == meta, "different historical row")
                base = {}
                hard, topic = old[n][7], old[n][9]
            else:
                issue = prior.first_issue(turns, refs, text) if held else ""
                if issue and issue not in prior.EARLY:
                    rejected["protected"] += 1
                    continue
                assessment = predicate_review.extract(local, refs, text)
                matrix = claim_sequence.compare(local, refs, text)
                if not assessment or not matrix:
                    rejected["outside"] += 1
                    continue
                topic = assessment.topic
                base = assessment.values | claim_resolution.pool(matrix)
                if held:
                    base["flag_" + issue] = 1.0
                proof = claim_resolution.direct(local, refs, text, False)
                hard = not held and bool(
                    base.get("two_sources") or (proof and proof[1]["route"]["action"] == "withhold")
                )
            analysis = claim_chain.measure(local, refs, text)
            require(analysis is not None, "bounds do not agree")
            rows.append([*meta, hard, topic, base | analysis[0]])
    require(n == TOTAL, "missing position")
    return dict(
        history=HISTORY,
        total=TOTAL,
        earlier=sha(prior.DATA.read_bytes()),
        skipped=rejected,
        rows=rows,
    )


def decode(archive):
    columns = archive["columns"]
    require(
        0 < len(columns) <= 640
        and columns == sorted(set(columns))
        and all(p.isascii() and p.replace("_", "").isalnum() and len(p) < 64 for p in columns),
        "invalid index",
    )
    result = {k: v for k, v in archive.items() if k not in ("columns", "numeric_digest", "rows")}
    items = []
    for row in archive["rows"]:
        codes = row[-1][::2]
        require(
            len(codes) * 2 == len(row[-1])
            and codes == sorted(set(codes))
            and all(type(k) is int and 0 <= k < len(columns) for k in codes),
            "invalid sparse vector",
        )
        items.append(
            row[:-1] + [{columns[k]: v for k, v in zip(codes, row[-1][1::2], strict=True)}]
        )
    result["rows"] = items
    require(sha(canonical(result)) == archive["numeric_digest"], "different measures")
    return result


def restore():
    old = earlier()
    data = decode(load(DATA))
    sample = data["rows"]
    require(
        data["history"] == HISTORY
        and data["total"] == TOTAL
        and data["earlier"] == sha(prior.DATA.read_bytes())
        and len(sample) == 3285
        and all(type(n) is int and n >= 0 for n in data["skipped"].values())
        and sum(data["skipped"].values()) + len(sample) == TOTAL
        and [r[0] for r in sample if r[0] <= OLD_SIZE] == list(old),
        "unregistered material",
    )
    last = 0
    rows = []
    for row in sample:
        i, panel, group, grade, detail, vote, held, hard, topic, f = row
        require(
            type(i) is int
            and last < i <= TOTAL
            and type(group) is int
            and grade in ("A", "P", "S", "T", "O", "C")
            and vote in ("A", "R", "U")
            and detail in ("", "主体", "发言", "共识", "暗因", "显因", "反向", "条件")
            and all(type(v) is bool for v in (held, hard, topic))
            and not (held and hard)
            and any(k.startswith(FAMILY) for k in f)
            and all(type(z) is float and 0 < z <= 1 for z in f.values()),
            "invalid measurement",
        )
        if i <= OLD_SIZE:
            require(
                old[i][:8] + [old[i][9]] == row[:-1] and all(k.startswith(FAMILY) for k in f),
                "earlier row changed",
            )
            f = f | old[i][-1]
        else:
            require(panel == "tenth" and 1104 < group <= 1136, "different fold")
        flags = {k[5:] for k in f if k.startswith("flag_")}
        require(len(flags) == int(held) and flags <= prior.EARLY, "unexpected outcome flag")
        rows.append([*row[:-2], False, topic, f])
        last = i
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    if parser.parse_args().capture:
        encoded = prior.encode(extract())
        if not DATA.exists():
            with DATA.open("xb") as f:
                f.write(encoded)
        require(DATA.read_bytes() == encoded, "changed inputs")
    print(len(restore()), "verified path observations")
