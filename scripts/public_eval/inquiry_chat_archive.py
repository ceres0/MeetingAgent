"""Extend the previous DebConf series using pinned public text logs, never live workspaces."""

import argparse
import json
import re
import time
from collections import Counter

import httpx

from scripts.public_eval.claim_cases import WORK
from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.series import TEAMS
from scripts.public_eval.sources import chat_record, sha

FOLDER = WORK / "chats"
MANIFEST = PUBLIC / "inquiry-logs.json"
ROOT = "https://meetbot.debian.net/"
YEARS = (2026, 2021, 2020)


def url_for(name):
    match = re.fullmatch(
        r"(debconf-video|debconf-team)\.(2020|2021|2026)-\d\d-\d\d-\d\d\.\d\d\.log\.txt", name
    )
    if not match or name.split(".")[1][:10] > "2026-12-26":
        raise ValueError("invalid log name")
    return f"{ROOT}{match[1]}/{match[2]}/{name}"


def fetch(c, path, url):
    if path.exists():
        return
    time.sleep(2.3)
    with c.stream("GET", url) as response:
        response.raise_for_status()
        raw = bytearray()
        for chunk in response.iter_bytes(65536):
            raw.extend(chunk)
            if len(raw) > 2_000_000:
                raise ValueError("unexpected log size")
        if b"\0" in raw or (path.suffix == ".txt" and b"#startmeeting" not in raw):
            raise ValueError("not a meeting")
        raw.decode()
    with path.open("xb") as dest:
        dest.write(raw)


def discover(c):
    for year in YEARS:
        for team in TEAMS:
            page = FOLDER / f"{team}-{year}.html"
            try:
                fetch(c, page, f"{ROOT}{team}/{year}/")
            except (httpx.HTTPError, ValueError) as exc:
                print(year, team, "index unavailable", type(exc).__name__, flush=True)
                continue
            listed = set(re.findall(r'href="([-a-z0-9.]+\.log\.txt)"', page.read_text()))
            if len(listed) > 100:
                raise ValueError("unexpected index size")
            print(year, team, len(listed), flush=True)
            for name in sorted(listed):
                if name.startswith(f"{team}.{year}-") and name.split(".")[1][:10] <= "2026-12-26":
                    yield name, None


def prepare(download):
    FOLDER.mkdir(exist_ok=True, parents=True, mode=0o700)
    known = MANIFEST if MANIFEST.exists() else FOLDER / "manifest.json"
    if not known.exists() and not download:
        raise ValueError("missing manifest")
    saved = json.loads(known.read_text()) if known.exists() else {}
    counts = Counter()
    data = {}
    missed = []
    with httpx.Client(
        trust_env=False,
        timeout=25,
        follow_redirects=False,
        headers={"User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial local research)"},
    ) as c:
        for name, expected in saved["files"].items() if saved else discover(c):
            path = FOLDER / name
            url = url_for(name)
            try:
                if download:
                    fetch(c, path, url)
                if expected and expected != sha(path):
                    raise ValueError("source changed")
                record = chat_record(path, "debian", name.split(".")[0], "extra")
                data[name] = sha(path)
                counts[record.date[:4]] += 1
                if len(data) % 10 == 0:
                    print("verified", len(data), flush=True)
            except (ValueError, httpx.HTTPError) as exc:
                if expected:
                    raise
                print("skip", name, type(exc).__name__, flush=True)
                missed.append(name)
    if not saved:
        if not data:
            raise ValueError("no sources")
        (FOLDER / "manifest.json").write_text(
            json.dumps({"files": data, "skipped": missed}, indent=2) + "\n"
        )
    print(dict(counts), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true")
    prepare(p.parse_args().fetch)
