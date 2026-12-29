"""Use the same frozen first-response engine and shuffled one-answer reader for this panel.

The context manager is scoped to the offline CLI. It does not modify the app,
the generation budget, other studies on disk, or the selected question mid-run.
"""

import argparse
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import cross_subtypes as sub
from scripts.public_eval import cross_wire as batch
from scripts.public_eval import exchange_wire as engine
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_inputs import DATA, HOME, SAMPLE
from scripts.public_eval.semantic_runner import save

LOCK = PUBLIC / "owner-freeze.json"
GRADE = PUBLIC / "owner-readings.json"
GEN = PUBLIC / "owner-generation.json"
TYPES = PUBLIC / "owner-subtypes.json"
SECOND = PUBLIC / "owner-secondary.json"
QUESTION = "请结合这几轮发言，分清各方提到的人或机构，各自承担什么工作、提出什么意见，哪些事项尚未确定？只写一条简短纪要。"


@contextmanager
def study():
    with ExitStack() as stack:
        stack.enter_context(
            patch.multiple(
                batch, HOME=HOME, SAMPLE=SAMPLE, DATA=DATA, LOCK=LOCK, GRADE=GRADE, GEN=GEN
            )
        )
        stack.enter_context(
            patch.multiple(engine, QUESTIONS=(QUESTION,), question=lambda _: QUESTION)
        )
        stack.enter_context(patch.multiple(sub, HOME=HOME, GRADE=GRADE, PATH=TYPES))
        yield batch


def read_second(folder):
    from scripts.public_eval import exchange_second as reader
    from scripts.public_eval.cross_reader import prompt

    with study() as run, run.isolated() as mod, patch.multiple(reader, HOME=HOME, prompt=prompt):
        run.check()
        reader.solve(folder, "owner", mod.masked("cross"))


def secondary():
    from scripts.public_eval import cross_assessment as review

    require(GRADE.exists(), "read the primary answers first")
    # The reader cache uses owner-review, distinct from the two
    # generation engines. No extra forward passes are needed.
    with study() as run, run.isolated() as mod:
        rows = mod.masked("cross")
        hashes, candidates = mod.panel("cross")
    data = load(HOME / "owner-review/result.json")
    require(
        hashes == load(GRADE)["generations"]
        and [x[0] for x in data["rows"]] == [x["key"] for x in rows],
        "wrong secondary votes",
    )
    scores = {key: (a, b) for key, a, b in data["rows"]}
    pairs = []
    for block, items in candidates:
        for _, _, status, refs, text in items:
            k = sha(engine.canonical([block[0], sorted(refs), text]))
            pairs.append(scores[k] if status == "ok" else None)
    require(len(scores) * 2 == data["calls"], "duplicate votes")
    save(
        SECOND,
        {
            "generations": hashes,
            "codes": review.codes(pairs, review.THRESHOLD),
            "threshold": review.THRESHOLD,
            "cost": {k: v for k, v in data.items() if k != "rows"},
        },
    )


def restore():
    from scripts.public_eval.restore_exchanges import second

    with study():
        second()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--generate", choices=engine.SIZES)
    action.add_argument("--reader", type=Path)
    for name in ("display", "seal", "secondary", "restore"):
        action.add_argument("--" + name, action="store_true")
    a = p.parse_args()
    if a.reader:
        read_second(a.reader)
    elif a.secondary:
        secondary()
    elif a.restore:
        restore()
    else:
        with study() as run:
            if a.generate:
                run.check()
                with run.isolated() as mod:
                    mod.generate("cross", a.generate)
            elif a.display:
                run.display()
            else:
                run.seal()
                sub.lock()


if __name__ == "__main__":
    main()
