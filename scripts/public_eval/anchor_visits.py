"""Additional original exchanges. Exclude all visits even screened for earlier studies."""

import re
from collections import Counter

from scripts.public_eval import clause_workshops as catalog
from scripts.public_eval import cross_visits, owner_visits
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "anchor-visits.json"
TOPIC = re.compile(
    r"協會|企業|公司|資訊|產業|經濟|電信|科技|數位|軟體|開源|創新|籌備團隊|工作團隊|平台團隊|執行團隊|貿易|經貿|公會"
)
CONTACT = re.compile("會談|交流|來訪|拜會|會見|座談|拜訪|籌備|訪問團|討論|提案|訪視|聯繫|工作會議")
SKIP = re.compile(
    "學校|學生|大學|媒體|訪談|採訪|專訪|演講|報紙|節目|廣播|新聞|週刊|周刊|報社|訪問稿|書面|月會|研討會|選舉|協作會議|委員會|記者|諮詢|國中|高中|參選"
)


def discover():
    a = catalog.archive
    old = catalog.excluded() | {r[1] for r in load(catalog.PATH)["files"]}
    titles = [pat for pool in cross_visits.TITLES.values() for pat in pool]
    result = []
    lost = Counter()
    for line in a.git("ls-tree", "-r", "-l", "-z", a.REV).decode().split("\0"):
        if not line:
            continue
        meta, name = line.split("\t", 1)
        mode, typ, oid, length = meta.split()
        if (
            mode != "100644"
            or typ != "blob"
            or not catalog.SESSION.fullmatch(name)
            or not TOPIC.search(name)
            or not CONTACT.search(name)
            or SKIP.search(name)
        ):
            continue
        if (
            oid in old
            or any(k.casefold() in name.casefold() for k in a.IDENTITIES)
            or any(re.search(p, name) for p in titles)
            or (
                (owner_visits.ROUNDS.search(name) or a.TALK.search(name))
                and not a.BANNED.search(name)
                and not owner_visits.OTHER.search(name)
            )
        ):
            lost["already_screened"] += 1
            continue
        if not 1500 <= int(length) <= 450000:
            lost["length"] += 1
            continue
        old.add(oid)
        topic = re.sub(r"第[一二三四五六七八九十]+次|\d+|[\W-]", "", name[11:-3])
        result.append([oid, name[:10], sha(topic.encode())])
    return dict(revision=a.REV, records=sorted(result), loss=dict(lost))


if __name__ == "__main__":
    data = discover()
    save(OUT, data)
    require(data == load(OUT), "source ledger mismatch")
    print(len(data["records"]), data["loss"])
