"""Register multi-speaker discussions and complete published exchanges, without answer inspection."""

import argparse
import re
from collections import Counter
from itertools import pairwise

from scripts.public_eval import cross_inputs as two
from scripts.public_eval import (
    cross_pdf,
    cross_visits,
    cross_wire,
    exchange_pdf,
    owner_inputs,
    owner_pdf,
    owner_visits,
)
from scripts.public_eval import exchange_inputs as one
from scripts.public_eval import exchange_visits as visits
from scripts.public_eval import link_pdf as pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

SAMPLE = PUBLIC / "link-sample.json"
DISCUSSIONS = PUBLIC / "link-discussions.json"
HOME = pdf.HOME
DATA = HOME / "link.json"
QUESTION = "这几轮发言提到哪些做法和影响？用一句话说明谁采取了什么措施、意图或结果是什么。保留仍未确定的部分，只写发言能支持的联系。"
METHOD = re.compile(
    "推[动動進进]|[开開][拓发發]|[实實]施|采用|採用|透[过過]|通[过過]|方面|利用|布局|投入|[优優]化|建立|建[设設]|合作|措施|[计計][划畫]|打算|[实實][现現]|加[大强強]|[为為]了|开展|[拟擬]|支持|[促引][進进]|[采採][购購]|投入|[试試][行用]|[选選][擇择]|[实實][践踐]|拓展|途[径徑]|一起|先做|有[效利]|[带帶][动動]|逐[步渐漸]"
)
OUTCOME = re.compile(
    r"因[为為]|原因|所以|理由|目的|成果|效益|效果|意[图圖]|目[标標]|以便|带来|提高|[产產]生|增加|提升|增[长長]|[减減]少|有利|改善|[应應][对對]|[变變]化|支持|[达達]到|形成|保障|[预預][计計]|降低|希望|[導导]致|[结結]果|实现|影[響响]|效率|[优優][势勢]|成[长長]|[维維]持|解[決决]|有助|[弥彌][补補]|促[進进]"
)
SALT = "link-briefing/"


def priority(item, group):
    location, t = item
    material = "".join(v for _, v in t)
    answers = [text for who, text in t if who != "提问方"]
    signal = sum(bool(METHOD.search(x) or OUTCOME.search(x)) for x in answers)
    return (
        signal < 2,
        not (METHOD.search(material) and OUTCOME.search(material)),
        len(set(q for q, _ in t)) < 3,
        not owner_inputs.ACTOR.search(material),
        bool(re.search(r"\d", material)),
        one.key(SALT + group + str(location)),
    )


def pick(seen, kind, group, options):
    rows = []
    used = set()
    for loc, t in sorted(options, key=lambda v: priority(v, group)):
        if len(rows) == (1 if kind == "briefing" else 3):
            break
        turns = set(range(loc[0], loc[1] + 1)) if kind == "discussion" else set()
        if used & turns:
            continue
        text = "".join(v for _, v in t)
        if not (128 <= len(text) <= 522 and len(re.findall("[一-鿿]", text)) >= len(text) * 0.50):
            continue
        if any(not re.fullmatch("(发言人[A-Z]|提问方|答复方)", w) or not one.safe(s) for w, s in t):
            continue
        # Numbered questions are sometimes split at the decimal point by the
        # PDF converter. Reject orphan question markers inside a reply.
        if any(w == "答复方" and re.search(r"请问|问题[一二三四五六0-9]|[?？]$", s) for w, s in t):
            continue
        material = "".join(v for w, v in t if w != "提问方")
        if not (METHOD.search(material) or OUTCOME.search(material) or one.CAUSE.search(material)):
            continue
        grams = one.grams(one.norm(text))
        if seen.present(grams):
            continue
        seen.add(grams)
        used.update(turns)
        info = [
            len(set(k for k, _ in t)),
            not bool(re.search(r"\d", text)),
            bool(one.CAUSE.search(text)),
            len(set(owner_inputs.ACTOR.findall(text))) >= 2,
        ]
        rows.append([one.key(SALT + group + str(loc) + text), kind, group, loc, info, t])
    return rows


