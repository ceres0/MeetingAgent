"""Materialize the issuer and explicitly attributed panel groups without showing their words."""

import re
from collections import Counter
from datetime import date
from urllib.parse import urlsplit

from scripts.public_eval import anchor_panels as pages
from scripts.public_eval import anchor_pdf as pdf
from scripts.public_eval import anchor_speakers as speakers
from scripts.public_eval import anchor_visits as visits
from scripts.public_eval import clause_inputs as prior
from scripts.public_eval import (
    clause_pdf,
    clause_workshops,
    cross_inputs,
    link_inputs,
    owner_inputs,
)
from scripts.public_eval import (
    exchange_inputs as basic,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pdf.HOME
DATA = HOME / "anchor.json"
SAMPLE = PUBLIC / "anchor-sample.json"
LOCAL = HOME / "locations.json"
QUESTION_ROLE = prior.QUESTION_ROLE
QUESTION_EFFECT = prior.QUESTION_EFFECT
question = prior.question
USE = {"company": 160, "panel": 60, "visit": 20}
JUNK = re.compile(
    r"责任编辑|免责声明|图文实录|本次调研活动|本次交流|网站声明|本次活动是否|以下内容|承诺函|^主持人[：:]|^[\[（(]|[<>#@{}]|【|记者[：:]|嘉宾[：:]"
)


def history():
    old, used, codes, names, text, files = prior.earlier()
    require(
        sha(prior.DATA.read_bytes()) == load(prior.SAMPLE)["material"],
        "unrecognized earlier sample",
    )
    for row in load(prior.DATA):
        used.add(row[2])
        old.add(basic.grams(basic.norm("".join(v for _, v in row[-1]))))
    source = clause_pdf.reader()
    for url, key in source.archive().items():
        if link_inputs.route_digest(key):
            files.add(key)
            meta, _ = source.pdf_options(url, key)
            if isinstance(meta, tuple):
                codes.add(meta[0])
                names.add(meta[1])
    return old, used, codes, names, text, files


def group_key(key):
    return sha(("anchor/group/" + key).encode())


def priority(group, candidate):
    position, t = candidate
    whole = "".join(v for _, v in t)
    answers = "".join(v for k, v in t if k != "提问方")
    return (
        len(set(who for who, _ in t)) < 3,
        bool(re.search(r"\d", whole)),
        not (len(set(owner_inputs.ACTOR.findall(whole))) >= 2),
        not (link_inputs.METHOD.search(answers) and link_inputs.OUTCOME.search(answers)),
        -len(t),
        group_key(group + str(position)),
    )


def select(seen, group, domain, choices):
    for location, t in sorted(choices, key=lambda c: priority(group, c)):
        raw = "".join(v for _, v in t)
        if (
            not 128 <= len(raw) <= 790
            or len(speakers.PARTS.findall(raw)) < 0.49 * len(raw)
            or JUNK.search(raw)
            or prior.JUNK.search(raw)
            or not all(speakers.permitted(s) for _, s in t)
        ):
            continue
        if domain == "company":
            if not all(who == ("答复方" if i % 2 else "提问方") for i, (who, v) in enumerate(t)):
                continue
            if any(
                who == "答复方" and re.search(r"请问|投资者提问|问题[一二三四五六0-9]|[?？]$", v)
                for who, v in t
            ):
                continue
        if not all(re.fullmatch("发言人[A-Z]|提问方|答复方", who) for who, _ in t):
            continue
        pieces = basic.grams(basic.norm(raw))
        if not pieces or seen.present(pieces):
            continue
        flags = [
            len(set(k for k, _ in t)),
            not bool(re.search(r"\d", raw)),
            bool(basic.CAUSE.search(raw)),
            len(set(owner_inputs.ACTOR.findall(raw))) >= 2,
        ]
        name = group_key(group + str(location) + raw)
        return [name, domain, group, location, flags, t], pieces
    return None


def companies(seen, codes, names, text, files, loss):
    source = pdf.reader()
    out = []
    for url, key in sorted(source.archive().items(), key=lambda z: group_key(z[0])):
        if not link_inputs.route_digest(key):
            loss["unavailable"] += 1
            continue
        if key in files:
            loss["reused"] += 1
            continue
        files.add(key)
        meta, _ = source.pdf_options(url, key)
        if isinstance(meta, str):
            loss[meta] += 1
            continue
        code, firm, _ = meta
        if code in codes or firm in names or code in text or (len(firm) >= 4 and firm in text):
            loss["previous"] += 1
            continue
        codes.add(code)
        names.add(firm)
        x, y = [load(pdf.REFERENCE / (key + end)) for end in (".json", "-pypdf.json")]
        if not y or source.header(y[0], source.identity(url)[0]) != meta:
            loss["metadata"] += 1
            continue
        candidate = select(seen, group_key(key), "company", cross_inputs.questions(x, y))
        if not candidate:
            loss["no_window"] += 1
            continue
        out.append((*candidate, {"dataset": "pdf", "id": key}, set()))
    return out


def visit_windows(seen, loss):
    info = load(visits.OUT)
    require(visits.discover() == info, "visit sources changed")
    result = []
    for oid, day, topic in info["records"]:
        choice = select(seen, group_key(oid), "visit", clause_workshops.possibilities(oid, day))
        if not choice:
            loss["no_window"] += 1
        else:
            result.append((*choice, {"dataset": "git", "id": oid}, {topic}))
    return result


def publication(url):
    path = urlsplit(url).path
    # Monthly grouping is deliberately coarse. Do not equate a publication
    # date with the meeting date or different panels with independent issuers.
    info = re.search(r"/(20\d\d)[-/]?(\d\d)[-/]?(\d\d)", path) or re.search(
        r"/(20\d\d)/(\d{1,2})/(\d{1,2})/", path
    )
    if info:
        try:
            return date(*map(int, info.groups())).isoformat()
        except ValueError:
            return None
    return None


def panel_windows(seen, loss):
    pool = []
    known = set()
    for i, url in enumerate(pages.urls()):
        raw = pages.read(i)
        if not raw:
            loss["fetch"] += 1
            continue
        day = publication(url)
        if not day:
            loss["date"] += 1
            continue
        paras = speakers.paragraphs(speakers.decode(raw))
        if not paras:
            loss["format"] += 1
            continue
        stamp = sha(canonical(paras))
        if stamp in known:
            loss["duplicate"] += 1
            continue
        known.add(stamp)
        group = group_key(stamp)
        item = select(seen, group, "panel", speakers.windows(paras))
        if not item:
            loss["no_window"] += 1
            continue
        family = urlsplit(url).hostname.split(".")[1]
        stamps = speakers.identities(paras)
        pool.append(
            (
                *item,
                {"dataset": "web", "id": i, "body": stamp, "day": day, "family": family},
                stamps,
            )
        )
    return pool


def admit(seen, domain, choices, loss):
    result = []
    # One source per publisher/day, plus a conservative exclusion for
    # syndicated or split dialogue with substantially overlapping participants.
    placed = set()
    for row, pieces, origin, members in sorted(
        choices, key=lambda v: (v[0][4][0] < 3, not v[0][4][1], v[0][0])
    ):
        if seen.present(pieces):
            loss["similar"] += 1
            continue
        if domain == "panel":
            day = (origin["family"], origin["day"])
            if day in placed or any(
                len(members & other) >= max(2, min(len(members), len(other)) * 0.5)
                for _, _, other in result
            ):
                loss["event"] += 1
                continue
            placed.add(day)
            members = members | {origin["family"] + origin["day"][:7]}
        if len(result) >= USE[domain]:
            loss["limit"] += 1
            continue
        seen.add(pieces)
        result.append((row, origin, members))
    return result


def groups(records):
    owners = {}
    roots = list(range(len(records)))

    def root(i):
        while roots[i] != i:
            i = roots[i]
        return i

    for i, (_, _, members) in enumerate(records):
        for member in sorted(members):
            a, b = root(i), root(owners.setdefault(member, i))
            roots[max(a, b)] = min(a, b)
    order = {}
    return [order.setdefault(root(i), len(order) + 1) for i in range(len(records))]


def build():
    seen, known, *before = history()
    losses = {k: Counter() for k in USE}
    items = []
    for domain, fn in (("company", companies), ("panel", panel_windows), ("visit", visit_windows)):
        args = before if domain == "company" else []
        choices = fn(seen, *args, losses[domain])
        items.extend(admit(seen, domain, choices, losses[domain]))
    items.sort(key=lambda v: group_key("order" + v[0][0]))
    require(
        len({r[2] for r, _, _ in items}) == len(items)
        and not known.intersection(r[2] for r, _, _ in items),
        "existing group",
    )
    labels = groups(items)
    schedule = []
    n = Counter()
    for (row, _origin, _), g in zip(items, labels, strict=True):
        row[4].append(n[row[1]] % 2)
        n[row[1]] += 1
        schedule.append([row[1], len(row[-1]), *row[4], g])
    rows = [r for r, _, _ in items]
    facts = {key: cross_inputs.facts([v for v in rows if v[1] == key]) for key in USE}
    origins = [o for _, o, _ in items]
    for key, total in (
        ("company", len(pdf.urls())),
        ("panel", len(pages.urls())),
        ("visit", len(load(visits.OUT)["records"])),
    ):
        require(n[key] + sum(losses[key].values()) == total, "unaccounted source")
    summary = dict(
        archives={p.name: sha(p.read_bytes()) for p in (pdf.PINS, pages.OUT, visits.OUT)},
        material=sha(canonical(rows)),
        provenance=sha(canonical(origins)),
        schedule=schedule,
        sources=facts,
        losses=losses,
        clusters=len(set(labels)),
        n=len(rows),
    )
    for path, items in ((DATA, rows), (LOCAL, origins)):
        if not path.exists():
            with path.open("xb") as f:
                f.write(canonical(items))
        require(path.read_bytes() == canonical(items), "cannot change cohort")
    save(SAMPLE, summary)
    print({k: v for k, v in summary.items() if k != "schedule"})


if __name__ == "__main__":
    build()
