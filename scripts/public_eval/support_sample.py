"""One intact spoken answer per new record; keep prior issuers, excerpts and duplicates out."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from meeting_agent.studio.pdf_import import PdfError
from scripts.public_eval.blind_business import (
    CODE,
    FIRM,
    chosen_date,
    inventory,
    pages_for,
    selections,
)
from scripts.public_eval.blind_sample import HAN, RISK, SKIP, SPEECH, key, norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.council_sample import grams
from scripts.public_eval.support_archive import KINDS, MANIFEST

LEDGER = PUBLIC / "support-sample.json"
ROLE = re.compile(
    r"委員|主委|部長|長|主席|代表|司長|主任|經理|先生|女士|教授|專員|專家|董事|秘書|律師|工程師"
)
PROCEDURE = re.compile(
    r"請查照|列席|報告完畢|議程|主席裁|宣讀|請.*發言|現在開會|按照議事|請上臺|詢答時間|公聽會議|通過議事錄"
)
HARD = re.compile(
    RISK.pattern + r"|\d|預期|有望|预计|拟于|持续|同比|成長|增长|減少|下降|打算|保障|视情况"
)


def speech(raw):
    lines = raw.decode("utf-8-sig").splitlines()
    if sum(bool(SPEECH.match(s)) for s in lines) < 10:
        return
    for i, line in enumerate(lines, 1):
        m = SPEECH.match(line)
        if not m or not ROLE.search(line[: m.start(1)]):
            continue
        for item in re.finditer(r"(?:^|(?<=[。？！]))([^。？！?；：]{37,134}。)", m[1]):
            yield i, item[1]


def prior(retest):
    history, stamps = inventory()
    records = [
        load(PUBLIC / "blind-business-files.json")["files"],
        load(PUBLIC / "pair-sources.json")["files"]["issuers"],
    ]
    if retest:
        records.append(load(MANIFEST)["issuer"])
    packets = [history]
    links = set()
    for files in records:
        for link, stamp in files.items():
            links.add(Path(link).stem)
            if len(stamp) != 64:
                continue
            stamps.add(stamp)
            try:
                packets.append(re.sub(r"\s+", "", "".join(pages_for(link, stamp))))
            except PdfError:
                continue
    known = [
        norm(item[-1])
        for group in ("pilot", "transfer", "sealed", "business", "rewrite", "council-raw")
        for item in load(WORK / (group + ".json"))
    ]
    if retest:
        known.extend(
            norm(v[-1])
            for stage in ("council-traced", "support")
            for v in load(WORK / (stage + ".json"))
        )
    return "\n".join(packets), stamps, links, known


def freeze(series):
    retest = series == "retest"
    start = "2026-07-01" if retest else "2026-09-01"
    ledger = PUBLIC / (series + "-sample.json")
    sources = load(PUBLIC / (series + "-archive.json"))
    history, stamps, links, known = prior(retest)
    old = norm(history) + "\n" + "\n".join(known)
    vectors = [grams(text) for text in known]
    rows = []
    counters = {}
    issuers = set()
    for kind in KINDS:
        stats = Counter()
        counters[kind] = stats
        for ident, stamp in sorted(sources[kind].items(), key=lambda v: key("proof-01" + v[0])):
            stats["candidates"] += 1
            if len(stamp) != 64:
                stats["unavailable"] += 1
                continue
            if stamp in stamps or Path(ident).stem in links:
                stats["duplicate_file"] += 1
                continue
            if stats["accepted"] >= 48:
                stats["reserve"] += 1
                continue
            stamps.add(stamp)
            if kind == "committee":
                raw = (WORK / "meetings" / (ident + ".txt")).read_bytes()
                if sha(raw) != stamp:
                    raise ValueError("changed source")
                pool = speech(raw)
            else:
                try:
                    pages = pages_for(ident, stamp)
                except PdfError:
                    stats["unreadable"] += 1
                    continue
                head = re.sub(r"\s+", "", "".join(pages[:1]))[:1450]
                code = CODE.search(head)
                company = FIRM.search(head)
                if (
                    not code
                    or not company
                    or not re.search("投资者关系活动记录|投资者调研记录", head)
                ):
                    stats["identity"] += 1
                    continue
                day = chosen_date(head)
                if not day or not start <= day <= ident.split("/")[-2]:
                    stats["unknown_date_or_outside_window"] += 1
                    continue
                if code[1] in history or code[1] in issuers or company[0][-12:] in history:
                    stats["issuer_overlap"] += 1
                    continue
                pool = selections(pages)
            wanted = stats["accepted"] % 2 == 0
            for loc, text in sorted(
                pool,
                key=lambda z, flag=wanted, seed=stamp: (
                    bool(HARD.search(z[1])) != flag,
                    key(seed + z[1]),
                ),
            ):
                if (
                    SKIP.search(text)
                    or PROCEDURE.search(text)
                    or len(HAN.findall(text)) < 25
                    or not re.search("[，,。]", text[:-1])
                ):
                    continue
                if any(
                    text.count(x) != text.count(y)
                    for x, y in [("（", "）"), ("「", "」"), ("“", "”")]
                ):
                    continue
                clean = norm(text)
                gram = grams(clean)
                if clean[:24] in old or any(
                    len(p & gram) >= 0.45 * min(len(p), len(gram)) for p in vectors if p
                ):
                    continue
                vectors.append(gram)
                old += "\n" + clean
                if kind == "issuer":
                    issuers.add(code[1])
                cue = bool(HARD.search(text))
                rows.append([key(f"proof:{stamp}:{loc}:{text}"), kind, stamp, loc, cue, text])
                stats["cue"] += int(cue)
                stats["accepted"] += 1
                break
            else:
                stats["not_intact"] += 1
        if stats["candidates"] * 2 + stats["cue"] != sum(stats.values()):
            raise ValueError("unexplained omissions")
    raw = json.dumps(sorted(rows), ensure_ascii=False, separators=(",", ":"))
    data = {"input": key(raw), "n": len(rows), "domains": counters}
    target = WORK / (series + ".json")
    if target.exists() and target.read_text() != raw or ledger.exists() and load(ledger) != data:
        raise ValueError("sample changed")
    target.write_text(raw)
    ledger.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--series", choices=["support", "retest"], default="support")
    freeze(parser.parse_args().series)
