"""Identify unseen working sessions by immutable Git blob before any service run."""

import re
from collections import Counter
from itertools import pairwise

from scripts.public_eval import claim_cases, cross_visits, link_inputs, owner_visits
from scripts.public_eval import exchange_inputs as early
from scripts.public_eval import exchange_visits as archive
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PATH = PUBLIC / "clause-workshops.json"
LIMITS = {"consultation": 24, "monthly": 12, "project": 24}
TOPIC = re.compile(
    "共通性|研議|規劃|研商|社會創新|平台|提案|專案|系統|籌備|設計|企業|社創|工作|產業|協調會|黑客松"
)
EXCLUDE = re.compile(
    "採訪|訪談|專訪|受訪|電視|記者|演講|訪問|媒體|雜誌|記錄稿|直播|學校|分享|致詞|演說|廣播|參選|議員|政黨|座談|來訪|拜會|拜訪|會議|專欄|講座|宣講|復盤稿"
)
FILTER = re.compile(
    r"^\s*[\[\(（]|(?:會議記錄|議程|網頁連結|手機|住址|聯絡人|身分証|行動電話|會中休息)|\b(?:[0-9][\s.+-]?){7}"
)
SESSION = re.compile(r"20\d\d-\d\d-\d\d-[^/]+\.md")


def excluded():
    old = (
        {r[0] for r in load(archive.RECORD)["records"]}
        | {r[0] for _, r in load(cross_visits.VISITS)["sessions"]}
        | {r[0] for _, r, _ in load(owner_visits.OUT)["sessions"]}
        | set(load(link_inputs.DISCUSSIONS)["blobs"])
        | {k for _, k, _ in archive.paths()}
    )
    require(len(old) == 611, "historical roster changed")
    # The project also used sources for earlier single-sentence tests.
    old.update(h for _, h, _ in claim_cases.unseen())
    return old


def group(name):
    if EXCLUDE.search(name) or claim_cases.EXTRA.search(name) or not SESSION.fullmatch(name):
        return None
    if "社創中心" in name and "Office-Hour" in name:
        return "consultation"
    if "開放政府" in name and "月會" in name:
        return "monthly"
    if TOPIC.search(name):
        return "project"
    return None


def discover():
    old = excluded()
    candidates = []
    for v in archive.git("ls-tree", "-r", "-l", "-z", archive.REV).decode().split("\0"):
        if not v:
            continue
        meta, path = v.split("\t", 1)
        mode, typ, oid, length = meta.split()
        kind = group(path)
        if (
            not kind
            or oid in old
            or mode != "100644"
            or typ != "blob"
            or not 600 <= int(length) <= 450000
        ):
            continue
        old.add(oid)
        topic = (
            re.sub(r"第[一二三四五六七八九十]+次|[0-9]+|[\W-]", "", path[11:-3])
            if kind == "project"
            else kind
        )
        candidates.append([kind, oid, path[:10], sha(topic.encode())])
    return dict(revision=archive.REV, files=sorted(candidates))


def possibilities(oid, day):
    material = archive.text(oid)
    labels = list(archive.HEADER.finditer(material))
    names = {m[1].strip() for m in labels}
    if (
        len(labels) < 12
        or len(names) < 2
        or len(re.findall("[一-鿿]", material)) < len(material) * 0.38
    ):
        return
    turns = list(archive.exchanges([oid, day, len(labels), len(names), archive.key(material)]))
    for i in range(len(turns)):
        for width in range(8, 4, -1):
            block = turns[i : i + width]
            if len(block) != width or not all(
                early.safe(s) and not FILTER.search(s) and re.fullmatch("发言人[A-Z]", a)
                for a, s in block
            ):
                continue
            who = [a for a, _ in block]
            text = "".join(v for _, v in block)
            if (
                not 132 <= len(text) <= 635
                or any(a == b for a, b in pairwise(who))
                or len(set(who)) == len(who)
                or not early.RELATION.search(text)
                or sum(len(s) >= 14 for _, s in block) < 3
                or sum(bool(early.BUSINESS.search(s)) for _, s in block) < 2
            ):
                continue
            yield [i + 1, i + width], block


if __name__ == "__main__":
    result = discover()
    save(PATH, result)
    print("fresh archive", Counter(r[0] for r in result["files"]))
