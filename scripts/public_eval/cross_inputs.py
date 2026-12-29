"""Choose intact Chinese exchanges. Run only aggregate reports before sealing the verifier."""

import argparse
import re
from collections import Counter, defaultdict
from itertools import pairwise

from scripts.public_eval import cross_pdf, cross_visits, exchange_pdf
from scripts.public_eval import exchange_inputs as old
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_wire import source as previous
from scripts.public_eval.semantic_runner import save

HOME = cross_pdf.HOME
SAMPLE = PUBLIC / "cross-sample.json"
TYPES = ("team", "trade", "record")
DATA = HOME / "cross.json"


class Similar:
    """Same conservative ten-character overlap as study one, with an inverted index."""

    def __init__(self):
        self.where = defaultdict(list)
        self.lengths = []

    def add(self, words):
        if words:
            for w in words:
                self.where[w].append(len(self.lengths))
            self.lengths.append(len(words))

    def present(self, words):
        counts = Counter(k for w in words for k in self.where.get(w, ()))
        return any(100 * n >= 45 * min(len(words), self.lengths[k]) for k, n in counts.items())


def windows(row):
    turns = list(old.visits.exchanges(row))
    for i in range(len(turns)):
        for width in (8, 7, 6):
            block = turns[i : i + width]
            if len(block) != width or not all(old.safe(v) for _, v in block):
                continue
            speakers = [s for s, _ in block]
            if any(a == b for a, b in pairwise(speakers)) or len(set(speakers)) == width:
                continue
            if (
                sum(bool(old.BUSINESS.search(v)) for _, v in block) < 2
                or sum(len(v) >= 14 for _, v in block) < 3
            ):
                continue
            yield [i + 1, i + width], block


def questions(x, y):
    entries = list(old.blocks(x, y))
    lookup = {tuple(p): turns for p, turns in entries}
    for (page, p), t in entries:
        if any(s == "答复方" and re.search(r"请问|问题[一二三四五六\d]|[?？]$", v) for s, v in t):
            continue
        later = lookup.get((page, p + 1))
        if (
            later
            and t[-2:] == later[:2]
            and not re.search(r"请问|问题[一二三四五六\d]|[?？]$", later[-1][1])
        ):
            yield [page, p], t + later[2:]
        yield [page, p], t


def score(item, group, n):
    pos, t = item
    s = "".join(v for _, v in t)
    return (
        not bool((old.AGENT if n == 0 else old.CAUSE).search(s)),
        -len(t),
        len(set(w for w, _ in t)) < 3,
        bool(re.search(r"\d", s)),
        old.key("cross/" + str(n) + group + str(pos)),
    )


def choose(seen, group, domain, choices):
    picks = []
    taken = set()
    for n in range(1 if domain == "record" else 2):
        for pos, t in sorted(choices, key=lambda item, i=n: score(item, group, i)):
            s = "".join(v for _, v in t)
            if (
                not 140 <= len(s) <= 615
                or not old.RELATION.search(s)
                or len(re.findall("[一-鿿]", s)) < len(s) * 0.48
            ):
                continue
            if domain != "record" and (
                taken.intersection(range(pos[0], pos[1] + 1))
                or not (old.AGENT.search(s) or old.CAUSE.search(s))
            ):
                continue
            grams = old.grams(old.norm(s))
            if seen.present(grams):
                continue
            seen.add(grams)
            if domain != "record":
                taken.update(range(pos[0], pos[1] + 1))
            attrs = [
                len(set(w for w, _ in t)),
                not bool(re.search(r"\d", s)),
                bool(old.CAUSE.search(s)),
                bool(old.AGENT.search(s)),
            ]
            picks.append([old.key("cross/" + str(pos) + group + s), domain, group, pos, attrs, t])
            break
    return picks


def facts(rows):
    return {
        "n": len(rows),
        "groups": len({r[2] for r in rows}),
        "turns": dict(Counter(str(len(r[-1])) for r in rows)),
        "without_digits": sum(r[4][1] for r in rows),
        "three_speakers": sum(r[4][0] >= 3 for r in rows),
        "participant_cue": sum(r[4][3] for r in rows),
        "causal_cue": sum(r[4][2] for r in rows),
    }


def company_records(near, loss):
    mod = cross_pdf.reader()
    issued = mod.archive()
    codes, names, history, used, prior = old.historical()
    for t in prior:
        near.add(old.grams(t))
    for u, h in exchange_pdf.archive().items():
        if len(h) != 64:
            continue
        used.add(h)
        meta, _ = exchange_pdf.pdf_options(u, h)
        if isinstance(meta, tuple):
            codes.add(meta[0])
            names.add(meta[1])
    for u in sorted(issued, key=old.key):
        h = issued[u]
        if len(h) != 64:
            loss["unavailable"] += 1
            continue
        if h in used:
            loss["repeat"] += 1
            continue
        used.add(h)
        meta, _ = mod.pdf_options(u, h)
        if isinstance(meta, str):
            loss[meta] += 1
            continue
        code, name, _ = meta
        if code in codes or name in names or code in history or len(name) >= 4 and name in history:
            loss["history"] += 1
            continue
        codes.add(code)
        names.add(name)
        x, y = [load(cross_pdf.REFERENCE / (h + suffix)) for suffix in (".json", "-pypdf.json")]
        if not y or mod.header(y[0], mod.identity(u)[0]) != meta:
            loss["header"] += 1
            continue
        take = choose(near, old.key(h), "record", list(questions(x, y)))
        if not take:
            loss["no_pair"] += 1
        yield from take


def assemble(visits_only):
    group = []
    near = Similar()
    for stage in ("dev", "test"):
        for row in previous(stage):
            near.add(old.grams(old.norm("".join(v for _, v in row[-1]))))
    losses = Counter()
    for domain, visit in cross_visits.verified():
        selected = choose(near, old.key(visit[0]), domain, list(windows(visit)))
        if not selected:
            losses[domain + "_short"] += 1
        group.extend(selected)
    if not visits_only:
        group.extend(company_records(near, losses))
    group.sort(key=lambda row: old.key("cross-order/" + row[0]))
    summary = {k: facts([r for r in group if r[1] == k]) for k in TYPES}
    result = {
        "sources": summary,
        "counts": dict(losses),
        "n": len(group),
        "input": sha(canonical(group)),
        "visits": sha(cross_visits.VISITS.read_bytes()),
    }
    if not visits_only:
        result["archive"] = sha(canonical(cross_pdf.reader().archive()))
        require(len({v[0] for v in group}) == len(group), "duplicate window")
        if DATA.exists():
            require(sha(DATA.read_bytes()) == result["input"], "changed text")
        else:
            with DATA.open("xb") as f:
                f.write(canonical(group))
        if SAMPLE.exists():
            require(load(SAMPLE) == result, "different source flow")
        else:
            save(SAMPLE, result)
    print(result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--visits", action="store_true")
    assemble(p.parse_args().visits)
