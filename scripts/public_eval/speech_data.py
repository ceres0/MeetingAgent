"""Read checked public speech prefixes and their *manual* references for scoring only."""

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

from scripts.public_eval.collect import sha
from scripts.public_eval.field_archive import HOME, PUBLIC
from scripts.public_eval.mrda import CHECKSUM, FILE, ID, word_indexes

ROOT = HOME / "speech"
CORPORA = ROOT / "corpora"
ASSETS = ROOT / "models/sense"
SOURCE = PUBLIC / "speech-files.json"
RATE = 16000
DIGITS = str.maketrans("零一二三四五六七八九〇幺", "012345678901")


def units(text, lang, fold_digits=False):
    value = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    if lang == "zh":
        if fold_digits:
            value = value.translate(DIGITS)
        return [c for c in value if c.isalnum()]
    if lang != "en":
        raise ValueError("unexpected language")
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)*", value)


@dataclass(frozen=True, order=True)
class Turn:
    start: float
    track: str
    index: int
    end: float
    text: str


def mandarin(path):
    grid = path.read_text("utf-8-sig")
    for i, block in enumerate(re.split(r"\bitem \[\d+\]:", grid)[1:]):
        if 'class = "IntervalTier"' not in block:
            raise ValueError("unrecognized tier")
        parts = re.findall(r'xmin = ([0-9.]+)\s+xmax = ([0-9.]+)\s+text = "((?:[^"]|"")*)"', block)
        if len(parts) != int(re.search(r"intervals: size = (\d+)", block)[1]):
            raise ValueError("not all intervals read")
        for j, (start, end, text) in enumerate(parts):
            text = re.sub(r"<[^>]*>", "", text.replace('""', '"')).strip()
            if units(text, "zh"):
                yield Turn(float(start), str(i), j, float(end), text)


def english(zf, key):
    prefix = "ICSIplus/Segments/" + key + "."
    for path in sorted(zf.namelist()):
        if not path.startswith(prefix) or not path.endswith(".segs.xml"):
            continue
        stem = Path(path).name.removesuffix(".segs.xml")
        words = ET.fromstring(zf.read(f"ICSIplus/Words/{stem}.words.xml"))
        ids = {w.get(ID): i for i, w in enumerate(words)}
        surfaces = [w.text.strip() if w.tag == "w" and w.text else "" for w in words]
        for index, segment in enumerate(ET.fromstring(zf.read(path))):
            start, end = float(segment.get("starttime")), float(segment.get("endtime"))
            text = " ".join(surfaces[i] for i in word_indexes(segment, ids) if surfaces[i])
            if units(text, "en"):
                yield Turn(start, stem.split(".")[1], index, end, text)


def boundary(rows, begin=0.0, limit=90.0):
    """Discard only the partial trailing sentence(s), long before running either system."""
    valid = [r for r in sorted(rows) if r.start >= begin and r.start < limit and r.end > r.start]
    ends = sorted({r.end for r in valid if r.end <= limit}, reverse=True)
    for cutoff in ends:
        if not any(r.start < cutoff < r.end for r in valid):
            return round(cutoff * RATE), [r for r in valid if r.end <= cutoff]
    return round(limit * RATE), []


def location(key, lang):
    if lang == "zh" and re.fullmatch(r"[LMS]_R00[34]S0[1-6]C0[12]", key):
        return CORPORA / "aishell" / (key + ".flac.part")
    if lang == "en" and re.fullmatch(r"B[a-z]{2}\d{3}", key):
        return CORPORA / "icsi" / (key + ".wav.part")
    raise ValueError("unexpected recording")


def read_recording(key, lang, digest, zf=None, *, verify=True):
    import numpy as np
    import soundfile as sf

    path = location(key, lang)
    if verify and sha(path) != digest["audio"]:
        raise ValueError("changed recording")
    if lang == "zh":
        reference = path.parent / (key + ".TextGrid")
        if verify and sha(reference) != digest["grid"]:
            raise ValueError("changed reference")
        rows = list(mandarin(reference))
    else:
        rows = list(english(zf, key))
    if not rows:
        raise ValueError("missing reference")
    frames, turns = boundary(rows)
    with sf.SoundFile(str(path)) as f:
        if f.samplerate != RATE or f.channels != (8 if lang == "zh" else 1):
            raise ValueError("unexpected format")
        samples = f.read(frames, dtype="float32", always_2d=True)
    if len(samples) != frames or not np.isfinite(samples).all():
        raise ValueError("truncated or malformed signal")
    return samples, turns


def corpus(lang, split):
    manifest = json.loads(SOURCE.read_text("utf-8"))
    if lang == "en" and sha(FILE) != CHECKSUM:
        raise ValueError("unexpected manual reference archive")
    from contextlib import nullcontext

    with ZipFile(FILE) if lang == "en" else nullcontext() as zf:
        for row in manifest[lang]:
            if row["split"] == split:
                yield row["id"], *read_recording(row["id"], lang, row, zf)


def mix_pcm(samples, first=False):
    import numpy as np

    mono = samples[:, 0] if first else samples.mean(axis=1)
    return np.clip(np.rint(mono * 32768), -32768, 32767).astype("<i2").tobytes()
