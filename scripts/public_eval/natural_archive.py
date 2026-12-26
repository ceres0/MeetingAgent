"""Pin new OpenDev meetings without selecting on any labels or inspecting discussion."""

import argparse
import json
import re

import httpx

from scripts.public_eval.collect import DOWNLOADS, OPENDEV, Archive

TEAMS = (
    "cinder",
    "networking",
    "horizon",
    "octavia",
    "swift",
    "keystone",
    "ironic",
    "kolla",
    "nova",
    "manila",
)
YEAR = 2024


def collect():
    rows = []
    inventory = {}
    with httpx.Client(
        trust_env=False,
        timeout=45,
        headers={"User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial text research)"},
    ) as client:
        archive = Archive(DOWNLOADS, client)
        for team in TEAMS:
            base = f"{OPENDEV}{team}/{YEAR}/"
            page = archive.get("outofsample", team + ".html", base, pause=2.2)
            names = sorted(
                set(
                    re.findall(
                        rf'href="({team}\.{YEAR}-\d\d-\d\d-\d\d\.\d\d\.log\.txt)"', page or ""
                    )
                )
            )
            inventory[team] = 0
            for month in range(1, 13):
                for name in [n for n in names if n.startswith(f"{team}.{YEAR}-{month:02}-")]:
                    if archive.get("outofsample", name, base + name, pause=2.2) is None:
                        continue
                    rows.append(archive.records[name])
                    inventory[team] += 1
                    break
            print(team, inventory[team], flush=True)
    keys = {(row["path"].split(".")[0], row["path"].split(".")[1][:7]) for row in rows}
    if len(keys) != len(rows) or len({c["sha256"] for c in rows}) != len(rows):
        raise ValueError("expected a unique meeting per month")
    return {"year": YEAR, "teams": inventory, "files": rows}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true", required=True)
    p.parse_args()
    result = collect()
    with (DOWNLOADS / "outofsample.json").open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print(len(result["files"]))
