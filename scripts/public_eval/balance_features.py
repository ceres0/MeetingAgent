"""Produce numeric training data for two-sided evidence routing from closed studies."""

from collections import Counter
from unittest.mock import patch

from meeting_agent.studio import claim_guard, clause_policy, exchange_check, support_policy
from scripts.public_eval import balance_history as history
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC / "balance-training.json"
HISTORY = "0f9c491401b1cb1159ef600d037c81b59038956db9eae7d8f1e51b0aeacbce2a"


def trace(t, refs, c):
    data = dict(items=[dict(text=c, refs=refs)])
    with patch.multiple(clause_policy, GUARD="off", RECOVER=False):
        claim_guard.check_result("ask", data, t)
    h = (data.get("withheld") or [{}])[0]
    if "route" in h and h["issue"].startswith("exchange_"):
        return h["issue"], h
    return None


def extract():
    reports = history.study()
    require(sha(canonical([r.description() for r in reports])) == HISTORY, "different material")
    emitted = []
    counts = Counter()
    i = 0
    for request in reports:
        for j, t, refs, c, (g, d, _basis, v) in request.statements():
            i += 1
            if g == "U":
                counts["undecided"] += 1
                continue
            held = request.previous[j] == 1
            old = trace(t, refs, c) if held and request.status == "ok" else None
            if held and not old:
                counts["mandatory"] += 1
                continue
            local = exchange_check.nearby(t, {s["id"]: k for k, s in enumerate(t)}, refs)
            hit = support_policy.assess(local, refs, c, old)
            if hit is None:
                counts["no_proof" if held else "no_contrast"] += 1
                continue
            require((hit.channel == "supported") == held, "wrong direction")
            fields = {k: round(float(v), 6) for k, v in sorted(hit.fields.items()) if v}
            emitted.append(
                [i, request.panel, int(request.key), g, d, v, held, hit.hard, fields, hit.channel]
            )
    return dict(cohort=HISTORY, total=i, excluded=counts, rows=emitted)


def validate(data):
    require(
        data["cohort"] == HISTORY
        and data["total"] == 2536
        and sum(data["excluded"].values()) + len(data["rows"]) == data["total"],
        "incorrect count",
    )
    last = 0
    panels = {}
    for i, key, k, g, _detail, v, held, hard, features, channel in data["rows"]:
        require(
            type(i) is int
            and last < i <= data["total"]
            and type(k) is int
            and 1 <= k <= 879
            and key in history.PAST
            and panels.setdefault(k, key) == key
            and g in tuple("APTCOS")
            and v in ("A", "R", "U")
            and type(hard) is type(held) is bool
            and held == (channel == "supported")
            and channel in ("owner", "gap", "assumption", "edge", "supported")
            and (not hard or held)
            and (features or hard)
            and all(type(x) is float and 0 < x <= 1 for x in features.values()),
            "invalid measures",
        )
        last = i
    return data["rows"]


if __name__ == "__main__":
    data = extract()
    validate(data)
    save(DATA, data)
    require(load(DATA) == data, "changed fit table")
    print("eligible", len(data["rows"]), data["excluded"])
