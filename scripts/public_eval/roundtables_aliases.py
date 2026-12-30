"""Present the primary ballot with independent, reversible speaker labels per card.

This transformation is presentation-only. Nothing in the original response,
model votes, reference numbers, ordering or decision input can be changed.
"""

import argparse
import io
import json
import re
from contextlib import redirect_stdout

from scripts.public_eval import roundtables_checks as checks
from scripts.public_eval import roundtables_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "roundtables-aliases.json"


def amount(i):
    return 1 + int(sha(("speaker-order/17/" + str(i)).encode())[:12], 16) % 25


def replace(line, step):
    return checks.TOKEN.sub(lambda m: m[1] + chr(65 + (ord(m[2]) - 65 + step) % 26), line)


def display(card):
    i, question, *texts, response = card
    turns = [v.split(" ", 2) for v in texts]
    require(all(t[0] == str(j) and len(t) == 3 for j, t in enumerate(turns, 1)), "missing turn")
    refs, claim = response.split(" ", 1)
    unbound = re.search(r"(?:发言方|嘉宾|参会者|主持人|发言人|提问者|答复方)\s*[A-Za-z]", claim)
    if unbound and not checks.TOKEN.fullmatch(unbound[0]):
        return card, 0
    candidate = dict(turns=[t[1:] for t in turns], refs=list(map(int, refs)), claim=claim)
    if checks.rotate(candidate) is None:
        return card, 0
    step = amount(i)
    rest = [replace(t, step) for t in card[2:]]
    shifted = {token[-1] for token in checks.TOKEN.findall("\n".join(rest))}
    free = set(checks.rotation.BARE.findall(checks.TOKEN.sub(" ", "\n".join(rest))))
    if free & shifted:
        return card, 0
    require(
        [replace(t, -step) for t in rest] == card[2:] and rest[-1].split(" ", 1)[0] == refs,
        "roles or evidence numbers changed",
    )
    return [i, question, *rest], step


def main():
    with wire.study() as runner:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            runner.display()
    deck = [json.loads(v) for v in buffer.getvalue().splitlines()]
    output = []
    steps = []
    for row in deck:
        item, code = display(row)
        steps.append(code)
        output.append(item)
    save(
        OUT,
        dict(
            freeze=sha(wire.LOCK.read_bytes()),
            generation=sha(wire.GEN.read_bytes()),
            original=sha(canonical(deck)),
            presented=sha(canonical(output)),
            shifts=steps,
        ),
    )
    for item in output:
        print(json.dumps(item, ensure_ascii=False))


def verify():
    x = load(OUT)
    labels = load(wire.GRADE)
    keys = x["shifts"]
    require(
        x["freeze"] == sha(wire.LOCK.read_bytes())
        and x["generation"] == sha(wire.GEN.read_bytes())
        and len(keys) == len(labels["entries"]) + len(labels["controls"]) + wire.REPEATS
        and all(type(z) is int and z in (0, amount(i)) for i, z in enumerate(keys, 1))
        and all(re.fullmatch("[a-f0-9]{64}", x[k]) for k in ("original", "presented")),
        "incomplete reading receipt",
    )
    return [len(keys), sum(bool(k) for k in keys)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--display", action="store_true")
    if parser.parse_args().display:
        main()
    else:
        print(*verify(), "ballot positions and changed speaker alphabets")
