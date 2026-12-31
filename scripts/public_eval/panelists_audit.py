"""Post-registration sensitivity read. Do not give this reader the reference points."""

import argparse
import random
from pathlib import Path

from scripts.public_eval.panelists_cards import bundle, trial
from scripts.public_eval.panelists_votes import ballots
from scripts.public_eval.semantic_runner import save


def make():
    rng = random.Random(4481)
    unique, _, _ = bundle()
    pages = []
    for i, row in enumerate(trial.rows()):
        cards = [k for k, (index, _) in enumerate(unique) if i == index]
        rng.shuffle(cards)
        first, second = cards[::2], cards[1::2]
        second.append(rng.choice(first))
        rng.shuffle(second)
        for sheet in (first, second):
            pages.append((row, sheet))
    rng.shuffle(pages)
    order = []
    lines = []
    for row, sheet in pages:
        lines.extend(
            [
                "",
                "题 " + trial.src.question(row),
                *[f"t{i} {s} {t}" for i, (s, t) in enumerate(row[-1], 1)],
            ]
        )
        for k in sheet:
            order.append(k)
            item = unique[k][1]
            lines.append(f"{len(order)} [{','.join(item['refs'])}] {item['text']}")
    return "\n".join(lines), order


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--lock", action="store_true")
    args = cli.parse_args()
    text, sequence = make()
    packet = args.folder / "extra.txt"
    if not args.lock:
        packet.write_text(text)
        print(len(sequence), "entries")
    else:
        from scripts.public_eval.enterprise_archive import PUBLIC, sha
        from scripts.public_eval.enterprise_verify import require
        from scripts.public_eval.panelists_replay import VOTES

        require(packet.read_text() == text, "packet")
        votes, repeat = ballots(args.folder, "extra", sequence)
        save(
            PUBLIC / "panelists-audit.json",
            dict(
                votes=sha(VOTES.read_bytes()),
                packet=sha(text.encode()),
                readings=[votes[i] for i in range(len(votes))],
                repeat=repeat,
            ),
        )
