"""Record first outputs for frozen public panels. No network calls or repair attempts."""

import argparse
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

from meeting_agent.studio import evidence_generation as gen
from meeting_agent.studio.intelligence import POLICY, QUESTION
from scripts.public_eval import exchange_wire as wire
from scripts.public_eval import operators_inputs as dev
from scripts.public_eval import panelists_inputs as src
from scripts.public_eval import turns_generate
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require

LOCK = PUBLIC / "panelists-freeze.json"
ARMS = {"prior": POLICY + QUESTION, "slots": POLICY + gen.CARDS}


def check():
    spec = load(LOCK)
    for name, expected in spec["files"].items():
        path = (wire.ROOT / name).resolve()
        require(path.is_relative_to(wire.ROOT) and sha(path.read_bytes()) == expected, name)
    require(spec["prompts"] == {a: sha(v.encode()) for a, v in ARMS.items()}, "changed prompt")
    require(spec["batch"] == wire.BATCH and spec["limit"] == turns_generate.MAXIMUM, "budget")
    return spec


def rows(development=False):
    panel = dev if development else src
    sample = load(panel.SAMPLE)
    require(
        sha(panel.DATA.read_bytes()) == sample["material"]
        and sha(panel.LOCAL.read_bytes()) == sample["provenance"],
        "changed input",
    )
    data = load(panel.DATA)
    return data[:8] if development else data


def payload(row):
    return {**wire.payload(row), "question": src.question(row)}


def fixed(row):
    """Two salient sentences, no access to labels, model output or other meetings."""
    data = payload(row)
    options = [
        ({"refs": [ref], "text": line}, gen.grams(line))
        for ref, _, text in data["turns"]
        for line in gen.sentences(text)
        if len(line) >= 8
    ]
    frequency = Counter(word for _, words in options for word in words)
    question = gen.grams(data["question"])

    def score(option):
        _, words = option
        return (
            sum(frequency[w] - 1 + 3 * (w in question) for w in words) / max(1, len(words)) ** 0.65
        )

    items = [item for item, _ in sorted(options, key=score, reverse=True)]
    return gen.choose(items, {ref: speaker for ref, speaker, _ in data["turns"]})


def record(size, arm, development=False):
    if not development:
        check()
    data = rows(development)
    home = (dev.HOME if development else src.HOME) / "generation"
    home.mkdir(exist_ok=True)
    setup = SimpleNamespace(
        BATCH=wire.BATCH,
        SIZES=wire.SIZES,
        ARMS=("prior",),
        HOME=home,
        source=lambda _: data,
        encode=wire.encode,
        question=src.question,
        applies=gen.applies,
        payload=payload,
        dest_name=lambda *_: arm,
    )
    with patch.object(wire, "instruction", lambda _: ARMS[arm]):
        turns_generate.capture(setup, size)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("size", choices=wire.SIZES)
    cli.add_argument("arm", choices=ARMS)
    cli.add_argument("--dev", action="store_true")
    args = cli.parse_args()
    record(args.size, args.arm, args.dev)
