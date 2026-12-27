"""Pinned, previously unused meeting collections. Offline by default; no code checkout."""

import argparse
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data/local/untouched-zh-v1"
PUBLIC = ROOT / "docs/studio/field-validation"
MANIFEST = PUBLIC / "blind-sources.json"
TEMPLATE = "https://v2.ly.govapi.tw/gazette_agenda_doc/{}/txt"
PINS = {
    "paddle": "8b97796f8ff0078a93a9bc5d51b7b647ea566602",
    "chinese-ig": "1d060ee277500061766b366bf22ccc8b50f0f711",
}
PATHS = {
    "paddle": r"(?:(?:pfcc|ppsigs|working_groups/01_TVM)/meetings/20\d\d/20\d\d-\d\d-\d\d|pposdwg/20\d\d-Q[12])-meeting-minutes\.md",
    "chinese-ig": r"meetings/20\d\d-\d\d(?:-\d\d)?\.md",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(name, *args, stdin=None):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", str(WORK / (name + ".git")), *args],
        input=stdin,
        timeout=60,
    )


def minutes(name):
    rows = []
    for line in git(name, "ls-tree", "-r", "-l", "-z", PINS[name]).decode().split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, kind, key, n = meta.split()
        if (
            mode in ("100644", "100755")
            and kind == "blob"
            and re.fullmatch(PATHS[name], path)
            and int(n) < 500000
        ):
            rows.append((path, key, int(n)))
    if len(rows) != {"paddle": 96, "chinese-ig": 5}[name]:
        raise ValueError("unexpected meeting count")
    data = git(
        name, "cat-file", "--batch", stdin=b"".join(key.encode() + b"\n" for _, key, _ in rows)
    )
    pos = 0
    for path, key, size in rows:
        start = data.index(b"\n", pos) + 1
        body = data[start : start + size]
        if (
            data[pos:start].decode().strip() != f"{key} blob {size}"
            or hashlib.sha1(b"blob " + str(size).encode() + b"\0" + body).hexdigest() != key
        ):
            raise ValueError("archive mismatch")
        pos = start + size + 1
        yield path, body.decode("utf-8-sig")


def grab(client, code, download, expected):
    if not re.fullmatch(r"\d{7,8}_\d{5}", code):
        raise ValueError("invalid bulletin number")
    path = WORK / "meetings" / (code + ".txt")
    if not path.exists() and download:
        time.sleep(2.3)
        with client.stream("GET", TEMPLATE.format(code)) as r:
            r.raise_for_status()
            data = bytearray()
            for piece in r.iter_bytes(65536):
                data += piece
                if len(data) > 2_500_000:
                    raise ValueError("text too long")
        if len(data) < 1000 or b"\x00" in data or b"<html" in data[:600].lower():
            raise ValueError("invalid text")
        data.decode("utf-8-sig")
        if expected and sha(data) != expected:
            raise ValueError("changed source")
        with path.open("xb") as dest:
            dest.write(data)
    data = path.read_bytes()
    if expected and sha(data) != expected:
        raise ValueError("different version of source")
    return sha(data)


def load(path):
    return json.loads(path.read_text())


def prepare(discovery, download):
    (WORK / "meetings").mkdir(exist_ok=True, parents=True, mode=0o700)
    initial = bool(discovery)
    if initial:
        if MANIFEST.exists():
            raise ValueError("frozen manifest already exists")
        items = [[k, day, None] for k, day in load(discovery)]
    else:
        items = load(MANIFEST)["bulletins"]
    if len(items) > 104 or len({x[0] for x in items}) != len(items):
        raise ValueError("invalid input inventory")
    processed = []
    skipped = []
    with httpx.Client(
        trust_env=False,
        timeout=30,
        follow_redirects=False,
        headers={"User-Agent": "MeetingStudio/1.0 offline academic evaluation"},
    ) as client:
        for k, day, expected in items:
            try:
                processed.append([k, day, grab(client, k, download, expected)])
            except (ValueError, httpx.HTTPError) as exc:
                if not initial:
                    raise
                skipped.append([k, type(exc).__name__])
                print("skip", k, type(exc).__name__, flush=True)
            if len(processed) % 10 == 0:
                print(len(processed), flush=True)
    if initial:
        if not processed:
            raise ValueError("no meeting records")
        packet = {"bulletins": processed, "skipped": skipped, "repositories": PINS}
        (WORK / "observed.json").write_text(json.dumps(packet, indent=2) + "\n")
    print("verified", len(processed), {name: len(list(minutes(name))) for name in PINS}, flush=True)


def docs():
    for repo in PINS:
        for path, body in minutes(repo):
            family = path.split("/")[0] if repo == "paddle" else repo
            yield family, path, body
    for code, _day, expected in load(MANIFEST)["bulletins"]:
        if not re.fullmatch(r"\d{7,8}_\d{5}", code):
            raise ValueError("bad identifier")
        data = (WORK / "meetings" / (code + ".txt")).read_bytes()
        if sha(data) != expected:
            raise ValueError("changed source")
        yield "council", code, data.decode("utf-8-sig")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--discover", type=Path)
    p.add_argument("--fetch", action="store_true")
    args = p.parse_args()
    prepare(args.discover, args.fetch)
