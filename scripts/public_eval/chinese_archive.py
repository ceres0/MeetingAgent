"""Pin official public press questions by publication month; exclude duplicate mobile text."""

import argparse
import json
import re

import httpx

from scripts.public_eval.collect import DOWNLOADS, Archive

BASE = "https://www.stats.gov.cn/sj/sjjd/"
TITLE = re.compile(r"国家统计局(?:新闻发言人|局长|副局长)就[^<>]{2,40}国民经济运行情况答记者问$")
ARTICLES = re.compile(
    r"""href=["']\./(\d{6}/t\d{8}_\d+\.html)["'][^>]*?title=["']([^"']+)["']""", re.I
)


def collect():
    entries = {}
    with httpx.Client(
        trust_env=False,
        timeout=60,
        headers={"User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial public text research)"},
    ) as client:
        cache = Archive(DOWNLOADS, client)
        for i in range(40):
            file = f"index_{i}.html" if i else "index.html"
            page = cache.get("stats", file, BASE + (file if i else ""), pause=2.2)
            if not page:
                break
            dates = set()
            for url, headline in ARTICLES.findall(page):
                year = int(url[:4])
                dates.add(year)
                if 2023 <= year <= 2026 and TITLE.fullmatch(headline.strip()):
                    entries[url] = True
            if not dates:
                raise ValueError("unexpected index markup")
            if i % 5 == 0:
                print(i, min(dates), len(entries), flush=True)
            if min(dates) < 2023:
                break
        files = []
        for item in sorted(entries):
            name = item.split("/")[-1]
            if cache.get("stats", name, BASE + item, pause=2.2):
                files.append(cache.records[name])
        return files


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true", required=True)
    p.parse_args()
    result = collect()
    with (DOWNLOADS / "stats-series.json").open("x") as f:
        json.dump({"files": result}, f, indent=2)
    print(len(result))
