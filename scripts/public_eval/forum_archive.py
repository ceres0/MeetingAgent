"""Five fixed public forum documents. Source downloads are explicit and limited to original URLs."""

import argparse
import json
import re

import httpx

from scripts.public_eval.field_archive import HOME, PUBLIC
from scripts.public_eval.word_archive import cached, retrieve

BASE = HOME / "forum"
FILES = PUBLIC / "forum-files.json"


def entries():
    rows = json.loads(FILES.read_text(encoding="utf-8"))
    if len(rows) != 5:
        raise ValueError("unexpected number of sources")
    for i, item in enumerate(rows):
        domain = "www.education.gov.au" if i == 4 else "www.dewr.gov.au"
        if (
            item["id"] != f"forum-{i}"
            or not re.fullmatch(
                "https://" + re.escape(domain) + r"/download/\d+/[a-z0-9-]+/\d+/[a-z0-9-]+/docx",
                item["url"],
            )
            or not re.fullmatch(
                "https://" + re.escape(domain) + r"/[a-z0-9-]+/resources/[a-z0-9-]+", item["source"]
            )
            or not 10000 < item["bytes"] < 220000
            or not re.fullmatch(r"[a-f0-9]{64}", item["sha256"])
            or item["split"] != ["dev", "review", "dev", "review", "contrast"][i]
            or len(item["spans"]) != [13, 18, 45, 22, 0][i]
        ):
            raise ValueError("invalid source manifest")
        prev = 0
        for first, last in item["spans"]:
            if not prev < first < last <= 200:
                raise ValueError("invalid reference range")
            prev = last
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    rows = entries()
    if args.fetch:
        BASE.mkdir(mode=0o700, exist_ok=True, parents=True)
        with httpx.Client(
            timeout=40,
            trust_env=False,
            follow_redirects=False,
            headers={"User-Agent": "MeetingStudioEvaluation/1.0 non-commercial research"},
        ) as client:
            for entry in rows:
                path = BASE / (entry["id"] + ".docx")
                if not path.exists():
                    retrieve(client, entry, path)
    print(len(rows), "files", sum(len(cached(e, base=BASE)) for e in rows), "verified bytes")


if __name__ == "__main__":
    main()
