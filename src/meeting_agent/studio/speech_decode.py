"""CPU-only, memory-only ASR and approximate cues on the original PCM timeline."""

import math
import re

from meeting_agent.studio.speech_models import PARAKEET, SENSE

RATE = 16_000
MODES = {"auto": SENSE, "zh": SENSE, "zh_raw": SENSE, "en": SENSE, "en_plus": PARAKEET}
MAX_SECONDS = 96
LIMIT = 2 * RATE * MAX_SECONDS


def recognizer(root, mode):
    import sherpa_onnx as so

    pack = MODES[mode]
    path = pack.check(root)
    if pack is PARAKEET:
        return so.OfflineRecognizer.from_transducer(
            encoder=str(path / "encoder.int8.onnx"),
            decoder=str(path / "decoder.int8.onnx"),
            joiner=str(path / "joiner.int8.onnx"),
            tokens=str(path / "tokens.txt"),
            model_type="nemo_transducer",
            num_threads=3,
        )
    return so.OfflineRecognizer.from_sense_voice(
        model=str(path / "model.int8.onnx"),
        tokens=str(path / "tokens.txt"),
        num_threads=3,
        language="zh" if mode == "zh_raw" else mode,
        use_itn=mode != "zh_raw",
    )


def windows(samples, mode="auto"):
    """Choose a quiet 120 ms window for a cut, retaining both sides exactly once."""
    import numpy as np

    low, high = (7, 13) if mode == "en_plus" else (12, 22)
    pos = 0
    while len(samples) - pos > high * RATE:
        start = pos + low * RATE
        stop = min(pos + high * RATE, len(samples) - 4 * RATE)
        power = np.square(samples[start - 960 : stop + 960], dtype=np.float64)
        energy = np.r_[0.0, np.cumsum(power)]
        level = energy[1920::160] - energy[:-1920:160]
        cut = start + 160 * int(np.argmin(level))
        yield pos, cut
        pos = cut
    if pos < len(samples):
        yield pos, len(samples)


def complete_prefix(pcm, mode="auto"):
    """Consume exactly the windows a continuous decode would choose.

    A decision needs up to 22 seconds plus the four-second final-window
    allowance. Defer the undecidable tail until more input is available.
    """
    import numpy as np

    if len(pcm) != LIMIT:
        raise ValueError("speech_pcm")
    samples = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    last = max(end for start, end in windows(samples, mode) if len(samples) - start >= 26 * RATE)
    return pcm[: last * 2]


def _joined(word):
    return "".join(word).replace("▁", " ")


def _lexical(text):
    return any(c.isalnum() for c in text)


def _split(left, right):
    # The token boundary may occur inside a name, contraction, version or quantity.
    if not left or not right or right[0].isspace() or left[-1].isspace():
        return True
    if left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum():
        return False
    return not (
        re.search(r"[\d][.,:，/+-]$", left)
        and right[0].isdigit()
        or left[-1] in "'’-"
        and right[0].isascii()
        and right[0].isalpha()
    )


def cues(text, tokens, timestamps, start, end):
    """Use token times as approximate playback anchors, never as speaker boundaries."""
    text = text.strip()
    if not _lexical(text):
        return []
    first = round(start * 1000 / RATE)
    last = end * 1000 // RATE
    if last <= first:
        return []
    fallback = [{"start": first / 1000, "end": last / 1000, "text": text}]
    if (
        not tokens
        or len(tokens) != len(timestamps)
        or _joined(tokens).strip() != text
        or any(not math.isfinite(t) or t < 0 or t > (end - start) / RATE + 0.1 for t in timestamps)
        or any(x > y for x, y in zip(timestamps, timestamps[1:], strict=False))
    ):
        return fallback
    chunks = []
    begin = previous = None
    buffer = ""
    for word, t in zip(tokens, timestamps, strict=True):
        term = word.replace("▁", " ")
        if _lexical(term):
            anchor = first + round(t * 1000)
            if (
                begin is not None
                and _split(buffer, term)
                and (
                    anchor - previous >= 900
                    or (anchor - begin >= 1200 and re.search(r"[。！？!?…\.][”’\"」]*\s*$", buffer))
                    or (anchor - begin >= 4500 and re.search(r"[,，、；;]\s*$", buffer))
                    or anchor - begin >= 9500
                )
            ):
                chunks.append((begin, previous, buffer.strip()))
                begin = None
                buffer = ""
            if begin is None:
                begin = anchor
            previous = anchor
        buffer += term
    if begin is None:
        return fallback
    chunks.append((begin, previous, buffer.strip()))
    result = []
    for j, (a, b, body) in enumerate(chunks):
        left = (a + chunks[j - 1][1]) // 2 if j else first
        right = (b + chunks[j + 1][0]) // 2 if j + 1 < len(chunks) else last
        lo = max(left, a - 620)
        hi = min(right, b + 900)
        if not first <= lo < hi <= last:
            return fallback
        result.append({"start": lo / 1000, "end": hi / 1000, "text": body})
    return result


def has_modulation(samples):
    """Reject constant hum, stationary hiss, and isolated spikes on a whole window.

    Compare short-time changes with the local floor, not an absolute microphone
    volume. This is a conservative veto, not a word or speaker confidence score.
    """
    import numpy as np

    n = len(samples) // 320
    if n < 5:
        return False
    frames = samples[: n * 320].reshape(n, 320)
    # Suppress low-frequency hum before inspecting amplitude modulation.
    energy = np.mean(np.square(frames[:, 1:] - 0.95 * frames[:, :-1]), axis=1)
    floor = max(1.0e-10, float(np.quantile(energy, 0.10)) * 2.5)
    active = (energy > floor).astype(np.int16)
    return bool(np.max(np.convolve(active, [1, 1, 1, 1, 1], mode="valid")) >= 3)


def transcribe(rec, pcm, mode="auto"):
    """Return text and times only. Empty or constant PCM never creates a statement."""
    import numpy as np

    if not pcm or len(pcm) > LIMIT or len(pcm) % 2:
        raise ValueError("speech_pcm")
    signal = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    rows = []
    for start, end in windows(signal, mode):
        samples = signal[start:end]
        if not has_modulation(samples):
            continue
        stream = rec.create_stream()
        stream.accept_waveform(RATE, samples)
        rec.decode_stream(stream)
        result = stream.result
        rows.extend(cues(result.text, result.tokens, result.timestamps, start, end))
    return rows
