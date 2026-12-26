"""Same-recording suggestion study. Never save a voiceprint or a pair of identities."""

import argparse
import json
import time
from collections import Counter, defaultdict

from meeting_agent.studio.speech_decode import RATE, recognizer, transcribe
from scripts.public_eval.speech_data import ROOT, mix_pcm, sha
from scripts.public_eval.speech_long import recordings, reference

MODEL = ROOT / "models/speakers/campplus.onnx"
DIGEST = "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"
DEV = {"L_R003S01C02", "M_R003S01C01", "S_R003S01C01", "Bed002", "Bmr005", "Bro005"}
OUT = ROOT / "scores/groups"
POINTS = [0, 20, 45, 70, 90]
SECONDS = 90
MINIMUM = 1.4


def extractor():
    import sherpa_onnx as so

    if MODEL.is_symlink() or sha(MODEL) != DIGEST:
        raise ValueError("unexpected local speaker model")
    return so.SpeakerEmbeddingExtractor(
        so.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=1)
    )


def vector(model, x):
    import numpy as np

    stream = model.create_stream()
    stream.accept_waveform(RATE, x)
    stream.input_finished()
    if not model.is_ready(stream):
        raise ValueError("audio span not available")
    v = np.asarray(model.compute(stream), dtype=np.float32)
    norm = np.linalg.norm(v)
    if not np.isfinite(norm) or norm <= 0:
        raise ValueError("unexpected feature")
    return v / norm


