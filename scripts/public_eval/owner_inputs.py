"""Pick unmodified 4-5 turn conversations without seeing first responses."""

import re
from collections import Counter

from scripts.public_eval import cross_inputs as two
from scripts.public_eval import cross_pdf, cross_wire, exchange_pdf, owner_pdf, owner_visits
from scripts.public_eval import exchange_inputs as one
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = owner_pdf.HOME
SAMPLE = PUBLIC / "owner-sample.json"
DATA = HOME / "owner.json"
TYPES = ("visit", "forum", "record")
ACTOR = re.compile(
    r"母公司|子公司|分公司|合作方|控股|参股|收购|客户|供应商|供应链|产业链|采购|股东|管理层|合作伙伴|基金|投资方|实控人|上游|下游|委托|董事|海外公司|终端|应用于|负责|授权|[資资]源|[產产]業|[計计][畫划劃]|[負负][責责]|[雙双]方|[顧顾]問|[組组][織织]|用[戶户]|客[戶户]|[廠厂]商|供[應应]商|[建提][議议]|[採采][購购]|委[託托]|[協协]助|[團团][隊队]|平台|[聯联][繫系]|[歸归]屬|他[們们]"
)
MOVE = re.compile(
    "希望|考[虑慮]|[願愿]意|可能|建[議议]|如何|想要|[預预][計计]|是否|由|负责|參與|[開开]始|承[諾诺]|[確确][認认]|合作|[協协]同|[計计][畫划劃]|如果|假如|[條条]件|尚未|若"
)
SALT = "ownership-source/"


def score(entry, round_no, group):
    pos, t = entry
    whole = "".join(v for _, v in t)
    actor = len(set(ACTOR.findall(whole)))
    return (
        actor < 2,
        not MOVE.search(whole),
        len(set(w for w, _ in t)) < 3,
        bool(re.search(r"\d", whole)),
        -min(actor, 5),
        -len(t),
        one.key(str(round_no) + group + str(pos)),
    )


def choose(seen, kind, group, options):
    result = []
    visited = set()
    for round_no in range(1 if kind == "record" else 2):
        for place, t in sorted(options, key=lambda e, n=round_no: score(e, n, group)):
            index = set(range(place[0], place[1] + 1)) if kind != "record" else set()
            if index & visited:
                continue
            text = "".join(v for _, v in t)
            if not (
                118 <= len(text) <= 505 and len(re.findall("[一-鿿]", text)) >= len(text) * 0.48
            ):
                continue
            if not ACTOR.search(text) or not MOVE.search(text):
                continue
            if any(not re.fullmatch(r"(?:发言人[A-Z]|答复方|提问方)", w) for w, _ in t):
                continue
            pieces = one.grams(one.norm(text))
            if seen.present(pieces):
                continue
            seen.add(pieces)
            visited.update(index)
            flags = [
                len(set(w for w, _ in t)),
                not bool(re.search(r"\d", text)),
                bool(one.CAUSE.search(text)),
                len(set(ACTOR.findall(text))) >= 2,
            ]
            result.append([one.key(SALT + str(place) + group + text), kind, group, place, flags, t])
            break
    return result


def firms(seen, loss):
    codes, names, history, used, previous = one.historical()
    for v in previous:
        seen.add(one.grams(v))
    for read in (exchange_pdf._reader, cross_pdf.reader()):
        for url, h in read.archive().items():
            if len(h) != 64:
                continue
            used.add(h)
            meta, _ = read.pdf_options(url, h)
            if isinstance(meta, tuple):
                codes.add(meta[0])
                names.add(meta[1])
    reader = owner_pdf.reader()
    for url, h in sorted(reader.archive().items(), key=lambda item: one.key(SALT + item[0])):
        if len(h) != 64:
            loss["unavailable"] += 1
            continue
        if h in used:
            loss["duplicate"] += 1
            continue
        used.add(h)
        meta, _ = reader.pdf_options(url, h)
        if isinstance(meta, str):
            loss[meta] += 1
            continue
        code, name, day = meta
        if (
            code in codes
            or name in names
            or code in history
            or (len(name) >= 4 and name in history)
        ):
            loss["previous"] += 1
            continue
        codes.add(code)
        names.add(name)
        a, b = [load(owner_pdf.REFERENCE / (h + s)) for s in (".json", "-pypdf.json")]
        if not b or reader.header(b[0], reader.identity(url)[0]) != meta:
            loss["header"] += 1
            continue
        options = [
            (place, t)
            for place, t in two.questions(a, b)
            if len(t) == 4 and t[0][0] == t[2][0] == "提问方"
        ]
        selected = choose(seen, "record", one.key(h), options)
        if not selected:
            loss["no_eligible_pair"] += 1
        yield from selected


def build():
    seen = two.Similar()
    old_keys = set()
    for sample in (two.previous("dev"), two.previous("test"), cross_wire.source("cross")):
        for row in sample:
            seen.add(one.grams(one.norm("".join(v for _, v in row[-1]))))
            old_keys.add(row[2])
    visits = owner_visits.roster()
    require(visits == load(owner_visits.OUT), "changed candidates")
    losses = Counter()
    rows = []
    for kind, row, participants in visits["sessions"]:
        selected = choose(
            seen, kind, one.key(row[0]), list(owner_visits.options(row, participants))
        )
        if not selected:
            losses[kind + "_no_window"] += 1
        rows.extend(selected)
    rows.extend(firms(seen, losses))
    require(not old_keys.intersection({r[2] for r in rows}), "earlier group")
    rows.sort(key=lambda r: one.key("actor-order/" + r[0]))
    report = {
        "input": sha(canonical(rows)),
        "n": len(rows),
        "groups": len({v[2] for v in rows}),
        "sources": {k: two.facts([r for r in rows if r[1] == k]) for k in TYPES},
        "losses": dict(losses),
        "visits": sha(owner_visits.OUT.read_bytes()),
        "archive": sha(canonical(owner_pdf.reader().archive())),
    }
    if DATA.exists():
        require(report["input"] == sha(DATA.read_bytes()), "preserve first sample")
    else:
        with DATA.open("xb") as file:
            file.write(canonical(rows))
    save(SAMPLE, report)
    print(report)


if __name__ == "__main__":
    build()
