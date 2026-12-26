"""Compare complete public meetings. Reference data never enters the recognizer."""

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from meeting_agent.studio import speech_decode as engine
from meeting_agent.studio.speech_file import blocks
from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.speech_data import (
    CHECKSUM,
    CORPORA,
    FILE,
    RATE,
    ROOT,
    SOURCE,
    english,
    location,
    mandarin,
    sha,
)
from scripts.public_eval.speech_metrics import score, summary
from scripts.public_eval.speech_trials import predict

LONG = PUBLIC / "speech-long.json"


def recordings():
    entries = json.loads(LONG.read_text())
    sets = json.loads(SOURCE.read_text())
    if (
        Counter(x["language"] for x in entries) != {"zh": 5, "en": 7}
        or len({x["id"] for x in entries}) != 12
    ):
        raise ValueError("unexpected set")
    for row in entries:
        key, lang = row["id"], row["language"]
        stem = location(key, lang)
        part = next(x for x in sets[lang] if x["id"] == key)
        path = CORPORA / "full" / stem.stem
        yield row, part, path


def reference(path, row, part):
    if row["language"] == "zh":
        grid = location(row["id"], "zh").parent / (row["id"] + ".TextGrid")
        if sha(grid) != part["grid"]:
            raise ValueError("invalid reference")
        rows = list(mandarin(grid))
    else:
        if sha(FILE) != CHECKSUM:
            raise ValueError("invalid reference")
        with ZipFile(FILE) as zf:
            rows = list(english(zf, row["id"]))
    if not rows:
        raise ValueError("empty reference")
    return sorted(r for r in rows if r.end > r.start)


def edges(turns, cues, n):
    import numpy as np

    result = {}
    length = 300 * RATE
    if n <= 2 * length:
        raise ValueError("short file")
    for key, start in (("first", 0), ("last", n - length)):
        source = np.zeros(length, dtype=bool)
        returned = np.zeros(length, dtype=bool)
        for target, items in [
            (source, ((t.start, t.end) for t in turns)),
            (returned, ((c["start"], c["end"]) for c in cues)),
        ]:
            for lo, hi in items:
                a, b = max(0, round(lo * RATE) - start), min(length, round(hi * RATE) - start)
                if b > a:
                    target[a:b] = True
        result[key + "_speech"] = int(source.sum())
        result[key + "_uncovered"] = int((source & ~returned).sum())
    final = max(t.end for t in turns)
    result["after_reference"] = sum(c["start"] > final + 10 for c in cues)
    return result


def chunked(rec, pcm, mode):
    """Same binary protocol as the UI. Assert sample-by-sample partition equivalence."""
    import numpy as np

    first = 0
    rows = []
    splits = []
    actual = []
    while first < len(pcm):
        data = pcm[first : first + engine.LIMIT]
        if first + len(data) < len(pcm):
            data = engine.complete_prefix(data, mode)
        offset = first // 2
        cuts = engine.windows(np.frombuffer(data, "<i2").astype("float32") / 32768, mode)
        actual.extend((offset + a, offset + b) for a, b in cuts)
        for c in engine.transcribe(rec, data, mode):
            rows.append(
                {
                    **c,
                    "start": round(offset / RATE + c["start"], 3),
                    "end": round(offset / RATE + c["end"], 3),
                }
            )
        first += len(data)
        splits.append(first // 2)
    signal = np.frombuffer(pcm, "<i2").astype("float32") / 32768
    if list(engine.windows(signal, mode)) != actual or splits[-1] * 2 != len(pcm):
        raise ValueError("changed window sequence")
    return rows, {"packets": len(splits), "windows": len(actual)}


def measure(row, part, path, rec, mode):
    if path.stat().st_size != row["bytes"] or sha(path) != row["sha256"]:
        raise ValueError("changed full meeting")
    lang = row["language"]
    pcm = b"".join(b for b, _ in blocks(path))
    n = len(pcm) // 2
    if n != row["frames"]:
        raise ValueError("lost frames")
    start = time.perf_counter()
    if mode == "hard":
        cues = predict(rec, pcm, "hard")
        counts = {}
    else:
        cues, counts = chunked(rec, pcm, mode)
    elapsed = time.perf_counter() - start
    turns = reference(path, row, part)
    totals, spans = score(turns, cues, n, lang)
    totals.update(edges(turns, cues, n))
    totals.update(counts)
    return {
        "totals": dict(totals),
        "spans": spans,
        "elapsed_ms": round(elapsed * 1000),
        "decoder": sha(Path(engine.__file__)),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("lang", choices=["en", "zh"])
    p.add_argument("arms", nargs="+", choices=["hard", "auto", "en_plus", "zh_raw", "en", "zh"])
    p.add_argument("--recording")
    args = p.parse_args()
    cases = [
        (r, g, f)
        for r, g, f in recordings()
        if r["language"] == args.lang and (not args.recording or args.recording == r["id"])
    ]
    if not cases:
        raise ValueError("unrecognized recording")
    for mode in args.arms:
        root = ROOT / "scores/long" / mode
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        rec = engine.recognizer(ROOT / "models", args.lang if mode == "hard" else mode)
        for row, part, path in cases:
            target = root / (row["id"] + ".json")
            if target.exists():
                if json.loads(target.read_text())["decoder"] != sha(Path(engine.__file__)):
                    raise ValueError("different decoder")
                continue
            value = measure(row, part, path, rec, mode)
            with target.open("x") as f:
                json.dump(value, f)
            stats = summary(Counter(value["totals"]), value["spans"])
            print(
                mode,
                row["id"],
                stats["units"],
                stats["error_pct"],
                stats["missed_time_pct"],
                value["elapsed_ms"],
                flush=True,
            )
        del rec


if __name__ == "__main__":
    main()
