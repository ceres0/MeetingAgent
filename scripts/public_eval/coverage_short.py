"""Post-hoc reading-budget stress test. This does not choose a release."""

import argparse
from functools import partial
from unittest.mock import patch

from scripts.public_eval import coverage_ballots as b
from scripts.public_eval import coverage_report as report
from scripts.public_eval import coverage_service as service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

EXTRA = PUBLIC / "coverage-short.json"
ARMS = ("same_length", "without_context")


def cap_for(votes, run, i):
    return sum(
        votes["items"][n][2]
        for n, d in zip(votes["ids"]["legacy"][i], run["actions"]["legacy"][i][1], strict=True)
        if d != 1
    )


def setting(arm, cap):
    if arm == "same_length":
        return patch.object(
            service.window,
            "select",
            partial(service.window.select, limit=min(service.window.BUDGET, cap)),
        )
    return patch.object(service.window, "expand", lambda _index, picked, *_: picked)


def samples():
    old, _, _, _ = b.pack()
    prior = load(b.VOTES)
    execution = load(report.RUN)
    require(sha(canonical(old)) == prior["content"], "primary")
    entries = list(old)
    known = {(i, ref, t): n for n, (i, ref, t, _) in enumerate(old)}
    fixed = service.trials()[0]["fixed"]
    refs = {arm: [] for arm in ARMS}
    for i, job in enumerate(fixed):
        for arm in ARMS:
            cap = cap_for(prior, execution, i)
            with setting(arm, cap):
                _, result, plan = job.projected("fixed")
            plan.masker.restore(result, "ask", {t["id"]: t for t in plan.turns})
            ids = []
            for item in result["items"]:
                key = (i % 32, item["refs"][0], item["text"])
                if key not in known:
                    known[key] = len(entries)
                    entries.append((*key, 2))
                ids.append(known[key])
            if arm == "same_length":
                require(sum(len(entries[k][2]) for k in ids) <= cap, "extra text")
            refs[arm].append(ids)
    return old, entries, refs, fixed


def collect(stage):
    old, entries, refs, jobs = samples()
    votes = load(b.VOTES)
    pairs = votes["pairs"] + [[] for _ in entries[len(old) :]]
    checks = {}
    for section in ("20", "21"):
        for reader in b.READERS:
            if stage == "read":
                print(section + reader, len(b.form(entries, section, reader)[0]))
                continue
            data, audit = b.read(entries, section, reader)
            for k, t in data.items():
                pairs[k].append(t)
            checks[section + reader] = audit
        if stage == "read":
            continue
        diff = {k for k in data if pairs[k][0] != pairs[k][1]}
        if stage == "tie":
            print(section + "z", len(b.form(entries, section, "z", diff)[0]))
        else:
            for k, t in b.read(entries, section, "z", diff)[0].items():
                pairs[k].append(t)
    if stage != "score":
        return
    keys = b.reviewed()
    extra = [
        [
            i,
            int(ref[1:]),
            len(text),
            "".join(
                str(j)
                for j, k in enumerate(keys[i], 1)
                if b.anchored(k, dict(refs=[ref], text=text))
            ),
        ]
        for i, ref, text, _ in entries[len(old) :]
    ]
    info = dict(
        primary=sha(report.OUT.read_bytes()),
        extra=extra,
        pairs=pairs[len(old) :],
        ids=refs,
        checks=checks,
    )
    save(b.PACKETS / "extra-locked.json", info)
    results = {k: [] for k in ARMS}
    run = load(report.RUN)
    for i, job in enumerate(jobs):
        for arm in ARMS:
            with setting(arm, cap_for(votes, run, i)):
                code, actions = job.play("fixed")
            results[arm].append([code, actions])
    info["actions"] = results
    info["scores"] = score(info)
    save(EXTRA, info)
    print(info["scores"])


def score(info):
    votes = load(b.VOTES)
    run = load(report.RUN)
    require(
        info["primary"] == sha(report.OUT.read_bytes())
        and len(info["extra"]) == len(info["pairs"]),
        "supplement",
    )
    require(
        all(
            len(pair) == (2 if pair[0] == pair[1] else 3) and all(b.valid(k) for k in pair)
            for pair in info["pairs"]
        ),
        "ungraded",
    )
    pairs = votes["pairs"] + info["pairs"]
    ledger = votes["items"] + info["extra"]
    tags = [b.resolve(p) for p in pairs]
    facts = load(b.FACTS)["anchors"]
    out = {}
    for arm in ARMS:
        rows = []
        require(len(info["ids"][arm]) == 64, "incomplete")
        for i, (ids, receipt) in enumerate(
            zip(info["ids"][arm], info["actions"][arm], strict=True)
        ):
            require(
                all(0 <= n < len(ledger) and ledger[n][0] == i % 32 for n in ids), "ID mismatch"
            )
            metrics = report.measure(ids, receipt, tags, ledger, facts[i % 32])
            if arm == "same_length":
                require(metrics["chars"] <= cap_for(votes, run, i), "over budget")
            rows.append(metrics)
        out[arm] = report.prior.totals(rows)
    for name, audit in info["checks"].items():
        out[name] = [
            sum(b.band(a) == b.band(c) for a, c in zip(audit["controls"], b.TRUTH, strict=True)),
            sum(b.band(pairs[k][int(name[-1] == "y")]) == b.band(t) for k, t in audit["repeats"]),
        ]
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("read", "tie", "score", "check"), default="check", nargs="?")
    stage = cli.parse_args().stage
    if stage == "check":
        info = load(EXTRA)
        require(score(info) == info["scores"], "post-hoc results")
        print(len(info["extra"]), "additional unique excerpts")
    else:
        collect(stage)
