"""Issuer and text isolation for the last predeclared business confirmation."""

import re
from collections import Counter

from scripts.public_eval import cross_inputs as two
from scripts.public_eval import cross_pdf, exchange_pdf, link_pdf, owner_pdf
from scripts.public_eval import exchange_inputs as one
from scripts.public_eval import link_inputs as earlier
from scripts.public_eval import witness_pdf as pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

SAMPLE = PUBLIC / "witness-sample.json"
HOME = pdf.HOME
DATA = HOME / "witness.json"
QUESTION = earlier.QUESTION
SALT = "last-confirmation/"


def choose(seen, group, options):
    def rank(pair):
        place, t = pair
        text = "".join(s for k, s in t if k == "答复方")
        return (
            not (earlier.METHOD.search(text) and earlier.OUTCOME.search(text)),
            not bool(one.CAUSE.search(text)),
            bool(re.search(r"\d", text)),
            -len(t),
            one.key(SALT + group + str(place)),
        )

    for place, t in sorted(options, key=rank):
        text = "".join(s for _, s in t)
        if not (
            len(t) in (4, 6)
            and 128 <= len(text) <= 570
            and len(re.findall("[一-鿿]", text)) >= len(text) * 0.5
        ):
            continue
        if not all(
            who == ("答复方" if i % 2 else "提问方") and one.safe(v) for i, (who, v) in enumerate(t)
        ):
            continue
        grams = one.grams(one.norm(text))
        if seen.present(grams):
            continue
        seen.add(grams)
        flags = [
            2,
            not bool(re.search(r"\d", text)),
            bool(one.CAUSE.search(text)),
            len(set(earlier.owner_inputs.ACTOR.findall(text))) >= 2,
        ]
        return [one.key(SALT + group + str(place) + text), "briefing", group, place, flags, t]
    return None


def build():
    seen, groups = earlier.history()
    require(
        sha(earlier.DATA.read_bytes()) == load(earlier.SAMPLE)["input"], "earlier documents missing"
    )
    for r in load(earlier.DATA):
        groups.add(r[2])
        seen.add(one.grams(one.norm("".join(t for _, t in r[-1]))))
    codes, names, corpus, previous, old = one.historical()
    for v in old:
        seen.add(one.grams(v))
    for read in (exchange_pdf._reader, cross_pdf.reader(), owner_pdf.reader(), link_pdf.reader()):
        for url, h in read.archive().items():
            if not earlier.route_digest(h):
                continue
            previous.add(h)
            meta, _ = read.pdf_options(url, h)
            if isinstance(meta, tuple):
                codes.add(meta[0])
                names.add(meta[1])
    reader = pdf.reader()
    reasons = Counter()
    sample = []
    for url, h in sorted(reader.archive().items(), key=lambda x: one.key(SALT + x[0])):
        if not earlier.route_digest(h):
            reasons["unavailable"] += 1
            continue
        if h in previous or one.key(h) in groups:
            reasons["duplicate"] += 1
            continue
        previous.add(h)
        meta, _ = reader.pdf_options(url, h)
        if isinstance(meta, str):
            reasons[meta] += 1
            continue
        code, name, _ = meta
        if code in codes or name in names or code in corpus or (len(name) >= 4 and name in corpus):
            reasons["previous"] += 1
            continue
        codes.add(code)
        names.add(name)
        a, b = (load(pdf.REFERENCE / (h + s)) for s in (".json", "-pypdf.json"))
        if not b or reader.header(b[0], reader.identity(url)[0]) != meta:
            reasons["header"] += 1
            continue
        selected = choose(seen, one.key(h), two.questions(a, b))
        if selected:
            sample.append(selected)
        else:
            reasons["no_eligible_pair"] += 1
    sample.sort(key=lambda r: one.key("new-order/" + r[0]))
    report = {
        "input": sha(canonical(sample)),
        "archive": sha(canonical(reader.archive())),
        "cohort": two.facts(sample),
        "losses": dict(reasons),
    }
    require(
        len(sample) == report["cohort"]["groups"]
        and len(reader.archive()) == len(sample) + sum(reasons.values()),
        "incomplete accounting",
    )
    require(not groups.intersection(r[2] for r in sample), "unseen group required")
    if not DATA.exists():
        with DATA.open("xb") as dest:
            dest.write(canonical(sample))
    require(sha(DATA.read_bytes()) == report["input"], "first selection must remain unchanged")
    save(SAMPLE, report)
    print(report)


if __name__ == "__main__":
    build()
