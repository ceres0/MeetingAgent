"""A new title roster. Only visit metadata and counts leave the source archive."""

import re
from collections import Counter, defaultdict
from datetime import date

from scripts.public_eval import exchange_visits as old
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

TITLES = {
    "team": [
        "新加坡代表處及Garena",
        "聲評坊",
        "優時間銀行",
        "沃草",
        "Home心平台",
        "挑品",
        "鳴醫",
        "新光人壽",
        "台哥大",
        "國際影音串流平台",
        "邦易聽股份有限公司",
        "旭聯資安",
        "資策會-AIGO-團隊",
        "國土智慧巡守隊",
        "Bu-Zhi-DAO-團隊",
        "燃點公民平台",
        "AP-Buster-團隊",
        "新點子實驗場",
        "HITCON-團隊",
        "喜馬拉雅計畫團隊",
        "JL金馬團隊",
        "搶救水寶寶",
    ],
    "trade": [
        "軟體協會|資訊軟體協會",
        "TiEA|電商協會|電子商務協會|電子商務產業發展協會",
        "遊戲振興會|遊戲產業振興會",
        "電信產業發展協會",
        "無店面零售商業同業公會",
        "電電公會",
        "台北市電腦公會|台北市電腦商業同業公會",
        "通訊學會",
        "雲端物聯網產業",
        "金融科技協會",
        "創投公會",
        "資訊經理人協會",
        "資訊安全協會",
        "數位健康產業發展協會",
        "亞太行銷數位轉型聯盟協會",
        "加油站商業同業公會",
        "中華智慧運輸協會",
        "商研院",
        "台北市創業者共創平台",
        "臺灣產學策進會|台灣產學策進會",
        "世界台灣商會聯合總會",
        "WITSA-來訪",
    ],
}
VISITS = PUBLIC / "cross-visits.json"


def select():
    unavailable = {oid for _, oid, _ in old.paths()} | {v[0] for v in old.archive()}
    observed = set()
    counts = Counter()
    options = defaultdict(list)
    for row in old.git("ls-tree", "-r", "-l", "-z", old.REV).decode().split("\0"):
        if not row:
            continue
        head, path = row.split("\t", 1)
        mode, kind, oid, size = head.split()
        if (
            old.BANNED.search(path)
            or not re.fullmatch(r"20\d\d-\d\d-\d\d-[^/]+\.md", path)
            or any(v.casefold() in path.casefold() for v in old.IDENTITIES)
        ):
            continue
        matches = [
            (domain, k)
            for domain, names in TITLES.items()
            for k, pattern in enumerate(names)
            if re.search(pattern, path)
        ]
        if not matches:
            continue
        require(
            len(matches) == 1
            and kind == "blob"
            and mode == "100644"
            and int(size) < 400000
            and oid not in unavailable,
            "unregistered file or reused meeting",
        )
        unavailable.add(oid)
        label = matches[0]
        observed.add(label)
        counts["listed"] += 1
        stamp = date.fromisoformat(path[:10])
        value = old.text(oid)
        speakers = [m[1].strip() for m in old.HEADER.finditer(value)]
        if (
            len(speakers) < 26
            or len(set(speakers)) < 2
            or len(re.findall("[一-鿿]", value)) < len(value) * 0.38
        ):
            counts["format"] += 1
            continue
        options[label].append(
            [oid, stamp.isoformat(), len(speakers), len(set(speakers)), old.key(value)]
        )
    require(len(observed) == sum(map(len, TITLES.values())), "missing heading")
    result = []
    for (domain, _), choices in sorted(options.items()):
        chosen = min(choices, key=lambda r: old.key("cross/" + r[0]))
        counts[domain] += 1
        counts["repeated"] += len(choices) - 1
        result.append([domain, chosen])
    return {"revision": old.REV, "counts": dict(counts), "sessions": result}


def verified():
    data = load(VISITS)
    require(data == select(), "visit roster changed")
    return data["sessions"]


if __name__ == "__main__":
    data = select()
    if VISITS.exists():
        require(data == load(VISITS), "preserve roster")
    else:
        save(VISITS, data)
    print(data["counts"])
