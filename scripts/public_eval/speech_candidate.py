"""Measure shipped PCM handling against only the original time-aligned human labels."""

import argparse
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path

from meeting_agent.studio import speech_decode as speech
from scripts.public_eval.speech_data import RATE, ROOT, corpus, mix_pcm
from scripts.public_eval.speech_metrics import score, summary


def candidate(cases, lang, mode):
    start = time.perf_counter()
    rec = speech.recognizer(ROOT / "models", mode)
    before = time.perf_counter()
    totals = Counter()
    lengths = []
    split = {"lower": Counter(), "higher": Counter()}
    by_file = {}
    for key, pcm, turns in cases:
        prediction = speech.transcribe(rec, pcm, mode)
        row, spans = score(turns, prediction, len(pcm) // 2, lang)
        totals.update(row)
        lengths.extend(spans)
        by_file[key] = row["edits"]
        group = split["higher" if 10 * row["overlapping"] >= row["frames"] else "lower"]
        group.update(files=1, edits=row["edits"], units=row["units"])
    after = time.perf_counter()
    return {
        **summary(totals, lengths),
        "load_ms": round((before - start) * 1000),
        "elapsed_ms": round((after - before) * 1000),
        "per_file": by_file,
        "overlap_groups": split,
        "decoder": hashlib.sha256(Path(speech.__file__).read_bytes()).hexdigest(),
    }


def negatives(mode, *, guarded=True):
    import numpy as np

    rec = speech.recognizer(ROOT / "models", mode)
    n = 12 * RATE
    rng = np.random.default_rng(314)
    controls = [
        ("silence", np.zeros(n)),
        ("bias", np.full(n, 14.0)),
        ("quiet", rng.normal(0, 2, n)),
        ("hiss", rng.normal(0, 150, n)),
        ("fan", np.sin(2 * np.pi * 60 * np.arange(n) / RATE) * 140),
        ("clicks", (rng.random(n) > 0.9999) * rng.normal(0, 5000, n)),
    ]
    from contextlib import nullcontext
    from unittest.mock import patch

    before = patch.object(speech, "has_modulation", lambda x: float(np.ptp(x)) >= 2 / 32768)
    with nullcontext() if guarded else before:
        return {
            k: len(
                speech.transcribe(
                    rec, np.clip(np.rint(x), -32768, 32767).astype("<i2").tobytes(), mode
                )
            )
            for k, x in controls
        }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("language", choices=["zh", "en"])
    p.add_argument("modes", nargs="+", choices=sorted(speech.MODES))
    p.add_argument("--split", choices=["dev", "test", "train", "external"], default="dev")
    p.add_argument("--label", default="product")
    p.add_argument("--noise", action="store_true")
    args = p.parse_args()
    if not re.fullmatch("[a-z0-9_]{1,24}", args.label):
        raise ValueError("unrecognized label")
    if args.noise:
        for mode in args.modes:
            print(
                mode, "before", negatives(mode, guarded=False), "after", negatives(mode), flush=True
            )
        return
    cases = [(key, mix_pcm(x), t) for key, x, t in corpus(args.language, args.split)]
    if not cases:
        raise ValueError("empty partition")
    home = ROOT / "scores" / args.language / args.split
    home.mkdir(exist_ok=True, parents=True, mode=0o700)
    for mode in args.modes:
        target = home / (args.label + "-" + mode + ".json")
        if target.exists():
            raise ValueError("keep historical results")
        values = candidate(cases, args.language, mode)
        with target.open("x") as f:
            json.dump(values, f, indent=2)
        print(
            mode,
            {
                k: values[k]
                for k in (
                    "error_pct",
                    "missed_time_pct",
                    "missed_short",
                    "median_ms",
                    "p90_ms",
                    "elapsed_ms",
                    "overlap_groups",
                )
            },
            flush=True,
        )


if __name__ == "__main__":
    main()
