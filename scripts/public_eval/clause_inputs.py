"""Use independent PDF parsers and keep the original adjacent turns in both cohorts."""

import re
from collections import Counter, defaultdict

from scripts.public_eval import clause_pdf as pdf
from scripts.public_eval import clause_workshops as workshops
from scripts.public_eval import cross_inputs as two
from scripts.public_eval import cross_pdf, exchange_pdf, link_pdf, owner_pdf, witness_pdf
from scripts.public_eval import exchange_inputs as one
from scripts.public_eval import link_inputs as prior
from scripts.public_eval import owner_inputs as three
from scripts.public_eval import witness_inputs as five
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pdf.HOME
DATA = HOME / "clause.json"
SAMPLE = PUBLIC / "clause-sample.json"
QUESTION_EFFECT = five.QUESTION
QUESTION_ROLE = "请结合这几轮发言，用一句话说明各方分别负责或提出了什么，哪些事项还在考虑。不能把提问或设想当作答复。"
JUNK = re.compile(
    r"承担(?:个别|连带)|内容真实|虚假记载|特此公告|董事会及|公告编号|投资者关系活动|本次记录|保密声明|免责声明|股票代码|证券简称|第\d+页|\[INST\]|[<>]",
    re.I,
)


def rank(group, place, turns):
    whole = "".join(s for _, s in turns)
    content = "".join(s for k, s in turns if k != "提问方")
    return (
        len(set(k for k, _ in turns)) < 3,
        not three.ACTOR.search(whole),
        not (prior.METHOD.search(content) and prior.OUTCOME.search(content)),
        bool(re.search(r"\d", whole)),
        -len(turns),
        one.key("turns/" + group + str(place)),
    )


def select(seen, group, kind, choices):
    for position, t in sorted(choices, key=lambda o: rank(group, *o)):
        blob = "".join(v for _, v in t)
        if not (
            132 <= len(blob) <= 635
            and len(re.findall("[一-鿿]", blob)) >= 0.50 * len(blob)
            and all(one.safe(v) for _, v in t)
            and not JUNK.search(blob)
        ):
            continue
        if kind == "company":
            if not all(who == ("答复方" if i % 2 else "提问方") for i, (who, v) in enumerate(t)):
                continue
            if any(
                who == "答复方" and re.search("投资者提问|请问|问题[一二三四五六0-9]|[?？]$", v)
                for who, v in t
            ):
                continue
        grams = one.grams(one.norm(blob))
        if not grams or seen.present(grams):
            continue
        attrs = [
            len(set(k for k, _ in t)),
            not bool(re.search(r"\d", blob)),
            bool(one.CAUSE.search(blob)),
            len(set(three.ACTOR.findall(blob))) >= 2,
        ]
        uid = one.key("input/" + group + str(position) + blob)
        return [uid, kind, group, position, attrs, t], grams
    return None


def earlier():
    seen, groups = prior.history()
    for study in (prior, five):
        require(sha(study.DATA.read_bytes()) == load(study.SAMPLE)["input"], "previous input")
        for row in load(study.DATA):
            groups.add(row[2])
            seen.add(one.grams(one.norm("".join(t for _, t in row[-1]))))
    codes, names, corpus, files, old = one.historical()
    for v in old:
        seen.add(one.grams(v))
    for r in (
        exchange_pdf._reader,
        cross_pdf.reader(),
        owner_pdf.reader(),
        link_pdf.reader(),
        witness_pdf.reader(),
    ):
        for url, h in r.archive().items():
            if not prior.route_digest(h):
                continue
            files.add(h)
            meta, _ = r.pdf_options(url, h)
            if isinstance(meta, tuple):
                codes.add(meta[0])
                names.add(meta[1])
    return seen, groups, codes, names, corpus, files


