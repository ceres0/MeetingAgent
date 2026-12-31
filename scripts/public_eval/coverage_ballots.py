"""Prepare mixed, anonymized claim packets before disclosing any service decisions."""

import argparse
import random
import re
from collections import Counter
from unittest.mock import patch

from meeting_agent.studio import evidence_routing as routing
from scripts.public_eval import coverage_service as service
from scripts.public_eval import coverage_wire as wire
from scripts.public_eval.coverage_facts import FACTS, anchored, reviewed
from scripts.public_eval.coverage_sources import HOME
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.panelists_cards import CONTROLS
from scripts.public_eval.panelists_votes import agreement, band
from scripts.public_eval.semantic_runner import save

PACKETS = HOME / "ballots"
VOTES = PUBLIC / "coverage-votes.json"
TRUTH = [v for _, _, examples in CONTROLS for _, _, v in examples]
VALID = re.compile(r"(?:[SCBOPU]0|A(?:0|1?2?3?4?))")
READERS = ("x", "y")


def pack(small=False):
    keys = reviewed()
    require(sha(canonical(keys)) == load(FACTS)["digest"], "different references")
    with patch.object(wire, "SIZES", wire.SIZES[:1] if small else wire.SIZES):
        runs, costs = service.trials()
    ids = {m: [] for m in runs}
    local = []
    lookup = {}
    items = []
    for j in range(len(runs["legacy"])):
        meeting = j % len(keys)
        for mode, records in runs.items():
            _, result, plan = records[j].projected(mode)
            if mode == "legacy":
                local.append(routing.use_local(plan.windows[0], plan.wire_question))
            codes = []
            if result:
                plan.masker.restore(result, "ask", {v["id"]: v for v in plan.turns})
                for item in result["items"]:
                    (ref,) = item["refs"]
                    text = item["text"]
                    key = sha(canonical([meeting, ref, text]))
                    if key not in lookup:
                        lookup[key] = len(items)
                        items.append((meeting, ref, text, j // len(keys)))
                    codes.append(lookup[key])
            ids[mode].append(codes)
    return items, ids, local, costs


def form(items, section, reader, selected=None):
    rows = wire.rows()
    facts = reviewed()
    rng = random.Random("coverage/" + section + reader)
    model, part = map(int, section)
    chosen = [i for i in range(len(rows)) if i % 2 == part]
    pool = {
        n
        for n, (i, _, _, j) in enumerate(items)
        if i in chosen and j == model and (selected is None or n in selected)
    }
    repeats = set(rng.sample(sorted(pool), min(10, len(pool)))) if selected is None else set()
    pages = []
    for i in chosen:
        cards = [(n, items[n][1], items[n][2]) for n in sorted(pool) if items[n][0] == i]
        rng.shuffle(cards)
        if not cards:
            continue
        first = cards[::2]
        second = cards[1::2]
        for c in cards:
            if c[0] in repeats:
                (second if c in first else first).append(c)
        for subset in (first, second):
            if subset:
                rng.shuffle(subset)
                pages.append(
                    (
                        wire.prior.src.question(rows[i]),
                        rows[i][-1],
                        [k[1] for k in facts[i]],
                        subset,
                    )
                )
    if selected is None:
        for j, (question, turns, examples) in enumerate(CONTROLS):
            probes = [(-1 - 3 * j - i, "t" + str(t), s) for i, (t, s, _) in enumerate(examples)]
            rng.shuffle(probes)
            pages.append((question, turns, [], probes))
    rng.shuffle(pages)
    lines = []
    sequence = []
    for question, turns, refs, examples in pages:
        lines += ["", "题 " + question]
        lines.extend("t" + str(i) + " " + name + " " + s for i, (name, s) in enumerate(turns, 1))
        lines += ["参考 " + " | ".join(str(j) + " " + s for j, s in enumerate(refs, 1))]
        for n, ref, s in examples:
            sequence.append(n)
            lines.append(f"{len(sequence)} [{ref}] {s}")
    text = "\n".join(lines)
    path = PACKETS / (section + reader + ".txt")
    if path.exists():
        require(path.read_text() == text, "packet changed")
    else:
        path.write_text(text)
    return sequence, sha(text.encode())


def valid(code):
    return len(code) >= 2 and bool(VALID.fullmatch(code))


def read(items, section, reader, selected=None):
    order, digest = form(items, section, reader, selected)
    lines = (PACKETS / (section + reader + ".votes")).read_text().split()
    by_id = {}
    for line in lines:
        i, tag = line.split("=")
        require(i.isdigit() and int(i) not in by_id and valid(tag), "invalid vote " + i)
        by_id[int(i)] = tag
    require(sorted(by_id) == list(range(1, len(order) + 1)), "missing or extra entry")
    responses = {}
    repeats = []
    for i, k in enumerate(order, 1):
        if k in responses:
            repeats.append([k, by_id[i]])
        else:
            responses[k] = by_id[i]
    controls = [responses.pop(-i - 1) for i in range(6)] if selected is None else []
    return responses, dict(packet=digest, controls=controls, repeats=repeats)


def resolve(pairs, confirmed=False):
    if confirmed and band(pairs[0]) != band(pairs[1]):
        return "U0"
    c = Counter(band(p) for p in pairs)
    if c["R"] >= 2:
        s, b = [sum(p[0] in codes for p in pairs) >= 2 for codes in ("SB", "CB")]
        return ("B" if s and b else "S" if s else "C" if b else "O") + "0"
    if c["A"] < 2:
        return "U0"
    if sum(p.startswith("A") for p in pairs) < 2:
        return "P0"
    code = "".join(d for d in "1234" if sum(d in p[1:] for p in pairs) >= 2)
    return "A" + (code or "0")


def quality(votes):
    pairs = votes["pairs"]
    require(
        all(len(p) == (2 if p[0] == p[1] else 3) and all(valid(v) for v in p) for p in pairs),
        "unresolved",
    )
    checks = {}
    passed = True
    for name, data in votes["audit"].items():
        control = data["controls"]
        repeats = data["repeats"]
        require(
            len(control) == 6
            and all(valid(t) for t in control)
            and len(repeats) == 10
            and len({k for k, v in repeats}) == 10
            and all(0 <= k < len(pairs) and valid(v) for k, v in repeats),
            "quality drift",
        )
        known = sum(band(a) == band(b) for a, b in zip(control, TRUTH, strict=True))
        match = sum(band(pairs[k][int(name[-1] == "y")]) == band(v) for k, v in repeats)
        checks[name] = [known, match]
        passed &= known >= 5 and match >= 8
    require(
        set(checks) == {str(i) + str(j) + r for i in (0, 1) for j in (0, 1) for r in READERS},
        "missing reader",
    )
    return dict(
        checks=checks,
        passed=passed,
        third=sum(len(p) == 3 for p in pairs),
        band=agreement([(band(a), band(b)) for a, b, *_ in pairs]),
        label=agreement([(a[0], b[0]) for a, b, *_ in pairs]),
        facts=agreement([(a[1:], b[1:]) for a, b, *_ in pairs]),
    )


def run(stage, model):
    PACKETS.mkdir(exist_ok=True, mode=0o700)
    items, ids, local, costs = pack(model == 0)
    pairs = [[] for _ in items]
    checks = {}
    tiebreak = {}
    sections = [str(i) + str(j) for i in (0, 1) for j in (0, 1) if stage == "lock" or model == i]
    for section in sections:
        for reader in READERS:
            if stage == "read":
                print(section + reader, len(form(items, section, reader)[0]))
                continue
            responses, checks[section + reader] = read(items, section, reader)
            for k, tag in responses.items():
                pairs[k].append(tag)
        if stage == "read":
            continue
        selected = {k for k in responses if pairs[k][0] != pairs[k][1]}
        if stage == "tie":
            print(section + "z", len(form(items, section, "z", selected)[0]))
        else:
            extra, receipt = read(items, section, "z", selected)
            tiebreak[section] = receipt["packet"]
            for k, tag in extra.items():
                pairs[k].append(tag)
    if stage != "lock":
        return
    keys = reviewed()
    public = []
    for i, ref, text, _ in items:
        mask = "".join(
            str(j) for j, k in enumerate(keys[i], 1) if anchored(k, dict(refs=[ref], text=text))
        )
        public.append([i, int(ref[1:]), len(text), mask])
    votes = dict(
        freeze=sha(wire.LOCK.read_bytes()),
        items=public,
        ids=ids,
        pairs=pairs,
        audit=checks,
        third=tiebreak,
        costs=costs,
        local=local,
        content=sha(canonical(items)),
    )
    print(quality(votes))
    save(VOTES, votes)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("read", "tie", "lock"))
    cli.add_argument("--model", type=int, choices=(0, 1), default=1)
    args = cli.parse_args()
    if args.stage == "lock":
        require(args.model == 1, "incomplete")
    run(args.stage, args.model)
