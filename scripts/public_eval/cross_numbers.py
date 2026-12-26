"""Pair clauses from distinct turns to challenge number-to-label binding.

A crafted swap is not a natural error. A reverse-ordered concatenation is an
unchanged-value control, not proof that joining clauses is good summarization.
"""

import argparse
import re
from collections import Counter, defaultdict

from scripts.public_eval.field_archive import OUT
from scripts.public_eval.field_numbers import GROUPS, MOTION, VALUE, measure
from scripts.public_eval.field_qa import corpus
from scripts.public_eval.natural_numbers import verdict
from scripts.public_eval.score import build, fingerprint
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import write


def pieces(doc, whole=False):
    separator = r"[。！？!?]" if whole else r"[，。；、！？?;!]|,(?!\d)"
    for turn in doc["turns"]:
        for statement in re.split(separator, turn["text"]):
            text = statement.strip()
            found = list(VALUE.finditer(text))
            if whole and (
                not 18 <= len(text) <= 180
                or text + "。" not in turn["text"]
                or re.match(r"\d+[.、]", text)
            ):
                continue
            if not whole and not 9 <= len(text) <= 58:
                continue
            if len(found) != 1:
                continue
            number = found[0]
            prefix = MOTION.sub("", text[: number.start()]).strip()
            if len(re.findall(r"[一-鿿]", prefix)) < 4:
                continue
            yield turn, text, number, prefix


def exchange(first, second, delimiter="，"):
    _, left, f, _ = first
    _, right, g, _ = second
    return (
        right[: g.start(1)]
        + f[1]
        + right[g.end(1) :]
        + delimiter
        + left[: f.start(1)]
        + g[1]
        + left[f.end(1) :]
        + "。"
    )


def examples(doc, whole=False):
    delimiter = "。" if whole else "，"
    rows = defaultdict(list)
    for block in pieces(doc, whole):
        rows[block[2][2]].append(block)
    proposals = []
    for blocks in rows.values():
        # Bound pairing even in very long documents. Do not pick by predictions.
        for i, a in enumerate(blocks):
            for b in blocks[i + 1 : i + 13]:
                if a[0] == b[0] or a[2][1] == b[2][1] or a[3][-4:] == b[3][-4:]:
                    continue
                clean = b[1] + delimiter + a[1] + "。"
                bad = exchange(a, b, delimiter)
                if any(bad in t["text"] for t in doc["turns"]):
                    continue
                proposals.append((digest(clean), [a[0], b[0]], clean, bad))
                break
    used = set()
    for _, pair, original, edit in sorted(proposals, key=lambda x: x[0]):
        if any(t["id"] in used for t in pair):
            continue
        used.update(t["id"] for t in pair)
        yield pair, original, edit
        if len(used) >= 12:
            break


def assess(source, whole=False):
    ds, _ = corpus(source)
    totals = Counter()
    check = []
    for r in ds:
        doc, _ = build(r)
        for pair, clean, bad in examples(doc, whole):
            pool = {t["id"]: t for t in pair}
            check.append([r.uid, list(pool), digest(clean), digest(bad)])
            totals.update(
                pairs=1,
                blocked=int(verdict(bad, pool) != "pass"),
                false_alarm=int(verdict(clean, pool) != "pass"),
            )
            for key, claim in [("clean", clean), ("swap", bad)]:
                fields = measure(doc, pair[0], claim)
                totals.update(
                    {key + "_draft_alert": fields["numeric"], key + "_suggestion": fields["repair"]}
                )
    return {
        "counts": dict(totals),
        "signature": digest(str(check)),
        "groups": len({x[0] for x in check}),
        "code": fingerprint(),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--sets", nargs="+", choices=GROUPS, required=True)
    p.add_argument("--frozen", required=True)
    p.add_argument(
        "--whole", action="store_true", help="Join complete sentences, keeping full stops"
    )
    args = p.parse_args()
    label = "whole" if args.whole else "cross"
    if not re.fullmatch(r"[\w-]{1,50}", args.run) or args.frozen != fingerprint():
        p.error("pin implementation")
    out = OUT / args.run
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for source in args.sets:
        result = assess(source, args.whole)
        if result["code"] != args.frozen:
            raise ValueError("changed during run")
        write(out / f"{label}-numbers-{source}.json", result)
        print(source, result["counts"], flush=True)
