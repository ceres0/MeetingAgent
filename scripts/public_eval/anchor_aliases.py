"""Frozen one-to-one substitutions to diagnose dependence on synthetic speaker labels."""

import argparse
import json
import re
from collections import Counter
from string import ascii_uppercase

from meeting_agent import __version__
from scripts.public_eval import anchor_service as run
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "anchor-alias-plan.md"
OUT = PUBLIC / "anchor-aliases.json"
TAG = re.compile("发言人[A-Z]")
SHORT = re.compile(r"(?<![a-zA-Z0-9])[A-Z](?![a-zA-Z0-9])")
NAMES = (
    "林初 沈澄 许予 方芃 陶薇 江楠 何弈 夏宛 尹桥 柳玥 叶舟 谢辰 关洵 郭悦 季栩 陆晨 谷岳 苏叶 宋可 唐依 卢悠 吴语 白枫 杜皓 赵允 安寻"
).split()
MODES = {
    "previous": ("previous",),
    "candidate": ("aligned", "guarded", "only_proofs", "uniform", "uniform_high"),
}


def path(side):
    return PUBLIC / ("anchor-alias-" + side + ".json")


def transform(record, lookup):
    expression = re.compile("|".join(map(re.escape, sorted(lookup, key=len, reverse=True))))

    def change(v):
        return expression.sub(lambda m: lookup[m[0]], v)

    payload = record["payload"]
    turns = [[i, change(name), change(t)] for i, name, t in payload["turns"]]
    raw = json.loads(record["raw"])
    for row in raw["items"]:
        row["text"] = change(row["text"])
    return record | {
        "payload": payload | {"turns": turns},
        "raw": json.dumps(raw, ensure_ascii=False),
    }


def variants(record):
    turns = record["payload"]["turns"]
    people = {n for _, n, _ in turns}
    if not people or not all(TAG.fullmatch(v) for v in people):
        return "labels", []
    require(len(set(NAMES)) == 26, "non-unique pseudonyms")
    maps = [
        {s: "发言人" + ascii_uppercase[(ascii_uppercase.index(s[-1]) + 13) % 26] for s in people},
        {s: NAMES[ascii_uppercase.index(s[-1])] for s in people},
    ]
    content = json.loads(record["raw"])
    statements = [v["text"] for v in content["items"]]
    question = record["payload"]["question"]
    blob = "\n".join([*(t for _, _, t in turns), *statements])
    if set(TAG.findall(blob)) - people:
        return "someone_else", []
    if set(SHORT.findall(TAG.sub(" ", blob))) & {v[-1] for v in people}:
        return "bare", []
    if any(v in blob for v in maps[1].values()):
        return "collision", []
    if TAG.search(question) or any(n in question for n in maps[1].values()):
        return "question", []
    changes = []
    for mapping in maps:
        shifted = transform(record, mapping)
        undo = transform(shifted, {v: k for k, v in mapping.items()})
        if record["payload"] != undo["payload"] or json.loads(undo["raw"]) != content:
            return "ambiguous", []
        changes.append(shifted)
    return [bool(TAG.search(s)) for s in statements], changes


