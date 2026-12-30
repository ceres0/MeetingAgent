"""Find sufficient source turns before seeing the model's proposed citations.

Single developer reader. A second task can find disagreements; it cannot
replace a decision, confirm an earlier label, or create a new human voter.
"""

import argparse
import json
import re
from collections import Counter

from scripts.public_eval import operators_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

ANSWERS = wire.HOME / "source-selection.json"
FORM = PUBLIC / "operators-hidden-citations.json"
REPORT = PUBLIC / "operators-source-reading.json"


REASONS = {
    "A": "主体",
    "V": "发言",
    "M": "共识",
    "I": "暗因",
    "D": "显因",
    "H": "条件",
    "B": "反向",
    "S": "S",
    "O": "O",
}
NOTES = wire.HOME / "source-families.json"


def validate_reason(size, choice, pair):
    if choice != "N":
        require(pair is None, "speculative error code")
        return
    require(isinstance(pair, list) and len(pair) == 2, "incomplete source check")
    key, positions = pair
    require(
        key in REASONS
        and isinstance(positions, str)
        and re.fullmatch("[1-8]+", positions)
        and positions == "".join(sorted(set(positions)))
        and int(positions[-1]) <= size,
        "bad comparison anchor",
    )


def families(keys, ballot, entries, width):
    grid = Counter()
    tally = {}
    for (doc, slot), vote, note in zip(keys, ballot["readings"], ballot["details"], strict=True):
        validate_reason(width[doc][1], vote, note)
        if not note:
            continue
        kind, _, refs, detail = entries[slot - 1]
        expected = REASONS[note[0]]
        actual = detail or kind
        grid[expected + "_" + actual] += 1
        tally[str(slot)] = [expected, actual, bool(set(note[1]) & set(refs))]
    return dict(
        matrix=grid,
        by_slot=tally,
        same=sum(a == b for a, b, _ in tally.values()),
        reference_overlap=sum(t for _, _, t in tally.values()),
        n=len(tally),
    )


def order(k, position):
    return sha(("operators-sources/19/" + str(k) + "/" + str(position)).encode())


def selected(requests):
    require(len(requests) > 0 and len(requests) % 2 == 0, "unpaired requests")
    positions = []
    for i in range(len(requests) // 2):
        values = {tag for _, rows in requests[2 * i : 2 * i + 2] for tag, _ in rows}
        if values:
            positions.extend((i, v) for v in sorted(values))
    return sorted(positions, key=lambda p: order("order-" + str(p[0]), p[1]))


MARKER = re.compile(r"(?i)(?<![a-z0-9])t[1-8](?![a-z0-9])")


def hide_indices(claim, turns):
    """Preserve product IDs such as T1 already present in the transcript."""
    tokens = {k.group(0).casefold() for _, s in turns for k in MARKER.finditer(s)}

    def replace(m):
        left = claim[max(0, m.start() - 16) : m.start()]
        tagged = re.search(
            r"(?:引用|证据|见|出处|原文|来源|ref|[\[【])[\s:#：、,t1-8]*$", left, re.I
        )
        if not tagged and m[0].casefold() in tokens:
            return m[0]
        return "〔序号隐去〕"

    return MARKER.sub(replace, claim)


def screen(cards, requests, samples):
    batch = []
    for number, (doc, slot) in enumerate(selected(requests), 1):
        item = cards[slot - 1]
        seq = samples["checks"][doc][0]
        turns = item["turns"]
        require(len(turns) == len(seq), "missing roles")
        # A generated inline reference is a potential answer to the
        # reconstruction task. Hide only that index on this form.
        text = hide_indices(item["claim"], turns)
        batch.append([number, seq, turns, text])
    return batch


def validate(numbers, choices):
    if choices in ("N", "U"):
        return
    require(isinstance(choices, list) and 1 <= len(choices) <= 3, "unexpected form")
    for k, a in enumerate(choices):
        require(
            isinstance(a, str)
            and re.fullmatch("[1-8]+", a)
            and max(map(int, a)) <= numbers
            and a == "".join(sorted(set(a))),
            "invalid turn",
        )
        require(
            not any(set(a) <= set(b) or set(b) <= set(a) for b in choices[:k]),
            "redundant alternative",
        )


def assemble(display):
    sample = load(wire.inputs.SAMPLE)
    with wire.study() as engine:
        pack, rows, requests, _, _ = engine.slate()
    require(pack == load(wire.PACK), "wrong generation")
    deck = screen(rows, requests, sample)
    if display:
        for line in deck:
            print(json.dumps(line, ensure_ascii=False))
        return
    require(not wire.GRADE.exists(), "must precede primary labels")
    ballot = load(ANSWERS)
    reasons = load(NOTES)
    require(len(ballot) == len(deck) == len(reasons), "missing turn selections")
    for row, v, code in zip(deck, ballot, reasons, strict=True):
        validate(len(row[2]), v)
        validate_reason(len(row[2]), v, code)
    save(
        FORM,
        dict(
            freeze=sha(wire.LOCK.read_bytes()),
            pack=sha(canonical(pack)),
            input=sha(canonical(requests)),
            deck=sha(canonical(deck)),
            positions=[list(v) for v in selected(requests)],
            readings=ballot,
            details=reasons,
        ),
    )
    print(len(deck), "blind source reconstructions")


def classify(choice, refs):
    if choice == "N":
        return "unsupported"
    if choice == "U":
        return "unclear"
    return "covered" if any(set(map(int, c)) <= set(refs) for c in choice) else "missing"


def calculate():
    from scripts.public_eval import operators_gate as gate
    from scripts.public_eval import operators_ledger as ledger

    replies, slots, _, _ = ledger.load_results()
    ballot = load(FORM)
    sample = load(wire.inputs.SAMPLE)
    primary = load(wire.GRADE)
    keys = selected(primary["requests"])
    require(
        ballot["freeze"] == sha(wire.LOCK.read_bytes())
        and ballot["pack"] == primary["pack"]
        and ballot["input"] == sha(canonical(primary["requests"]))
        and ballot["positions"] == [list(v) for v in keys]
        and len(ballot["readings"]) == len(keys)
        and len(ballot["deck"]) == 64,
        "bad source-first record",
    )
    status = Counter()
    grid = Counter()
    active = {k: Counter() for k in gate.METHODS}
    for (doc, slot), tag in zip(keys, ballot["readings"], strict=True):
        item = slots[slot]
        require(doc == item["key"], "role mismatch")
        validate(sample["schedule"][doc][1], tag)
        mark = classify(tag, item["refs"])
        status[mark] += 1
        grid[mark + "." + item["label"] + item["other"]] += 1
        for arm in active:
            active[arm][mark + "." + item[arm]] += 1
    return dict(
        ballot=sha(FORM.read_bytes()),
        labels=sha(wire.GRADE.read_bytes()),
        n=len(keys),
        windows=len(replies) // 2,
        source=status,
        diagnoses=families(keys, ballot, primary["entries"], sample["schedule"]),
        readers=grid,
        actions=active,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    for option in ("display", "seal", "write"):
        g.add_argument("--" + option, action="store_true")
    a = p.parse_args()
    if a.display or a.seal:
        assemble(a.display)
    else:
        data = calculate()
        if a.write:
            save(REPORT, data)
        require(load(REPORT) == data, "changed source-first comparison")
        print(data["source"], data["readers"])