def discussions(seen, loss):
    ids = load(DISCUSSIONS)
    known = (
        {r[0] for r in load(visits.RECORD)["records"]}
        | {r[0] for _, r in load(cross_visits.VISITS)["sessions"]}
        | {r[0] for _, r, _ in load(owner_visits.OUT)["sessions"]}
        | {h for _, h, _ in visits.paths()}
    )
    require(
        ids["revision"] == visits.REV
        and len(ids["blobs"]) == len(set(ids["blobs"])) == 10
        and not known.intersection(ids["blobs"]),
        "previous or repeated meeting",
    )
    catalogue = {}
    for line in visits.git("ls-tree", "-r", "-l", "-z", visits.REV).decode().split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, kind, oid, size = meta.split()
        if (
            mode == "100644"
            and kind == "blob"
            and int(size) < 440000
            and re.fullmatch(r"20\d\d-\d\d-\d\d-[^/]+\.md", path)
        ):
            catalogue[oid] = path[:10]
    for oid in ids["blobs"]:
        require(oid in catalogue, "unknown discussion")
        content = visits.text(oid)
        headers = list(visits.HEADER.finditer(content))
        labels = list(dict.fromkeys(m[1].strip() for m in headers))
        candidates = set()
        for i, m in enumerate(headers):
            s = content[m.end() : headers[i + 1].start() if i + 1 < len(headers) else len(content)]
            name = m[1].strip()
            if (
                len(name) > 1
                and labels.index(name) < 26
                and owner_visits.CORPORATE.search(s)
                and not re.search("採訪|受訪|記者|媒體採編|本台", s)
            ):
                candidates.add("发言人" + chr(65 + labels.index(name)))
        record = [oid, catalogue[oid], len(headers), len(labels), one.key(content)]
        windows = list(owner_visits.options(record, candidates))
        windows = [
            (loc, t)
            for loc, t in windows
            if len(set(x for x, _ in t)) >= 2 and all(a != b for a, b in pairwise(x for x, _ in t))
        ]
        choices = pick(seen, "discussion", one.key(oid), windows)
        if not choices:
            loss["discussion_no_window"] += 1
        yield from choices


def history():
    seen = two.Similar()
    groups = set()
    for sample in (
        two.previous("dev"),
        two.previous("test"),
        cross_wire.source("cross"),
        load(owner_inputs.DATA),
    ):
        for r in sample:
            seen.add(one.grams(one.norm("".join(v for _, v in r[-1]))))
            groups.add(r[2])
    return seen, groups


def briefing_rows(seen, loss):
    codes, names, prior, files, previous = one.historical()
    for v in previous:
        seen.add(one.grams(v))
    for reader in (exchange_pdf._reader, cross_pdf.reader(), owner_pdf.reader()):
        for url, h in reader.archive().items():
            if not route_digest(h):
                continue
            files.add(h)
            meta, _ = reader.pdf_options(url, h)
            if isinstance(meta, tuple):
                codes.add(meta[0])
                names.add(meta[1])
    source = pdf.reader()
    for url, h in sorted(source.archive().items(), key=lambda x: one.key(SALT + x[0])):
        if not route_digest(h):
            loss["unavailable"] += 1
            continue
        if h in files:
            loss["duplicate"] += 1
            continue
        files.add(h)
        meta, _ = source.pdf_options(url, h)
        if isinstance(meta, str):
            loss[meta] += 1
            continue
        code, name, _ = meta
        if code in codes or name in names or code in prior or (len(name) >= 4 and name in prior):
            loss["previous"] += 1
            continue
        codes.add(code)
        names.add(name)
        a, b = [load(pdf.REFERENCE / (h + s)) for s in (".json", "-pypdf.json")]
        if not b or source.header(b[0], source.identity(url)[0]) != meta:
            loss["header"] += 1
            continue
        options = list(one.blocks(a, b))
        kept = pick(seen, "briefing", one.key(h), options)
        if not kept:
            loss["no_eligible_pair"] += 1
        yield from kept


def route_digest(x):
    return bool(re.fullmatch("[0-9a-f]{64}", x))


def build(only=False):
    seen, old = history()
    loss = Counter()
    discussion = list(discussions(seen, loss))
    if only:
        print(two.facts(discussion), dict(loss))
        return
    items = discussion + list(briefing_rows(seen, loss))
    require(not old.intersection({r[2] for r in items}), "seen group")
    items.sort(key=lambda r: one.key("order/link/" + r[0]))
    stats = {k: two.facts([r for r in items if r[1] == k]) for k in ("discussion", "briefing")}
    report = {
        "sources": stats,
        "n": len(items),
        "groups": len({r[2] for r in items}),
        "losses": dict(loss),
        "archive": sha(canonical(pdf.reader().archive())),
        "discussions": sha(DISCUSSIONS.read_bytes()),
        "input": sha(canonical(items)),
    }
    require(len(items) == len({r[0] for r in items}), "duplicate window")
    if not DATA.exists():
        with DATA.open("xb") as out:
            out.write(canonical(items))
    require(sha(DATA.read_bytes()) == report["input"], "do not replace sealed sample")
    save(SAMPLE, report)
    print(report)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--discussions", action="store_true")
    build(p.parse_args().discussions)