def candidates(model, samples, segments, *, consistency=False):
    import numpy as np

    rows = [s for s in segments if s["end"] - s["start"] + 1e-6 >= MINIMUM]
    if len(rows) < 2:
        return rows, {}
    whole = []
    beginnings = []
    endings = []
    centers = []
    for row in rows:
        a = round(row["start"] * RATE)
        b = round(row["end"] * RATE)
        edge = min(int(0.35 * RATE), (b - a - int(1.1 * RATE)) // 2)
        whole.append(vector(model, samples[a:b]))
        if consistency:
            n = max(round(RATE * 1.05), round((b - a) * 0.6))
            beginnings.append(vector(model, samples[a : a + n]))
            endings.append(vector(model, samples[b - n : b]))
        else:
            centers.append(vector(model, samples[a + edge : b - edge]))
    full = np.stack(whole)
    if consistency:
        heads, tails = np.stack(beginnings), np.stack(endings)
        similarity = full @ full.T
        parts = np.minimum(heads @ full.T, tails @ full.T)
        weakest = np.minimum(parts, parts.T)
        within = np.sum(heads * tails, axis=1)
        agreement = np.minimum(within[:, None], within[None, :])
        return rows, {
            "full": similarity,
            "halves": np.minimum(similarity, weakest + 0.13),
            "stable": np.minimum(similarity, agreement + 0.22),
        }
    center = np.stack(centers)
    left = full @ full.T
    right = center @ center.T
    return rows, {"full": left, "center": right, "both": np.minimum(left, right)}


def owner(row, offset, gold):
    amounts = Counter()
    for turn in gold:
        length = min(offset + row["end"], turn.end) - max(offset + row["start"], turn.start)
        if length > 0:
            amounts[turn.track] += length
    if amounts:
        track, best = amounts.most_common(1)[0]
        total = amounts.total()
        if best >= 0.7 and best >= 0.8 * total and total - best <= 0.35:
            return track
    return None


def record(counts, expected, choices, i):
    anchor = expected[i]
    correct = sum(anchor is not None and anchor == expected[j] for j in choices)
    counts.update(
        anchors=1,
        offered=int(bool(choices)),
        found=int(correct > 0),
        contaminated=int(correct < len(choices)),
        proposals=len(choices),
        correct=correct,
        uncertain=sum((anchor is None or expected[j] is None) for j in choices),
    )


def evaluate(total, runs, offset, gold, segments, rows, matrices, policies=None):
    expected = [owner(r, offset, gold) for r in rows]
    total.update(
        windows=1, segments=len(segments), eligible=len(rows), ambiguous=expected.count(None)
    )
    if len(rows) < 2:
        total.update(skipped=len(rows))
        return
    for i, row in enumerate(rows):
        others = [j for j in range(len(rows)) if j != i]
        total.update(
            anchors=1, possible=int(expected[i] is not None and expected.count(expected[i]) > 1)
        )
        nearest = sorted(
            others, key=lambda j: abs(rows[j]["start"] + rows[j]["end"] - row["start"] - row["end"])
        )
        record(runs["adjacent"], expected, nearest[:1], i)
        for method, matrix in matrices.items():
            ranked = sorted(others, key=lambda j: -float(matrix[i, j]))
            if policies is None:
                params = [
                    (n, k)
                    for n in [0, 25, 35, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90]
                    for k in [1, 3]
                ]
            else:
                params = policies.get(method, [])
            for n, k in params:
                chosen = [j for j in ranked[:k] if matrix[i, j] >= n / 100]
                record(runs[f"{method}_{n}_{k}"], expected, chosen, i)


def study(lang, split, policies=None, *, consistency=False):
    import numpy as np
    import soundfile as sf

    start = time.monotonic()
    rec = recognizer(ROOT / "models", "auto")
    model = extractor()
    runs = defaultdict(Counter)
    totals = Counter()
    for row, part, path in recordings():
        if row["language"] != lang or (row["id"] in DEV) != (split == "dev"):
            continue
        if sha(path) != row["sha256"]:
            raise ValueError("changed audio")
        gold = reference(path, row, part)
        with sf.SoundFile(str(path)) as f:
            totals.update(files=1)
            previous = 0
            for fraction in POINTS:
                begin = f.frames * fraction // 100
                if begin < previous:
                    raise ValueError("overlap")
                f.seek(begin)
                signal = f.read(SECONDS * RATE, dtype="float32", always_2d=True)
                if len(signal) != SECONDS * RATE:
                    raise ValueError("unexpected length")
                pcm = mix_pcm(signal)
                prev_cues = transcribe(rec, pcm, "auto")
                # Human labels are not examined until both ASR and acoustic ranking finish.
                rows, matrices = candidates(
                    model,
                    np.frombuffer(pcm, "<i2").astype("float32") / 32768,
                    prev_cues,
                    consistency=consistency,
                )
                evaluate(totals, runs, begin / RATE, gold, prev_cues, rows, matrices, policies)
                del matrices
                previous = begin + len(signal)
            print(
                lang,
                split,
                totals["windows"],
                "windows",
                round(time.monotonic() - start),
                flush=True,
            )
    if totals["files"] != (3 if split == "dev" else 4 if lang == "en" else 2):
        raise ValueError("group size")
    return {"counts": totals, "runs": runs}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=["dev", "test"])
    p.add_argument("languages", nargs="+", choices=["zh", "en"])
    p.add_argument("--consistency", action="store_true")
    args = p.parse_args()
    if args.split == "test" and not args.consistency:
        p.error("test uses --consistency to evaluate both frozen policies together")
    OUT.mkdir(exist_ok=True, parents=True, mode=0o700)
    for lang in args.languages:
        target = OUT / (args.split + ("-consistent-" if args.consistency else "-") + lang + ".json")
        if target.exists():
            raise ValueError("keep existing study")
        policies = (
            {
                choice: [
                    (threshold, 3) for threshold in [75, 78, 80, 82, 84, 85, 86, 87, 88, 89, 90]
                ]
                for choice in ["full", "halves", "stable"]
            }
            if args.consistency
            else None
        )
        if args.split == "test":
            policies = {"full": [(0, 1), (85, 3)], "halves": [(85, 3)]}
        values = study(lang, args.split, policies, consistency=args.consistency)
        with target.open("x") as f:
            json.dump(values, f, indent=2)
        print(values["counts"], flush=True)


if __name__ == "__main__":
    main()
