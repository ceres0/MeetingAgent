"""Text-only public MEE monthly press transcripts for a separate transfer check."""

import argparse
import json
import re

import httpx

from scripts.public_eval.collect import DOWNLOADS, Archive

BASE = "https://www.mee.gov.cn/ywdt/xwfb/"
ENTRY = re.compile(r'href="\./(\d{6}/t\d{8}_\d+\.shtml)"[^>]*>([^<]*)</a>')


def collect():
    entries = set()
    with httpx.Client(
        trust_env=False,
        timeout=45,
        headers={"User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial public text research)"},
    ) as client:
        cache = Archive(DOWNLOADS, client)
        for i in range(55):
            name = f"index_{i}.shtml" if i else "index.shtml"
            page = cache.get("environment", name, BASE + (name if i else ""), pause=2.2)
            if not page:
                break
            years = []
            for path, title in ENTRY.findall(page):
                year = int(path[:4])
                years.append(year)
                if 2024 <= year <= 2026 and re.search(
                    r"月(?:份)?例行新闻发布会(?:全[文程]|答问)?实录", title
                ):
                    entries.add(path)
            if not years:
                raise ValueError("unrecognized listing")
            if i % 5 == 0:
                print(i, min(years), len(entries), flush=True)
            if min(years) < 2024:
                break
        files = []
        for path in sorted(entries):
            name = path.split("/")[-1]
            if cache.get("environment", name, BASE + path, pause=2.2):
                files.append(cache.records[name])
        return files


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", required=True, action="store_true")
    p.parse_args()
    items = collect()
    with (DOWNLOADS / "environment-list.json").open("x") as f:
        json.dump({"files": items}, f, indent=2)
    print(len(items))
