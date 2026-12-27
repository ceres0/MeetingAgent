"""New historical meetings and issuers for the prompt by checker experiment."""

import argparse
import json
import re
from collections import Counter

from meeting_agent.studio.pdf_import import PdfError
from scripts.public_eval.blind_business import (
    CODE,
    FIRM,
    chosen_date,
    inventory,
    pages_for,
    selections,
)
from scripts.public_eval.blind_sample import HAN, SPEECH, candidates, key, norm
from scripts.public_eval.blind_scope import is_content
from scripts.public_eval.blind_sources import PUBLIC, WORK, grab, load, sha
from scripts.public_eval.field_archive import client, fetch

LEDGER = PUBLIC / "pair-sources.json"
PLAN = PUBLIC / "pair-selection.json"
ROSTER = WORK / "rewrite.json"


def valid(text, prior):
    matter = norm(text)
    if (
        not is_content(text)
        or len(matter) < 38
        or len(HAN.findall(text)) < 28
        or not re.search(r"[，,；。]", text)
    ):
        return False
    if re.search(
        r"主持人|會議紀錄|中華民國.{2,10}立法院|檢送.{0,110}請查照|委員會議事錄|第.{0,6}次會議議事|時間：|地點：",
        text,
    ):
        return False
    return matter[:28] not in prior and matter not in prior


def prepare(records):
    counts = Counter()
    taken = Counter()
    plan = load(PLAN)
    older = load(PUBLIC / "blind-business-files.json")
    history, old_files = inventory()
    for url, stamp in older["files"].items():
        if len(stamp) != 64:
            continue
        try:
            history += "\n" + norm("".join(pages_for(url, stamp)))
        except PdfError:
            continue
        old_files.add(stamp)
    prior = "\n".join(
        norm(row[-1])
        for name in ("pilot", "transfer", "sealed", "business")
        for row in load(WORK / (name + ".json"))
    )
    papers = {k: v for v, k in plan["committee"]}
    # Add old committee documents to the overlap comparison without exposing text.
    previous = load(PUBLIC / "blind-sources.json")["bulletins"]
    prior += "\n" + "\n".join(
        norm((WORK / "meetings" / (v + ".txt")).read_text()) for v, _, _ in previous
    )
    known = set()
    packets = []
    for area in ("committee", "issuers"):
        ledger = records[area]
        expected = set(papers) if area == "committee" else set(plan[area])
        if set(ledger) != expected:
            raise ValueError("different candidates")
        for identifier, digest in sorted(ledger.items(), key=lambda x: key("new-qa-2" + x[0])):
            counts[area + "_files"] += 1
            if not re.fullmatch("[a-f0-9]{64}", digest):
                counts[area + "_unavailable"] += 1
                continue
            if digest in old_files:
                counts[area + "_duplicate_doc"] += 1
                continue
            if area == "committee":
                if not re.fullmatch(r"114\d{4}_\d{5}", identifier):
                    raise ValueError("wrong year")
                raw = (WORK / "meetings" / (identifier + ".txt")).read_bytes()
                if sha(raw) != digest:
                    raise ValueError("document mismatch")
                body = raw.decode("utf-8-sig")
                if sum(bool(SPEECH.match(v)) for v in body.splitlines()) < 10:
                    counts["committee_not_speech"] += 1
                    continue
                lines = candidates("council", body)
            else:
                try:
                    pages = pages_for(identifier, digest)
                except PdfError:
                    counts["issuers_unreadable"] += 1
                    continue
                head = re.sub(r"\s+", "", pages[0])[:1450]
                company = FIRM.search(head)
                code = CODE.search(head)
                day = chosen_date(head)
                if (
                    not company
                    or not code
                    or not re.search("投资者关系活动记录|投资者调研记录", head)
                ):
                    counts["issuers_unverified"] += 1
                    continue
                if not day or not "2026-10-25" < day <= identifier.split("/")[-2]:
                    counts["issuers_date"] += 1
                    continue
                if code[1] in known or code[1] in history or company[0][-12:] in history:
                    counts["issuers_overlap"] += 1
                    continue
                lines = selections(pages)
            choices = sorted(lines, key=lambda row: key("phrase2" + row[1]))
            for loc, text in choices:
                if not valid(text, prior) or norm(text)[:28] in history:
                    continue
                if taken[area] >= 32:
                    counts[area + "_reserve"] += 1
                    break
                sample = key(f"{digest}:{loc}:{text}")
                which = "small" if taken[area] % 2 == 0 else "large"
                taken[area] += 1
                if area == "issuers":
                    known.add(code[1])
                packets.append([sample, area, which, digest, loc, text])
                prior += "\n" + norm(text)
                old_files.add(digest)
                counts[area + "_included"] += 1
                break
            else:
                counts[area + "_no_excerpt"] += 1
    data = json.dumps(sorted(packets), ensure_ascii=False, separators=(",", ":"))
    if ROSTER.exists() and ROSTER.read_text() != data:
        raise ValueError("keep the earlier study")
    ROSTER.write_text(data)
    return {"input": key(data), "counts": dict(counts), "n": len(packets), "files": records}


def main(download):
    files = (
        load(LEDGER)["files"]
        if LEDGER.exists()
        else {n: load(WORK / f"pair-{n}.json") for n in ("committee", "issuers")}
    )
    if download:
        with client() as c:
            for k, stamp in files["committee"].items():
                if len(stamp) == 64:
                    grab(c, k, True, stamp)
            for url, stamp in files["issuers"].items():
                if len(stamp) == 64:
                    fetch(c, "ir", url, stamp)
    info = prepare(files)
    if LEDGER.exists() and load(LEDGER) != info:
        raise ValueError("changed sample")
    LEDGER.write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
    print(info["n"], info["counts"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true")
    main(p.parse_args().fetch)
