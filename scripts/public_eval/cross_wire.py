"""Hold out two first responses per exchange, then blind every answer separately."""

import argparse
import json
from collections import Counter, defaultdict
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import exchange_wire as wire
from scripts.public_eval.cross_inputs import DATA, HOME, SAMPLE
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

LOCK = PUBLIC / "cross-freeze.json"
GRADE = PUBLIC / "cross-readings.json"
GEN = PUBLIC / "cross-generation.json"


def source(stage):
    require(
        stage == "cross" and sha(DATA.read_bytes()) == load(SAMPLE)["input"], "changed test set"
    )
    return load(DATA)


@contextmanager
def isolated():
    """Reuse exactly the old tokenizer, decoder, batching and inference limits."""
    with patch.multiple(wire, HOME=HOME, source=source, ARMS=("prior",)):
        yield wire


def check():
    data = load(LOCK)
    for rel, stamp in data["files"].items():
        path = (ROOT / rel).resolve()
        require(
            path.is_relative_to(ROOT) and sha(path.read_bytes()) == stamp,
            "frozen dependency " + rel,
        )
    return data


def stats():
    with isolated() as mod:
        sample = mod.source("cross")
        table = {}
        for size in mod.SIZES:
            name = f"cross-{size}-prior"
            replies = load(HOME / (name + ".json"))
            measured = []
            for i in range(0, len(replies), mod.BATCH):
                batch = load(HOME / f"{name}-{i}.json")
                require(batch["rows"] == replies[i : i + mod.BATCH], "changed first batch")
                measured.append(batch["ms"])
            checks = [
                mod.decode(len(r[-1]), v["text"]) for r, v in zip(sample, replies, strict=True)
            ]
            table[size] = {
                "requests": len(replies),
                "state": dict(Counter(k for k, _, _ in checks)),
                "multiple_refs": sum(len(ids) > 1 for _, ids, _ in checks),
                "digest": mod.digest_run(replies),
                "input": sum(v["input"] for v in replies),
                "output": sum(v["output"] for v in replies),
                "saved": sum(v["prefix"] for v in replies) - replies[0]["prefix"],
                "ms": round(sum(measured), 3),
            }
        return table


def packet():
    with isolated() as mod:
        ids, examples = mod.panel("cross")
    items = []
    references = defaultdict(list)
    for row, group in examples:
        for name, raw, status, refs, line in group:
            items.append(
                {
                    "id": row[0] + "-" + name,
                    "payload": wire.payload(row),
                    "raw": raw,
                    "permitted_systems": [sha(wire.instruction("prior").encode())],
                    "status": status,
                }
            )
            if status != "ok":
                continue
            # The primary order is independent of the second reader and of
            # archival order. Exact repeats and permuted references merge.
            target = sha(canonical([row[0], sorted(refs), line]))
            references[target].append(len(items) - 1)
    ordered = sorted(references, key=lambda k: sha(("single-primary/" + k).encode()))
    return {"input": load(SAMPLE)["input"], "generations": ids, "rows": items}, [
        (k, references[k]) for k in ordered
    ]


def display():
    check()
    save(GEN, stats())
    batch, order = packet()
    for i, (_, positions) in enumerate(order, 1):
        item = batch["rows"][positions[0]]
        payload = item["payload"]
        status, refs, line = wire.decode(len(payload["turns"]), item["raw"])
        require(status == "ok", "unscorable candidate on reading slate")
        print(
            json.dumps(
                [
                    i,
                    "角色" if payload["question"] == wire.QUESTIONS[0] else "关系",
                    *[
                        str(j) + " " + s + " " + t
                        for j, (_, s, t) in enumerate(payload["turns"], 1)
                    ],
                    "".join(map(str, sorted(refs))) + " " + line,
                ],
                ensure_ascii=False,
            )
        )


def validate(entry, turns, refs):
    require(isinstance(entry, list) and len(entry) == 4, "missing fields")
    label, basis, where, reason = entry
    require(label in ("A", "P", "T", "S", "C", "O", "U"), "unknown label")
    require(
        isinstance(where, str)
        and 1 <= len(where) <= len(turns)
        and all(i in "12345678" and int(i) <= len(turns) for i in where)
        and sorted(set(where)) == list(where),
        "invalid evidence positions",
    )
    if label in ("A", "P"):
        require(
            basis == "A" and not reason and set(map(int, where)) <= set(refs), "unquoted support"
        )
    else:
        require(
            basis in (("U",) if label == "U" else ("I", "D"))
            and isinstance(reason, str)
            and 4 <= len(reason) <= 120,
            "missing private notes",
        )


def seal():
    check()
    require(stats() == load(GEN), "changed generation")
    batch, order = packet()
    draft = load(HOME / "cross-main.json")
    entries = [["X", "", ""] for _ in batch["rows"]]
    for note, (_, slots) in zip(draft, order, strict=True):
        row = batch["rows"][slots[0]]
        turns = row["payload"]["turns"]
        _, refs, _ = wire.decode(len(turns), row["raw"])
        validate(note, turns, refs)
        for idx in slots:
            entries[idx] = note[:3]
    require(
        all(
            (tag[0] == "X") == (row["status"] != "ok")
            for tag, row in zip(entries, batch["rows"], strict=True)
        ),
        "undeclared result",
    )
    card = {
        "input": batch["input"],
        "generations": batch["generations"],
        "pack": sha(canonical(batch)),
        "order": sha(canonical(order)),
        "unique": len(order),
        "grades": entries,
    }
    save(GRADE, card)
    save(HOME / "cross-pack.json", batch)
    print("locked", len(order), "unique", len(entries), "requested", card["order"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", choices=wire.SIZES)
    g.add_argument("--display", action="store_true")
    g.add_argument("--seal", action="store_true")
    a = p.parse_args()
    if a.generate:
        check()
        with isolated() as mod:
            mod.generate("cross", a.generate)
    elif a.display:
        display()
    else:
        seal()
