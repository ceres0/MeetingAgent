"""Pinned public Word documents. No fetch by default. No links from inside the documents."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

import httpx

from scripts.public_eval.field_archive import HOME, PUBLIC

BASE = HOME / "word"
MANIFEST = PUBLIC / "word-files.json"
DOMAINS = {
    "parish24": r"surlingham-pc\.gov\.uk/wp-content/uploads/2026/01",
    "parish25": r"surlingham-pc\.gov\.uk/wp-content/uploads/2026/01",
    "phila": r"www\.phila\.gov/media/\d{14}",
    "prg": r"www\.ndis\.gov\.au/sites/default/files/documents/2026-11",
    "daff": r"www\.agriculture\.gov\.au/sites/default/files/documents",
}


def documents():
    items = json.loads(MANIFEST.read_text(encoding="utf-8"))
    seen = set()
    for entry in items:
        name = entry["id"]
        group = name.partition("-")[0]
        if (
            group not in DOMAINS
            or not re.fullmatch(group + r"-[0-9]{1,2}", name)
            or name in seen
            or not re.fullmatch(
                "https://" + DOMAINS[group] + r"/(?:[-a-zA-Z0-9._]|%20)+\.docx", entry["url"]
            )
        ):
            raise ValueError("unexpected manifest entry")
        seen.add(name)
        if entry.get("skipped"):
            if name != "phila-2" or entry["skipped"] != "over_8_mib":
                raise ValueError("unknown exclusion")
            continue
        if not 900 < entry["bytes"] <= 8000000 or not re.fullmatch("[0-9a-f]{64}", entry["sha256"]):
            raise ValueError("invalid fingerprint")
        yield entry
    if len(seen) != 32 or "phila-2" not in seen:
        raise ValueError("incomplete manifest")


def checked(entry, data):
    if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError("document changed " + entry["id"])
    return data


def cached(entry, *, base=BASE):
    path = base / (entry["id"] + ".docx")
    if path.is_symlink() or path.stat().st_size != entry["bytes"]:
        raise ValueError("incorrect local file " + entry["id"])
    return checked(entry, path.read_bytes())


def reference(executable, entry, *, base=BASE):
    # Only fixed, hash-checked public corpus bytes reach the independent reader.
    raw = subprocess.run(
        [str(executable), "-I", "-B", str(Path(__file__).with_name("word_reference.py"))],
        input=cached(entry, base=base),
        capture_output=True,
        check=True,
        timeout=12,
        env={"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {},
    )
    return json.loads(raw.stdout)


def retrieve(client, entry, path):
    time.sleep(2.5)
    with client.stream("GET", entry["url"]) as response:
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code} for {entry['id']}")
        raw = bytearray()
        for part in response.iter_bytes(chunk_size=65536):
            raw.extend(part)
            if len(raw) > entry["bytes"]:
                raise ValueError("unexpected size " + entry["id"])
    checked(entry, raw)
    with path.open("xb") as stream:
        path.chmod(0o600)
        stream.write(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="only fill missing, approved public DOCX snapshots"
    )
    args = parser.parse_args()
    entries = list(documents())
    if args.fetch:
        BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
        with httpx.Client(
            timeout=40,
            trust_env=False,
            follow_redirects=False,
            headers={"User-Agent": "MeetingStudioEvaluation/1.0 local non-commercial research"},
        ) as client:
            for entry in entries:
                path = BASE / (entry["id"] + ".docx")
                if not path.exists():
                    retrieve(client, entry, path)
    print(len(entries), "files", sum(len(cached(entry)) for entry in entries), "verified bytes")


if __name__ == "__main__":
    main()
