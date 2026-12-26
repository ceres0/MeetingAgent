"""Development baselines. Deliberately isolated from the shipping worker."""

import argparse
import json
import time
from collections import Counter

from scripts.public_eval.speech_data import ASSETS, RATE, ROOT, corpus, mix_pcm
from scripts.public_eval.speech_metrics import score, summary


def baseline(lang, itn=True):
    import sherpa_onnx as so

    return so.OfflineRecognizer.from_sense_voice(
        model=str(ASSETS / "model.int8.onnx"),
        tokens=str(ASSETS / "tokens.txt"),
        num_threads=3,
        language=lang,
        use_itn=itn,
    )


def parakeet():
    import sherpa_onnx as so

    root = ROOT / "models/parakeet"
    return so.OfflineRecognizer.from_transducer(
        encoder=str(root / "encoder.int8.onnx"),
        decoder=str(root / "decoder.int8.onnx"),
        joiner=str(root / "joiner.int8.onnx"),
        tokens=str(root / "tokens.txt"),
        model_type="nemo_transducer",
        num_threads=3,
    )


def windows(samples, strategy):
    import sherpa_onnx as so

    if strategy in {"quiet", "wide", "brief", "short", "small"}:
        import numpy as np

        low, high = {
            "quiet": (12, 22),
            "wide": (18, 28),
            "brief": (7, 13),
            "short": (5, 11),
            "small": (4, 9),
        }[strategy]
        pos = 0
        blocks = []
        while len(samples) - pos > high * RATE:
            start = pos + low * RATE
            stop = min(pos + high * RATE, len(samples) - 4 * RATE)
            # 120ms moving mean square on a 10ms grid. No samples are removed.
            power = np.square(samples[start - 960 : stop + 960], dtype=np.float64)
            energy = np.r_[0.0, np.cumsum(power)]
            level = energy[1920::160] - energy[:-1920:160]
            cut = start + 160 * int(np.argmin(level))
            blocks.append((pos, cut))
            pos = cut
        return [*blocks, (pos, len(samples))]
    if strategy == "hard":
        return [(i, min(len(samples), i + 15 * RATE)) for i in range(0, len(samples), 15 * RATE)]
    cfg = so.VadModelConfig()
    cfg.silero_vad.model = str(ASSETS / "silero_vad.onnx")
    if strategy not in {"plain", "pad"}:
        cfg.silero_vad.min_speech_duration = 0.16
        cfg.silero_vad.threshold = 0.34
        cfg.silero_vad.max_speech_duration = 14
    vad = so.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
    spans = []
    for i in range(0, len(samples) + 512, 512):
        if i >= len(samples):
            vad.flush()
        else:
            vad.accept_waveform(samples[i : i + 512])
        while not vad.empty():
            seg = vad.front
            a, b = max(0, seg.start), min(len(samples), seg.start + len(seg.samples))
            if a < b:
                if (
                    strategy in {"merge", "group"}
                    and spans
                    and a - spans[-1][1] <= (2 if strategy == "merge" else 4) * RATE
                    and b - spans[-1][0] <= 18 * RATE
                ):
                    a, b = spans.pop()[0], b
                spans.append((a, b))
            vad.pop()
    if strategy == "plain":
        return spans
    return [
        (
            max((spans[j - 1][1] + a) // 2 if j else 0, a - 4800),
            min((b + spans[j + 1][0]) // 2 if j + 1 < len(spans) else len(samples), b + 3200),
        )
        for j, (a, b) in enumerate(spans)
    ]


def predict(rec, pcm, strategy, mods=()):
    import numpy as np

    x = np.frombuffer(pcm, "<i2").astype("float32") / 32768
    if "gain" in mods:
        x = np.clip(x * min(20, 0.15 / max(float(np.sqrt(np.mean(x * x))), 0.001)), -1.0, 1.0)
    output = []
    for a, b in windows(x, strategy):
        s = rec.create_stream()
        s.accept_waveform(RATE, x[a:b])
        rec.decode_stream(s)
        message = s.result.text.strip()
        if message:
            output.append({"start": a / RATE, "end": b / RATE, "text": message})
    return output


def trial(cases, lang, choice):
    strategy, *mods = choice.split("-")
    start = time.perf_counter()
    rec = (
        parakeet()
        if "parakeet" in mods
        else baseline("auto" if "auto" in mods else lang, itn="raw" not in mods)
    )
    before = time.perf_counter()
    totals = Counter()
    lengths = []
    by_file = {}
    for key, pcm, turns in cases:
        pred = predict(rec, pcm[int("first" in mods)], strategy, mods)
        row, spans = score(turns, pred, len(pcm[0]) // 2, lang)
        totals.update(row)
        lengths.extend(spans)
        by_file[key] = row["edits"]
    after = time.perf_counter()
    return {
        **summary(totals, lengths),
        "load_ms": round((before - start) * 1000),
        "elapsed_ms": round((after - before) * 1000),
        "per_file": by_file,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("language", choices=["zh", "en"])
    p.add_argument("trials", nargs="+")
    p.add_argument("--split", choices=["dev", "test", "train", "external"], default="dev")
    args = p.parse_args()
    from meeting_agent.studio.speech_models import PARAKEET, SENSE
    from scripts.public_eval.speech_archive import ACTIVITY

    packs = {PARAKEET if "parakeet" in name else SENSE for name in args.trials}
    if any(
        name.partition("-")[0] in {"plain", "pad", "soft", "merge", "group"} for name in args.trials
    ):
        packs.add(ACTIVITY)
    for pack in packs:
        pack.check(ROOT / "models")
    cases = [
        (key, (mix_pcm(x), mix_pcm(x, True)), t) for key, x, t in corpus(args.language, args.split)
    ]
    if not cases:
        raise ValueError("empty partition")
    home = ROOT / "scores" / args.language / args.split
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in args.trials:
        if not all(
            v
            in {
                "hard",
                "plain",
                "pad",
                "merge",
                "group",
                "soft",
                "auto",
                "raw",
                "gain",
                "quiet",
                "wide",
                "brief",
                "short",
                "small",
                "first",
                "parakeet",
            }
            for v in name.split("-")
        ):
            raise ValueError("unknown trial")
        target = home / (name + ".json")
        if target.exists():
            raise ValueError("keep historical results")
        values = trial(cases, args.language, name)
        with target.open("x") as f:
            json.dump(values, f, indent=2)
        print(
            name,
            {
                k: values.get(k)
                for k in (
                    "files",
                    "units",
                    "error_pct",
                    "digit_folded",
                    "missed_time_pct",
                    "median_ms",
                    "p90_ms",
                    "elapsed_ms",
                )
            },
            flush=True,
        )


if __name__ == "__main__":
    main()
