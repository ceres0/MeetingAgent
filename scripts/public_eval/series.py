"""Capture a single team's public text-only meeting series for longitudinal replay."""

import argparse
import json
import re
from collections import Counter

import httpx

from scripts.public_eval.collect import DOWNLOADS, Archive, sha
from scripts.public_eval.sources import DATA, chat_record

TEAMS = ("debconf-video", "debconf-team")
FOLDER = "series"
YEARS = {2022: "train", 2023: "train", 2024: "dev", 2025: "test"}


def records(split):
    for year, which in YEARS.items():
        if which == split:
            for file in sorted((DATA / FOLDER).glob(f"debconf-*.{year}-*.log.txt")):
                yield chat_record(file, "debian", file.name.split(".")[0], split)


def collect(team):
    results = []
    seen = Counter()
    with httpx.Client(
        timeout=45,
        trust_env=False,
        headers={"User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial text research)"},
    ) as client:
        archive = Archive(DOWNLOADS, client)
        for year in YEARS:
            base = f"https://meetbot.debian.net/{team}/{year}/"
            index = DOWNLOADS / "debian" / f"{team}-{year}.html"
            page = (
                index.read_text()
                if index.exists()
                else archive.get(FOLDER, f"{team}-{year}.html", base, pause=2.2)
            )
            if not page:
                continue
            names = sorted(
                set(re.findall(rf'href="({team}\.{year}-\d\d-\d\d-\d\d\.\d\d\.log\.txt)"', page))
            )
            print(year, len(names), flush=True)
            if len(names) > 100:
                raise ValueError("unexpected archive volume")
            for file in names:
                target = DOWNLOADS / FOLDER / file
                original = DOWNLOADS / "debian" / file
                if original.exists():
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    if not target.exists():
                        target.write_bytes(original.read_bytes())
                    if sha(target) != sha(original):
                        raise ValueError("archive mismatch")
                    seen["overlap"] += 1
                else:
                    seen["extra"] += 1
                data = archive.get(FOLDER, file, base + file, pause=2.2)
                if not data:
                    raise ValueError("listed document unavailable")
                results.append(archive.records[file])
    return {"team": team, "counts": dict(seen), "files": results}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true", required=True)
    p.add_argument("--team", choices=TEAMS, default=TEAMS[0])
    args = p.parse_args()
    output = collect(args.team)
    with (DOWNLOADS / ("series.json" if args.team == TEAMS[0] else "series-team.json")).open(
        "x"
    ) as f:
        json.dump(output, f, indent=2)
        f.write("\n")
    print(output["counts"])
