"""Only numeric measurements of the thirteen closed cohorts are retained.

Rows have global request and item positions. The two older product results
are for measuring conditional errors only. They are not predictor inputs.
"""

import argparse
from collections import Counter

from meeting_agent.studio import exchange_check, support_probe
from scripts.public_eval import executive_regression, executive_service, summit_history
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.round_features import encode
from scripts.public_eval.turns_features import decode

HISTORY = "66a1ded827486d3b18fa2c609d2a46985a669078b9a87a78e476b5e8970afeac"
DATA = PUBLIC / "summit-training.json"


def reference():
    first = executive_regression.expand()[1]
    return {
        k: first[profile] + load(executive_service.target(side))["results"][name]["actions"]
        for k, profile, side, name in (
            ("shown", "off", "delivery", "delivery"),
            ("test", "attributed", "candidate", "attributed"),
        )
    }


def extract():
    work = summit_history.study()
    require(
        sha(canonical([r.description() for r in work])) == HISTORY, "different earlier requests"
    )
    previous = reference()
    records = []
    skipped = Counter()
    for r in work:
        i = r.index
        require(previous["shown"][i][1] == r.previous, "decision drift")
        passed = previous["shown"][i][0] == "ok"
        for j, turns, refs, text, (g, d, _, other) in r.statements():
            if not passed or g == "U":
                skipped["not_readable" if not passed else "uncertain"] += 1
                continue
            local = exchange_check.nearby(turns, {t["id"]: k for k, t in enumerate(turns)}, refs)
            probe = support_probe.inspect(local, refs, text)
            if not probe:
                skipped["bounded"] += 1
                continue
            records.append(
                [
                    [i, j],
                    r.panel,
                    int(r.key),
                    g,
                    d,
                    other,
                    r.previous[j],
                    previous["test"][i][1][j],
                    probe.family,
                    probe.features,
                ]
            )
    return dict(rows=records, skipped=skipped, input=HISTORY, total=4137)


def restore():
    data = decode(load(DATA))
    require(
        data["input"] == HISTORY
        and data["total"] == 4137
        and len(data["rows"]) + sum(data["skipped"].values()) == data["total"]
        and all(type(v) is int and v >= 0 for v in data["skipped"].values()),
        "different training data",
    )
    scores = reference()
    last = (-1, -1)
    for row in data["rows"]:
        (i, j), panel, key, g, detail, other, before, after, kind, f = row
        require(
            type(i) is int
            and type(j) is int
            and last < (i, j)
            and 0 <= i < len(scores["shown"])
            and 0 <= j < len(scores["shown"][i][1])
            and panel in summit_history.PAST
            and type(key) is int
            and 0 < key <= 1239
            and g in ("A", "P", "T", "C", "O", "S")
            and detail in ("", "主体", "发言", "共识", "暗因", "显因", "反向", "条件")
            and other in ("A", "R", "U")
            and scores["shown"][i][0] == "ok"
            and scores["shown"][i][1][j] == before
            and scores["test"][i][1][j] == after
            and kind in ("content", "edge", "owner")
            and f
            and all(type(v) is float and 0 < v <= 1 for v in f.values()),
            "invalid historical measurement",
        )
        last = (i, j)
    return data["rows"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        raw = encode(extract())
        if not DATA.exists():
            with DATA.open("xb") as stream:
                stream.write(raw)
        require(raw == DATA.read_bytes(), "changed evidence probes")
    print(len(restore()), "closed observations")
