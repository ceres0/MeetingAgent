"""Run the same local decoder and file path used by the CLI on approved recordings."""

import argparse
import hashlib
import json
import time
import wave

import httpx

from meeting_agent.studio.speech_file import transcribe_file
from meeting_agent.studio.speech_import import LocalSpeech
from meeting_agent.studio.speech_packet import Transcript
from scripts.public_eval.speech_archive import ENGLISH, fetch
from scripts.public_eval.speech_data import CORPORA, PUBLIC, RATE, ROOT, SOURCE, sha
from scripts.public_eval.speech_long import recordings
from scripts.public_eval.spoken import DRAFTS

ADDITIONAL = PUBLIC / "recording-questions.json"


def question_files():
    selected = {
        r["id"] for r in json.loads(SOURCE.read_text())["en"] if r["split"] in {"dev", "test"}
    }
    extended = json.loads(ADDITIONAL.read_text("utf-8"))
    known = list(recordings())
    extras = selected - {row["id"] for row, _, _ in known}
    if len(extras) != 12 or sorted(extras) != sorted(row["id"] for row in extended):
        raise ValueError("wrong full recording subset")
    index = {r["id"]: r for r in json.loads(SOURCE.read_text())["en"]}
    for row, part, path in known:
        if row["id"] in selected:
            yield row, part, path
    for entry in extended:
        key = entry["id"]
        if not 0 < entry["bytes"] <= 160 * 1024**2 or entry["language"] != "en":
            raise ValueError("unexpected size")
        yield entry, index[key], CORPORA / "questions" / (key + ".wav")


def verify(record, part, path):
    if path.is_symlink() or path.stat().st_size != record["bytes"] or sha(path) != record["sha256"]:
        raise ValueError("recording changed")
    if record["language"] == "en":
        with path.open("rb") as f:
            if hashlib.sha256(f.read(3 * 1024**2)).hexdigest() != part["audio"]:
                raise ValueError("prefix differs")
        with wave.open(str(path)) as f:
            if (
                f.getnchannels() != 1
                or f.getsampwidth() != 2
                or f.getframerate() != RATE
                or f.getnframes() != record["frames"]
            ):
                raise ValueError("unexpected English signal")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--questions", action="store_true", help="all 18 time-aligned academic recordings"
    )
    p.add_argument(
        "--fetch", action="store_true", help="fetch missing *additional* recordings only"
    )
    p.add_argument("--verify", action="store_true", help="check existing files without recognition")
    p.add_argument("--mode", choices=["auto", "en_plus", "both"], default="both")
    args = p.parse_args()
    engine = None if args.verify else LocalSpeech(ROOT / "models")
    for item, part, path in question_files() if args.questions else recordings():
        if args.fetch and args.questions and path.parent.name == "questions" and not path.exists():
            time.sleep(2.0)
            try:
                fetch(
                    path,
                    item["sha256"],
                    ENGLISH + "/" + item["id"] + ".interaction.wav",
                    None,
                    whole=item["bytes"],
                )
            except httpx.HTTPError:
                raise SystemExit("public recording unavailable") from None
        verify(item, part, path)
        if args.verify:
            continue
        DRAFTS.mkdir(mode=0o700, parents=True, exist_ok=True)
        for mode in ["auto", "en_plus"] if args.mode == "both" else [args.mode]:
            if mode == "en_plus" and item["language"] != "en":
                continue
            out = DRAFTS / (item["id"] + "-" + mode + ".json")
            if not out.exists():
                transcribe_file(engine, mode, path, out)
            draft = Transcript.model_validate_json(out.read_bytes())
            if (
                draft.mode != mode
                or round(draft.duration * RATE) != item["frames"]
                or not draft.cues
            ):
                raise ValueError("incomplete draft")
            print(item["id"], mode, len(draft.cues), flush=True)


if __name__ == "__main__":
    main()
