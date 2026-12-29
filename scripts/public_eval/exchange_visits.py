"""Enterprise or product-team sessions outside the older heading sample.

Use the pinned Git blobs only. The selection ledger omits title names and
participant labels. No file from the source tree is executed.
"""

import re
from collections import Counter
from datetime import date

from scripts.public_eval.blind_sample import SKIP, key
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.heading_archive import REV, git, paths
from scripts.public_eval.semantic_runner import save

RECORD = PUBLIC / "exchange-visits.json"
IDENTITIES = [
    "臺灣金融科技股份",
    "Tickle-App",
    "Facebook-",
    "BitoEX",
    "社企流",
    "究心公益科技",
    "Juiker",
    "若水國際",
    "度度客",
    "Google-",
    "BiiLabs",
    "一元翻譯",
    "Red-Hat-數位",
    "古稀創意",
    "Expedia-",
    "卡米爾",
    "芙彤園",
    "松金公正",
    "Teemo-",
    "玖樓",
    "卡訊電子",
    "源思科技",
    "誠品",
    "ITM-",
    "桓竑智聯",
    "麥迪創科技",
    "元沛農坊",
    "害喜公司",
    "輝瑞藥廠",
    "緯創公司",
    "花旗銀行",
    "冠德建設公司",
    "奧美團隊",
    "仁舟淨塑",
    "拙八郎",
    "Authme-",
    "FYE-eco-shoes",
    "iCHEF",
    "brand-to-BRAND",
    "拾八號派對公司",
    "Gartner",
    "XRSPACE-",
    "引書店",
    "台灣永續影業",
    "鴻海公司",
    "IBM-",
    "Cisco-",
]
TALK = re.compile(r"來訪|拜會|拜訪|座談")
BANNED = re.compile(r"會議|新聞|專訪|記者|採訪|訪談|演講|分享會")
HEADER = re.compile(r"(?m)^###\s*([^\n：:]{1,75})[：:]\s*$")


def text(oid):
    return git("cat-file", "blob", oid).decode("utf-8-sig")


def discover():
    earlier = {oid for _, oid, _ in paths()}
    index = git("ls-tree", "-r", "-l", "-z", REV).decode().split("\0")
    groups = {}
    seen = set()
    counts = Counter()
    for row in index:
        if not row:
            continue
        head, path = row.split("\t", 1)
        if not (
            TALK.search(path)
            and not BANNED.search(path)
            and re.fullmatch(r"20\d\d-\d\d-\d\d-[^/]+\.md", path)
        ):
            continue
        hits = [k for k in IDENTITIES if k.casefold() in path.casefold()]
        if len(hits) != 1:
            continue
        counts["candidate"] += 1
        day = date.fromisoformat(path[:10])
        mode, kind, oid, size = head.split()
        if (
            oid in earlier
            or oid in seen
            or mode != "100644"
            or kind != "blob"
            or int(size) > 400000
        ):
            raise ValueError("unregistered duplicate or non-text blob")
        seen.add(oid)
        content = text(oid)
        speakers = [m[1] for m in HEADER.finditer(content)]
        if (
            len(speakers) < 30
            or len(set(speakers)) < 2
            or len(re.findall("[一-鿿]", content)) < 0.38 * len(content)
        ):
            counts["format"] += 1
            continue
        groups.setdefault(hits[0], []).append(
            [oid, day.isoformat(), len(speakers), len(set(speakers)), key(content)]
        )
    if set(IDENTITIES) != set(groups):
        raise ValueError("missing registered product team")
    # Use one visit per named group, only after language and format checks.
    selected = sorted(
        [min(group, key=lambda row: key("visit/" + row[0])) for group in groups.values()]
    )
    counts["selected"] = len(selected)
    counts["repeated"] = counts["candidate"] - counts["format"] - len(selected)
    return {"revision": REV, "counts": dict(counts), "records": selected}


def archive():
    info = load(RECORD)
    if info != discover():
        raise ValueError("changed visiting team ledger")
    return info["records"]


def exchanges(row):
    oid, _, _, _, stamp = row
    content = text(oid)
    if key(content) != stamp:
        raise ValueError("wrong transcription")
    labels = list(HEADER.finditer(content))
    actors = {}
    for header in labels:
        name = header[1].strip()
        if name not in actors:
            actors[name] = "发言人" + chr(65 + len(actors))
    for i, m in enumerate(labels):
        end = labels[i + 1].start() if i + 1 < len(labels) else len(content)
        value = content[m.end() : end].strip()
        for name, tag in sorted(actors.items(), key=lambda p: -len(p[0])):
            if len(name) >= 2:
                value = value.replace(name, tag)
        value = re.sub(r"\s+", " ", value)
        if (
            not value
            or len(value) > 248
            or SKIP.search(value)
            or re.search(r"(?:^| )[>#]|\[.+?\]\(|\*\*|[一-鿿]先生您好", value)
        ):
            value = ""
        yield actors[m[1].strip()], value


if __name__ == "__main__":
    data = discover()
    save(RECORD, data)
    print(data["counts"], "labelled turns", sum(r[2] for r in archive()))
