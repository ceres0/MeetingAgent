"""Estimate the cost of acting on one confirmed spelling without keeping any raw words."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from meeting_agent.studio.speech_packet import Transcript
from scripts.public_eval.speech_data import RATE, ROOT, sha
from scripts.public_eval.speech_drafts import DRAFTS, question_files
from scripts.public_eval.speech_long import recordings, reference

TRIALS = ROOT / "scores/spelling"
MODES = {"zh": "auto", "en": "auto", "en_plus": "en_plus"}
Z = re.compile(r"[\u3400-\u9fff]")
E = re.compile(r"[a-zA-Z]+(?:['’][a-zA-Z]+)*|[0-9]+")
RADIUS = 3
TOLERANCE = 3.0


@dataclass(frozen=True)
class Piece:
    word: str
    pos: int
    start: int
    end: int


@dataclass(frozen=True)
class Seed:
    lo: int
    hi: int
    source: str
    expected: tuple[str, ...]


def split_words(rows, zh):
    expr = Z if zh else E
    return [
        Piece(m[0].casefold().replace("’", "'"), j, m.start(), m.end())
        for j, r in enumerate(rows)
        for m in expr.finditer(r.text)
    ]


def align(a, b, ref, output):
    """Assign a substitute only for contiguous matched or substituted units close in time."""
    from rapidfuzz.distance import Levenshtein

    reverse = {}
    for op in Levenshtein.opcodes([t.word for t in a], [t.word for t in b]):
        if op.tag not in {"equal", "replace"}:
            continue
        for x, y in zip(
            range(op.src_start, op.src_end), range(op.dest_start, op.dest_end), strict=True
        ):
            known, result = ref[a[x].pos], output[b[y].pos]
            if result.start - known.end <= TOLERANCE and known.start - result.end <= TOLERANCE:
                reverse[y] = x
    return reverse


def mapped(start, end, a, reverse):
    x = reverse.get(start)
    if x is None or any(reverse.get(start + i) != x + i for i in range(1, end - start)):
        return ()
    return tuple(a[x + i].word for i in range(end - start))


def seeds(a, b, reverse, rows, zh):
    seen = set()
    for i in range(1, len(b) - 1):
        prev, t, nxt = b[i - 1 : i + 2]
        left = mapped(i - 1, i + 2, a, reverse)
        if not left or left[0] != prev.word or left[2] != nxt.word or t.word == left[1]:
            continue
        if zh:
            if not (prev.pos == t.pos == nxt.pos and prev.end == t.start and t.end == nxt.start):
                continue
            lo, hi = i - 1, i + 2
            expected = left
        else:
            if not (re.fullmatch("[a-z]{4,32}", t.word) and re.fullmatch("[a-z]{3,32}", left[1])):
                continue
            lo, hi = i, i + 1
            expected = left[1:2]
        raw = rows[t.pos].text[b[lo].start : b[hi - 1].end]
        if raw not in seen:
            seen.add(raw)
            yield Seed(lo, hi, raw, expected)


def context(b, start, end):
    return {
        b[i].word
        for i in [*range(max(0, start - RADIUS), start), *range(end, min(len(b), end + RADIUS))]
        if b[i].pos == b[start].pos
    }


def assess(a, b, reverse, seed, coords, row, offset):
    stop = offset + len(seed.source)
    positions = sorted({coords[(row, i)] for i in range(offset, stop) if (row, i) in coords})
    if not positions:
        return False, False, "unsure"
    lo, hi = positions[0], positions[-1] + 1
    whole = offset == b[lo].start and stop == b[hi - 1].end and hi - lo == seed.hi - seed.lo
    actual = mapped(lo, hi, a, reverse)
    observed = tuple(v.word for v in b[lo:hi])
    nearby = bool(context(b, seed.lo, seed.hi) & context(b, lo, hi))
    if actual == observed:
        return whole, nearby, "correct"
    if whole and actual == seed.expected:
        return whole, nearby, "consistent"
    return whole, nearby, "unsure"


def trial(ref, rows, zh):
    a, b = split_words(ref, zh), split_words(rows, zh)
    reverse = align(a, b, ref, rows)
    coords = {(t.pos, p): i for i, t in enumerate(b) for p in range(t.start, t.end)}
    totals = Counter(files=1, units=len(b), aligned=len(reverse))
    groups = defaultdict(Counter)
    for seed in seeds(a, b, reverse, rows, zh):
        totals.update(seeds=1)
        flags = defaultdict(set)
        anchor = b[seed.hi - 1]
        for j in range(anchor.pos, len(rows)):
            offset = anchor.end if j == anchor.pos else 0
            while (start := rows[j].text.find(seed.source, offset)) >= 0:
                offset = start + len(seed.source)
                whole, nearby, flag = assess(a, b, reverse, seed, coords, j, start)
                for key, use in (("literal", True), ("unit", whole), ("nearby", whole and nearby)):
                    if use:
                        flags[key].add(flag)
                        groups[key].update(["places", flag])
        for key, status in flags.items():
            groups[key].update(
                recurring=1,
                has_repeat=int("consistent" in status),
                has_valid_use=int("correct" in status),
                all_agree=int(status == {"consistent"}),
            )
    return totals, groups


def material(lang, partition):
    code = MODES[lang]
    for row, part, path in recordings() if lang == "zh" else question_files():
        if part["split"] != partition or row["language"] != lang[:2]:
            continue
        body = DRAFTS / (row["id"] + "-" + code + ".json")
        draft = Transcript.model_validate_json(body.read_bytes())
        if row["frames"] / RATE != draft.duration or code != draft.mode:
            raise ValueError("mismatched input")
        yield row["id"], reference(path, row, part), draft.cues, sha(body)


def evaluate(lang, partition):
    digest = hashlib.sha256()
    totals = Counter()
    groups = defaultdict(Counter)
    for _, ref, cues, stamp in material(lang, partition):
        digest.update(stamp.encode("utf-8"))
        data, arms = trial(ref, cues, lang == "zh")
        totals.update(data)
        for k, v in arms.items():
            groups[k].update(v)
    if totals["files"] != ({"dev": 3, "test": 2}[partition] if lang == "zh" else 9):
        raise ValueError("missing source")
    return {"input": digest.hexdigest(), "counts": dict(totals), "variants": dict(groups)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("partition", choices=["dev", "test"])
    p.add_argument("modes", nargs="+", choices=MODES)
    args = p.parse_args()
    TRIALS.mkdir(parents=True, exist_ok=True, mode=0o700)
    for key in args.modes:
        target = TRIALS / (args.partition + "-" + key + ".json")
        if target.exists():
            raise ValueError("aborting before overwrite")
        d = evaluate(key, args.partition)
        with target.open("x") as stream:
            json.dump(d, stream, indent=2)
        print(key, d["counts"], dict(d["variants"]), flush=True)


if __name__ == "__main__":
    main()