def capture():
    side = run.PANELS[__version__]
    require(side in MODES, "only on reference and research snapshots")
    run.check(side)
    control = load(run.target(side))
    original = load(run.HOME / "cross-pack.json")
    votes = load(run.GRADE)
    order = load(PUBLIC / "anchor-sample.json")["schedule"]
    require(sha(canonical(original)) == votes["pack"] == control["pack"], "changed prompts")
    sheet = []
    for i, (r, (_, items)) in enumerate(zip(original["rows"], votes["requests"], strict=True)):
        if order[i // 2][0] == "company":
            continue
        mask, rendered = variants(r) if items else ("no_claim", [])
        scores = {}
        if rendered:
            for mode in MODES[side]:
                with run.arm(mode):
                    compare = [run.runner.one(x, len(items), mode) for x in [r, *rendered]]
                require(control["results"][mode]["actions"][i] == compare[0], "different baseline")
                scores[mode] = compare[1:]
        sheet.append([i, mask, scores])
    save(path(side), dict(side=side, study=sha(run.target(side).read_bytes()), items=sheet))
    print(side, len(sheet), sum(bool(t[2]) for t in sheet))


def effects(pairs):
    shifts = Counter()
    for row, code in pairs:
        require(code in (0, 1, 2) and type(code) is int, "bad variant action")
        before = 1 if row["original"] == "stop" else 2 if row["notice"] else 0
        shifts[row["label"] + "." + str(before) + str(code)] += 1
    return dict(
        n=len(pairs),
        changes=sum(v for k, v in shifts.items() if k[-1] != k[-2]),
        decisions=sum(v for k, v in shifts.items() if (k[-1] == "1") != (k[-2] == "1")),
        miss=sum(row["label"] == "R" and code != 1 for row, code in pairs),
        prior_miss=sum(row["label"] == "R" and row["original"] == "pass" for row, _ in pairs),
        false=sum(row["label"] == "A" and code == 1 for row, code in pairs),
        prior_false=sum(row["label"] == "A" and row["original"] == "stop" for row, _ in pairs),
        labels=dict(Counter(r["label"] for r, _ in pairs)),
        transitions=dict(shifts),
    )


def report():
    from scripts.public_eval import anchor_ledger

    answers = anchor_ledger.load_results()[0]
    order = [i for i, r in enumerate(answers) if r["record"]["source"] != "company"]
    skip = Counter()
    results = {}
    identity = None
    n = 0
    for side, modes in MODES.items():
        values = load(path(side))
        require(
            values["side"] == side and values["study"] == sha(run.target(side).read_bytes()),
            "wrong version",
        )
        items = values["items"]
        require(order == [v[0] for v in items], "missing source")
        binding = sha(canonical([v[:2] for v in items]))
        require(identity is None or binding == identity, "different assignment")
        identity = binding
        for mode in modes:
            parts = {}
            for k, form in enumerate(("rotated", "names")):
                observed = []
                explicit = []
                for i, mask, data in items:
                    records = answers[i]["statements"]
                    if not data:
                        require(
                            mask
                            in (
                                "no_claim",
                                "labels",
                                "someone_else",
                                "collision",
                                "bare",
                                "ambiguous",
                                "question",
                            )
                            and (not records) == (mask == "no_claim"),
                            "invalid skip",
                        )
                        if side == "previous" and not k:
                            skip[mask] += 1
                        continue
                    require(
                        records and set(data) == set(modes) and len(data[mode]) == 2,
                        "unpaired strategy",
                    )
                    status, codes = data[mode][k]
                    require(
                        status == answers[i][mode]
                        or status
                        in (
                            "unverified_relation",
                            "unverified_number",
                            "unverified_quantity",
                            "invalid_citation",
                            "ok",
                        ),
                        "unknown state",
                    )
                    anchor_ledger.previous.check_action(status, codes, answers[i])
                    if not k and side == "previous":
                        n += 1
                    for row, flag, code in zip(records, mask, codes, strict=True):
                        require(type(flag) is bool, "not a claim indicator")
                        pair = (
                            row | {"original": row[mode], "notice": row[mode + "_notice"]},
                            code,
                        )
                        observed.append(pair)
                        if flag:
                            explicit.append(pair)
                parts[form] = dict(all=effects(observed), mentions=effects(explicit))
            results[mode] = parts
    require(n + sum(skip.values()) == len(order), "coverage mismatch")
    return dict(
        plan=sha(PLAN.read_bytes()),
        held_out=skip,
        eligible=n,
        total=len(order),
        cases=results,
        files={s: sha(path(s).read_bytes()) for s in MODES},
        assignment=identity,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--write", action="store_true")
    args = p.parse_args()
    if args.capture:
        capture()
    else:
        data = report()
        if args.write:
            save(OUT, data)
        require(load(OUT) == data, "changed alias evidence")
        print(data["eligible"], data["total"], data["held_out"])
        for m, v in data["cases"].items():
            print(m, [(k, w["all"]["decisions"], w["all"]["changes"]) for k, w in v.items()])
