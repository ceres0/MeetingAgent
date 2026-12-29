"""Regenerate local statement measures from the nine closed service replays."""

from collections import Counter
from unittest.mock import patch

from meeting_agent.studio import (
    claim_guard,
    claim_resolution,
    claim_sequence,
    clause_policy,
    exchange_check,
    predicate_review,
)
from scripts.public_eval import round_history as history
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require

DATA = PUBLIC / "round-training.json"
HISTORY = "8a57fcc33a30f015edb3f1558d60e370479aa820b648e5801a6026adfd8e110a"
EARLY = {
    "exchange_position",
    "exchange_join",
    "exchange_condition",
    "exchange_credit",
    "modality",
    "commitment",
    "polarity",
    "question",
    "condition",
}


def statuses():
    # The raw parser status in the oldest cohorts does not include all
    # subsequent value checks. Bind to the service response instead.
    return (
        load(PUBLIC / "scope-history.json")["runs"]["off"]
        + load(PUBLIC / "scope-run-delivery.json")["results"]["delivery"]["actions"]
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
            chunks = claim_sequence.compare(local, refs, text)
            if not chunks:
                skipped["scope"] += 1
                continue
            x = result.values | claim_resolution.pool(chunks)
            if held:
                x["flag_" + issue] = 1.0
            proof = claim_resolution.direct(local, refs, text, False)
            hard = not held and bool(
                x.get("two_sources") or (proof and proof[1]["route"]["action"] == "withhold")
            )
            release = (
                held
                and issue in ("condition", "exchange_condition")
                and claim_resolution.stable_report(local, refs, text, x)
            )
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
        and data["total"] == 3405
        and len(rows) == 3048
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
            and last < i <= 3405
            and study in history.PAST
            and type(group) is int
            and 1 <= group <= 1104
            and bound.setdefault(group, study) == study
            and g in ("A", "P", "T", "C", "O", "S")
            and d in ("", "主体", "发言", "共识", "暗因", "显因", "反向", "条件")
            and v in ("R", "A", "U")
            and all(type(b) is bool for b in (held, hard, positive, reported))
            and held == (i in issues)
            and (not held or (issues[i] in EARLY and not hard))
            and (not positive or held)
            and {k for k in x if k.startswith("flag_")}
            == ({"flag_" + issues[i]} if held else set())
            and x
            and all(
                k.isascii() and len(k) < 60 and type(a) is float and 0 < a <= 1
                for k, a in x.items()
            ),
            "invalid feature row",
        )
        last = i
    return rows


def encode(data):
    """Keep each anonymous observation on a single line, with a shared codebook."""
    columns = sorted({k for row in data["rows"] for k in row[-1]})
    codes = {k: i for i, k in enumerate(columns)}
    header = {k: v for k, v in data.items() if k != "rows"} | {
        "columns": columns,
        "numeric_digest": sha(canonical(data)),
    }
    lines = []
    for row in data["rows"]:
        vector = [z for k in sorted(row[-1]) for z in [codes[k], row[-1][k]]]
        lines.append(canonical(row[:-1] + [vector]))
    return canonical(header)[:-1] + b',\n"rows":[\n' + b",\n".join(lines) + b"\n]}\n"


def decode(archive):
    columns = archive["columns"]
    require(len(columns) == 518 and columns == sorted(set(columns)), "invalid feature index")
    data = {k: v for k, v in archive.items() if k not in ("columns", "numeric_digest", "rows")}
    rows = []
    for r in archive["rows"]:
        keys = r[-1][::2]
        require(
            len(r[-1]) == 2 * len(keys)
            and all(type(x) is int and 0 <= x < len(columns) for x in keys)
            and keys == sorted(set(keys)),
            "invalid sparse row",
        )
        rows.append(r[:-1] + [{columns[i]: v for i, v in zip(keys, r[-1][1::2], strict=True)}])
    data["rows"] = rows
    require(archive["numeric_digest"] == sha(canonical(data)), "lossy sample representation")
    return data


def write(data):
    encoded = encode(data)
    if not DATA.exists():
        with DATA.open("xb") as fh:
            fh.write(encoded)
    require(DATA.read_bytes() == encoded and decode(load(DATA)) == data, "changed measurements")


if __name__ == "__main__":
    data = extract()
    validate(data)
    write(data)
    print("admitted", len(data["rows"]), data["skipped"])