def companies(seen, codes, names, corpus, files, loss):
    reader = pdf.reader()
    require(set(reader.archive()) == set(pdf.urls()), "incomplete archive")
    records = []
    for url, h in sorted(reader.archive().items(), key=lambda x: one.key("study/firm/" + x[0])):
        if not prior.route_digest(h):
            loss["unavailable"] += 1
            continue
        if h in files:
            loss["reused"] += 1
            continue
        files.add(h)
        meta, _ = reader.pdf_options(url, h)
        if isinstance(meta, str):
            loss[meta] += 1
            continue
        code, name, _ = meta
        if code in codes or name in names or code in corpus or (len(name) >= 4 and name in corpus):
            loss["previous"] += 1
            continue
        codes.add(code)
        names.add(name)
        a, b = (load(pdf.REFERENCE / (h + s)) for s in (".json", "-pypdf.json"))
        if not b or reader.header(b[0], reader.identity(url)[0]) != meta:
            loss["metadata"] += 1
            continue
        where = select(seen, one.key(h), "company", two.questions(a, b))
        if where is None:
            loss["no_adjacent"] += 1
            continue
        records.append(where)
    picked = []
    for row, grams in sorted(records, key=lambda v: (v[0][4][1] is False, not v[0][4][3], v[0][0])):
        if seen.present(grams):
            loss["similar"] += 1
        elif len(picked) >= 120:
            loss["limit"] += 1
        else:
            seen.add(grams)
            picked.append(row)
    return picked


def discussions(seen, loss):
    groups = defaultdict(list)
    require(workshops.discover() == load(workshops.PATH), "different workshops")
    for kind, oid, day, series in load(workshops.PATH)["files"]:
        choice = select(seen, one.key(oid), kind, workshops.possibilities(oid, day))
        if choice is None:
            loss[kind + ".no_window"] += 1
            continue
        groups[kind].append((*choice, series))
    selected = []
    batches = {}
    for kind, options in sorted(groups.items()):
        n = 0
        for row, grams, series in sorted(options, key=lambda v: (v[0][4][0] < 3, v[0][0])):
            if seen.present(grams):
                loss[kind + ".similar"] += 1
            elif n >= workshops.LIMITS[kind]:
                loss[kind + ".limit"] += 1
            else:
                n += 1
                seen.add(grams)
                selected.append(row)
                batches[row[0]] = series
    return selected, batches


def question(row):
    return (QUESTION_ROLE, QUESTION_EFFECT)[row[4][4]]


def build():
    seen, used, *previous = earlier()
    skipped = Counter()
    records = companies(seen, *previous, skipped)
    losses = Counter()
    work, batches = discussions(seen, losses)
    require(
        len(records) + sum(skipped.values()) == len(pdf.urls())
        and len(work) + sum(losses.values()) == len(load(workshops.PATH)["files"]),
        "incomplete sources",
    )
    rows = sorted(records + work, key=lambda r: one.key("shuffle/" + r[0]))
    require(
        not used.intersection(r[2] for r in rows) and len({r[2] for r in rows}) == len(rows),
        "reused window",
    )
    counter = Counter()
    for row in rows:
        row[4].append(counter[row[1]] % 2)
        counter[row[1]] += 1
    facts = {name: two.facts([r for r in rows if r[1] == name]) for name in counter}
    clusters = {}
    schedule = []
    for row in rows:
        group = clusters.setdefault(batches.get(row[0], row[0]), len(clusters) + 1)
        schedule.append([row[1], len(row[-1]), *row[4], group])
    summary = dict(
        archive=sha(canonical(pdf.reader().archive())),
        workshops=sha(workshops.PATH.read_bytes()),
        n=len(rows),
        sources=facts,
        material=sha(canonical(rows)),
        company_losses=dict(skipped),
        workshop_losses=dict(losses),
        clusters=len(clusters),
        schedule=schedule,
    )
    if not DATA.exists():
        with DATA.open("xb") as f:
            f.write(canonical(rows))
    require(sha(DATA.read_bytes()) == summary["material"], "prior sample was changed")
    save(SAMPLE, summary)
    print({k: v for k, v in summary.items() if k != "schedule"})


if __name__ == "__main__":
    build()
