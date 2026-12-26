"""Verify the recorded prefixes by default. Explicit --fetch enables public HTTPS reads."""

import argparse
import json
import os
import re
import tempfile
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from meeting_agent.studio.speech_models import File, Pack, allowed_url, install
from scripts.public_eval.collect import sha
from scripts.public_eval.mrda import CHECKSUM, FILE, URL
from scripts.public_eval.speech_data import ROOT, SOURCE, location

CHINESE = "https://huggingface.co/datasets/AISHELL/AISHELL-4/resolve/aada72727856313b19d4a030383c426364931dbf/test"
ENGLISH = "https://groups.inf.ed.ac.uk/ami//ICSIsignals/NXT"
ACTIVITY = Pack(
    "sense",
    "Silero VAD · Silero Team · MIT",
    "csukuangfj/vad",
    "fba88cd2e921609e7675c3aaf51e0b9b295da4bc",
    (
        File(
            "silero_vad.onnx",
            1807522,
            "a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28",
        ),
    ),
)
SPLITS = {"zh": {"dev": 12, "test": 8}, "en": {"dev": 9, "test": 9, "train": 41, "external": 16}}


def assets():
    manifest = json.loads(SOURCE.read_text("utf-8"))
    if set(manifest) != set(SPLITS):
        raise ValueError("unexpected corpus")
    seen = set()
    for lang, groups in SPLITS.items():
        rows = manifest[lang]
        if Counter(r["split"] for r in rows) != groups:
            raise ValueError("unexpected speech split")
        for row in rows:
            key = row["id"]
            if key in seen or set(row) != (
                {"id", "split", "audio", "grid"} if lang == "zh" else {"id", "split", "audio"}
            ):
                raise ValueError("changed source")
            seen.add(key)
            path = location(key, lang)
            if lang == "zh":
                if row["split"] != ("dev" if "_R003" in key else "test"):
                    raise ValueError("wrong group")
                yield (
                    path.parent / (key + ".TextGrid"),
                    row["grid"],
                    f"{CHINESE}/TextGrid/{key}.TextGrid",
                    None,
                )
                yield path, row["audio"], f"{CHINESE}/wav/{key}.flac", 24 * 1024**2
            else:
                yield path, row["audio"], f"{ENGLISH}/{key}.interaction.wav", 3 * 1024**2


def fetch(path, digest, url, size, *, whole=None):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    headers = {
        "Accept-Encoding": "identity",
        "User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial local research)",
    }
    if size:
        headers["Range"] = f"bytes=0-{size - 1}"
    with httpx.Client(
        timeout=90, trust_env=False, follow_redirects=False, headers=headers
    ) as client:
        for _ in range(6):
            address = urlsplit(url)
            if not (
                allowed_url(url)
                or (address.scheme == "https" and address.netloc == "groups.inf.ed.ac.uk")
            ):
                raise ValueError("unexpected domain")
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue
                if response.status_code != (206 if size else 200) or (
                    size
                    and not response.headers.get("content-range", "").startswith(
                        f"bytes 0-{size - 1}/"
                    )
                ):
                    raise ValueError("missing exact byte range")
                with tempfile.TemporaryDirectory(dir=path.parent) as folder:
                    dest = Path(folder) / "prefix"
                    with dest.open("xb") as f:
                        for chunk in response.iter_bytes(chunk_size=65536):
                            if f.tell() + len(chunk) > (size or whole or 3000000):
                                raise ValueError("budget")
                            f.write(chunk)
                    if sha(dest) != digest:
                        raise ValueError("source changed")
                    os.link(dest, path)
                return
    raise ValueError("redirects")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument(
        "--full", action="store_true", help="Also verify twelve complete recordings"
    )
    parser.add_argument(
        "--activity", action="store_true", help="Also verify the evaluation-only VAD baseline"
    )
    args = parser.parse_args()
    if args.fetch and not FILE.exists():
        try:
            fetch(FILE, CHECKSUM, URL, None, whole=62000000)
        except httpx.HTTPError:
            raise SystemExit("failed to retrieve ICSI annotations") from None
    if FILE.is_symlink() or not FILE.is_file() or sha(FILE) != CHECKSUM:
        raise ValueError("ICSI manual archive missing or changed, see --fetch")
    total = 0
    for path, digest, url, size in assets():
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("invalid fingerprint")
        if args.fetch and not path.exists():
            time.sleep(1.4)
            try:
                fetch(path, digest, url, size)
            except httpx.HTTPError:
                raise SystemExit("failed to retrieve " + path.name) from None
        if path.is_symlink() or sha(path) != digest or (size and path.stat().st_size != size):
            raise ValueError("unexpected recording or annotation")
        total += 1
    if args.full:
        from scripts.public_eval.speech_long import recordings

        for row, _part, path in recordings():
            lang, key = row["language"], row["id"]
            url = (
                f"{CHINESE}/wav/{key}.flac" if lang == "zh" else f"{ENGLISH}/{key}.interaction.wav"
            )
            if not 0 < row["bytes"] <= 300 * 1024**2 or not re.fullmatch(
                "[a-f0-9]{64}", row["sha256"]
            ):
                raise ValueError("invalid limits")
            if args.fetch and not path.exists():
                time.sleep(2.5)
                try:
                    fetch(path, row["sha256"], url, None, whole=row["bytes"])
                except httpx.HTTPError:
                    raise SystemExit("failed to retrieve " + path.name) from None
            if (
                path.is_symlink()
                or path.stat().st_size != row["bytes"]
                or sha(path) != row["sha256"]
            ):
                raise ValueError("changed recording")
            with path.open("rb") as full, location(key, lang).open("rb") as prefix:
                first = prefix.read()
                if full.read(len(first)) != first:
                    raise ValueError("different initial audio")
            total += 1
    if args.activity:
        install(ROOT / "models", ACTIVITY, fetch=args.fetch)
    print(json.dumps({"checked": total, "splits": SPLITS}))


if __name__ == "__main__":
    main()
