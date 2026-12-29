"""Pre-screen public exchanges without displaying the speakers or their words."""

import re
from collections import Counter
from itertools import pairwise

from scripts.public_eval import cross_visits
from scripts.public_eval import exchange_inputs as checks
from scripts.public_eval import exchange_visits as source
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "owner-visits.json"
ROUNDS = re.compile("社會企業交流座談|社會創新.*(?:座談|行動)|社創.*(?:巡迴|座談|團隊)")
CORPORATE = re.compile(
    r"本公司|我們(?:的)?(?:公司|企業|創業團隊|新創|客戶|業務|產品|品牌|營業額|商業模式|創辦人|代工廠|董事長|總經理|營收|股東|投資人)|"
    r"我(?:本人)?(?:是|任職|來自|創立|成立|開了|經營|創辦|創業|負責).{0,16}(?:企業|公司|集團|創辦人|董事長|總經理|執行長|新創)"
)
SECTOR = re.compile(
    "產業|技術|用戶|平台|募資|創業|合作|事業|市[佔場]|銷售|業務|產品|服務|營收|供應鏈|成本|規劃|提案|研發"
)
OTHER = re.compile(
    "受訪|媒體|政黨|參選|雜誌|月刊|廣播|電視|週刊|周刊|日報|報社|廣編|記者|新聞|採訪|專題|議員|候選|募款餐會|第二次|第三次|第四次|聯訪|[訪專]問團"
)
ACTORS = re.compile(
    "對方|合作|規劃|建議|託|負責|主辦|夥伴|協[助作]|支持|委[派外]|公司|同意|顧客|客戶|決定|廠商|供應|主管|部門|團隊|你們|他們|請教"
)


def options(row, partners):
    turns = list(source.exchanges(row))
    for i in range(len(turns)):
        for length in (5, 4):
            block = turns[i : i + length]
            if len(block) != length or not all(checks.safe(text) for _, text in block):
                continue
            who = [v for v, _ in block]
            if len(set(who)) == length or any(x == y for x, y in pairwise(who)):
                continue
            material = "".join(t for _, t in block)
            if (
                not any(v in partners for v in who)
                or not ACTORS.search(material)
                or not SECTOR.search(material)
            ):
                continue
            if (
                sum(len(t) >= 14 for _, t in block) < 3
                or sum(bool(checks.BUSINESS.search(t)) for _, t in block) < 2
            ):
                continue
            yield [i + 1, i + length], block


def roster():
    known = {v[0] for v in load(source.RECORD)["records"]} | {
        r[0] for _, r in load(cross_visits.VISITS)["sessions"]
    }
    old = {p for _, p, _ in source.paths()} | known
    old_titles = [pat for pool in cross_visits.TITLES.values() for pat in pool]
    members = {m[1].strip() for oid in known for m in source.HEADER.finditer(source.text(oid))}
    files = []
    counts = Counter()
    for line in source.git("ls-tree", "-z", "-r", "-l", source.REV).decode().split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, kind, oid, size = meta.split()
        if not (
            (ROUNDS.search(path) or source.TALK.search(path))
            and re.fullmatch(r"20\d\d-\d\d-\d\d-[^/]+\.md", path)
            and not source.BANNED.search(path)
            and not OTHER.search(path)
        ):
            continue
        counts["titles"] += 1
        if (
            oid in old
            or any(prev.casefold() in path.casefold() for prev in source.IDENTITIES)
            or any(re.search(p, path) for p in old_titles)
        ):
            counts["previous"] += 1
            continue
        if mode != "100644" or kind != "blob" or int(size) > 450000:
            counts["size"] += 1
            continue
        old.add(oid)
        files.append((source.key("owner/" + oid), path, oid))
    selected = []
    for _, path, oid in sorted(files):
        content = source.text(oid)
        headers = list(source.HEADER.finditer(content))
        speakers = [m[1].strip() for m in headers]
        if (
            len(speakers) < 18
            or len(set(speakers)) < 2
            or len(re.findall("[一-鿿]", content)) < len(content) * 0.40
        ):
            counts["format"] += 1
            continue
        mapping = list(dict.fromkeys(speakers))
        tags = set()
        for i, m in enumerate(headers):
            v = content[
                m.end() : headers[i + 1].start() if i + 1 < len(headers) else len(content)
            ].strip()
            speaker = speakers[i]
            if speaker in members or len(speaker) < 2:
                continue
            if CORPORATE.search(v) and not re.search(r"採訪|受訪|記者|媒體採編", v):
                tags.add(speaker)
        tag_ids = sorted(
            "发言人" + chr(65 + mapping.index(s)) for s in tags if mapping.index(s) < 26
        )
        if not tag_ids:
            counts["no_affiliation"] += 1
            continue
        record = [oid, path[:10], len(headers), len(mapping), source.key(content)]
        meeting_type = "forum" if ROUNDS.search(path) else "visit"
        choices = list(options(record, tag_ids))
        if not choices:
            counts["short"] += 1
            continue
        counts[meeting_type] += 1
        members.update(tags)
        selected.append([meeting_type, record, tag_ids])
    return {"counts": dict(counts), "revision": source.REV, "sessions": selected}


if __name__ == "__main__":
    data = roster()
    save(OUT, data)
    print(data["counts"])
