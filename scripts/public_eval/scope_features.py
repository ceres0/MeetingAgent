"""Regenerate local statement measures from the eight closed service replays."""

from collections import Counter
from unittest.mock import patch

from meeting_agent.studio import (
    claim_guard,
    clause_policy,
    exchange_check,
    predicate_relief,
    predicate_review,
    support_conflicts,
)
from scripts.public_eval import scope_history as history
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC / "scope-training.json"
HISTORY = "3ac3c80c22289e524f1f1137eb19ed72ed12354bdb813eeb5744f7f829ca8606"
EARLY = {
    "exchange_position",
    "exchange_join",
    "exchange_condition",
    "exchange_credit",
    "modality",
    "commitment",
    "condition",
}


def statuses():
    # The raw parser status in the oldest cohorts does not include all
    # subsequent value checks. Bind to the service response instead.
    return (
        load(PUBLIC / "balance-history.json")["runs"]["off"]
        + load(PUBLIC / "balance-run-delivery.json")["results"]["delivery"]["actions"]
    )


def first_issue(turns, refs, text):
    reply = {"items": [{"refs": list(refs), "text": text}]}
    with patch.multiple(clause_policy, GUARD="off", RECOVER=False):
        claim_guard.check_result("ask", reply, turns)
    require(len(reply.get("withheld", [])) == 1, "expected a blocked claim in original service")
    return reply["withheld"][0]["issue"]


def extract():
    records = history.study()
    require(
        sha(canonical([r.description() for r in records])) == HISTORY, "wrong historical cohort"
    )
    prior = statuses()
    admitted = []
    skipped = Counter()
    decisions = []
    n = 0
    for request, (status, actions) in zip(records, prior, strict=True):
        require(request.previous == actions, "different comparison unit")
        for j, turns, refs, text, (g, d, _basis, opinion) in request.statements():
            n += 1
            if status != "ok" or g == "U":
                skipped["before" if status != "ok" else "unrated"] += 1
                continue
            held = actions[j] == 1
            issue = first_issue(turns, refs, text) if held else ""
            if held:
                decisions.append([n, issue])
            if held and issue not in EARLY:
                skipped["protected"] += 1
                continue
            local = exchange_check.nearby(turns, {t["id"]: k for k, t in enumerate(turns)}, refs)
            result = predicate_review.extract(local, refs, text)
            if not result:
                skipped["bounds"] += 1
                continue
            x = result.values
            hard = not held and bool(
                support_conflicts.contrast(local, refs, text) or x.get("two_sources")
            )
            release = bool(held and predicate_relief.permits(issue, local, refs, text, x))
            admitted.append(
                [
                    n,
                    request.panel,
                    int(request.key),
                    g,
                    d,
                    opinion,
                    held,
                    hard,
                    release,
                    result.topic,
                    x,
                ]
            )
    return dict(history=HISTORY, total=n, skipped=skipped, first=decisions, rows=admitted)


def validate(data):
    rows = data["rows"]
    require(
        data["history"] == HISTORY
        and data["total"] == 3050
        and len(rows) + sum(data["skipped"].values()) == data["total"]
        and all(type(v) is int and v >= 0 for v in data["skipped"].values()),
        "unaccounted training data",
    )
    issues = dict(data["first"])
    require(
        len(issues) == len(data["first"]) and set(issues.values()) <= set(claim_guard.REASONS),
        "bad issue names",
    )
    bound = {}
    last = 0
    for i, study, group, g, d, v, held, hard, positive, reported, x in rows:
        require(
            type(i) is int
            and last < i <= 3050
            and study in history.PAST
            and type(group) is int
            and 1 <= group <= 1024
            and bound.setdefault(group, study) == study
            and g in ("A", "P", "T", "C", "O", "S")
            and d in ("", "主体", "发言", "共识", "暗因", "显因", "反向", "条件")
            and v in ("R", "A", "U")
            and all(type(b) is bool for b in (held, hard, positive, reported))
            and held == (i in issues)
            and (not held or (issues[i] in EARLY and not hard))
            and (not positive or held)
            and x
            and all(
                k.isascii() and len(k) < 60 and type(a) is float and 0 < a <= 1
                for k, a in x.items()
            ),
            "invalid feature row",
        )
        last = i
    return rows


if __name__ == "__main__":
    data = extract()
    validate(data)
    save(DATA, data)
    require(load(DATA) == data, "changed prior measures")
    print("admitted", len(data["rows"]), data["skipped"])
