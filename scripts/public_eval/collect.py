"""Cache only public meeting documents, at a conservative rate. Never execute their contents."""

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "data/local/studio-real-20261226"
DOWNLOADS = HOME / "downloads"
MOT = "https://www.mot.gov.cn/xinwen/xinwenfabuhui/"
OPENDEV = "https://meetings.opendev.org/meetings/"
TEAMS = ("tc", "cinder", "glance", "ironic", "nova", "networking", "manila", "kolla")
YEAR = 2025
QMSUM_REVISION = "83d7768c1f2b4dfeb091385d3dc7e239b8e5bb7e"
BANK_REVISION = "5b4fb6f67f490be93e249d70b732780932d19fe3"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Archive:
    def __init__(self, root, client):
        self.root, self.client = root, client
        self.records = {}
        self.last = 0.0

    def get(self, folder, name, url, *, pause):
        target = self.root / folder / name
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not target.exists():
            for attempt in range(4):
                time.sleep(max(0, pause * (2**attempt) - (time.monotonic() - self.last)))
                try:
                    r = self.client.get(url)
                    if r.status_code not in {502, 503, 504}:
                        break
                except httpx.TransportError:
                    if attempt == 3:
                        raise
                finally:
                    self.last = time.monotonic()
            if r.status_code == 404:
                print("No public file:", folder, name, flush=True)
                return None
            r.raise_for_status()
            if not 20 <= len(r.content) <= 2_000_000 or b"\x00" in r.content:
                raise ValueError(f"Unexpected response size: {name}")
            r.content.decode("utf-8")
            with target.open("xb") as dest:
                dest.write(r.content)
        self.records[name] = {"path": folder + "/" + name, "url": url, "sha256": sha(target)}
        return target.read_text(encoding="utf-8")

    def meeting_logs(self):
        for team in TEAMS:
            base = f"{OPENDEV}{team}/{YEAR}/"
            index = self.get("opendev", f"{team}-{YEAR}.html", base, pause=2.2)
            if not index:
                continue
            files = sorted(
                set(re.findall(rf'href="({team}\.{YEAR}-\d\d-\d\d-\d\d\.\d\d\.log\.txt)"', index))
            )
            # Deterministic monthly sampling, no selection on presence of an outcome.
            selected = [
                f
                for month in range(1, 13)
                for f in [file for file in files if f".{YEAR}-{month:02d}-" in file][:2]
            ]
            print(team, len(files), len(selected), flush=True)
            for f in selected:
                self.get("opendev", f, base + f, pause=2.2)

    def briefings(self):
        urls = {}
        for index in range(3):
            name = f"index_{index}.html" if index else "index.html"
            page = self.get("mot", name, MOT + (name if index else ""), pause=2.0)
            if not page:
                continue
            # Exclude syndicated links to unrelated sites and non-transcript content.
            for file in re.findall(r'href="\./(20\d{4}/t20\d{6}_\d+\.html)"', page):
                urls[file.rsplit("/", 1)[-1]] = MOT + file
        print("Official local pages", len(urls), flush=True)
        for name, url in sorted(urls.items()):
            self.get("mot", name, url, pause=2.0)

    def extra_minutes(self):
        # Published group teleconferences found through the W3C index and search.
        for day in [
            "2025/01/29",
            "2025/03/12",
            "2025/04/03",
            "2025/04/23",
            "2025/05/15",
            "2025/07/09",
            "2025/07/16",
            "2025/09/12",
            "2025/10/01",
            "2025/11/12",
            "2026/02/18",
            "2026/03/11",
            "2026/06/17",
            "2026/07/09",
            "2026/07/22",
            "2026/10/14",
            "2026/10/29",
            "2026/10/30",
        ]:
            name = day.replace("/", "-") + ".html"
            self.get("w3c", name, f"https://www.w3.org/{day}-css-minutes.html", pause=2.2)

    def debian_logs(self):
        for team in ("debconf-team", "debconf-video", "debian-publicity", "debian-ctte"):
            for year in (2024, 2025):
                base = f"https://meetbot.debian.net/{team}/{year}/"
                page = self.get("debian", f"{team}-{year}.html", base, pause=2.0)
                if not page:
                    continue
                names = sorted(
                    set(
                        re.findall(rf'href="({team}\.{year}-\d\d-\d\d-\d\d\.\d\d\.log\.txt)"', page)
                    )
                )
                selected = [
                    f
                    for i in range(1, 13)
                    for f in [n for n in names if f".{year}-{i:02d}-" in n][:2]
                ]
                print(team, year, len(selected), flush=True)
                for f in selected:
                    self.get("debian", f, base + f, pause=2.0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=["opendev", "mot", "w3c", "debian"])
    options = parser.parse_args()
    DOWNLOADS.mkdir(parents=True, exist_ok=True, mode=0o700)
    with httpx.Client(
        timeout=30,
        trust_env=False,
        follow_redirects=False,
        headers={"User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial local research)"},
    ) as client:
        archive = Archive(DOWNLOADS, client)
        if options.source == "mot":
            archive.briefings()
        elif options.source == "w3c":
            archive.extra_minutes()
        elif options.source == "debian":
            archive.debian_logs()
        else:
            archive.meeting_logs()
    manifest = DOWNLOADS / f"{options.source}-files.json"
    manifest.write_text(
        json.dumps(archive.records, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print("cached", len(archive.records))


if __name__ == "__main__":
    main()
