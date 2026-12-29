"""Ninth study. Reuse fixed extraction boundaries with a new, disjoint source ledger."""

from collections import Counter
from unittest.mock import patch

from scripts.public_eval import anchor_inputs as selection
from scripts.public_eval import balance_inputs as prior
from scripts.public_eval import scope_panels as pages
from scripts.public_eval import scope_pdf as pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pdf.HOME
SAMPLE = PUBLIC / "scope-sample.json"
DATA, LOCAL = HOME / "scope.json", HOME / "locations.json"
USE = {"company": 120, "panel": 180}
QUESTION_ROLE, QUESTION_EFFECT = prior.QUESTION_ROLE, prior.QUESTION_EFFECT
question = prior.question
basic, speakers, cross_inputs = prior.basic, prior.speakers, prior.cross_inputs
signed_end, filtered_windows = prior.signed_end, prior.filtered_windows


def order(k):
    return sha(("scope/sample/1/" + k).encode())


def history():
    seen, used, issuers, events = prior.history()
    codes, names, _, files = issuers
    before, days, attendees = events
    record = load(prior.SAMPLE)
    require(
        record["material"] == sha(prior.DATA.read_bytes())
        and record["provenance"] == sha(prior.LOCAL.read_bytes()),
        "different previous cohort",
    )
    for row, origin in zip(load(prior.DATA), load(prior.LOCAL), strict=True):
        used.add(row[2])
        seen.add(basic.grams(basic.norm("".join(s for _, s in row[-1]))))
        if row[1] == "panel":
            raw = prior.pages.read(origin["id"])
            parts = speakers.paragraphs(speakers.decode(raw))
            require(sha(canonical(parts)) == origin["body"], "changed earlier conversation")
            days.add((origin["family"], origin["day"]))
            attendees.append(speakers.identities(parts))
    for i in range(len(prior.pages.urls())):
        raw = prior.pages.read(i)
        if raw:
            parts = speakers.paragraphs(speakers.decode(raw))
            if parts:
                before.add(sha(canonical(parts)))
    archive = prior.pdf.reader()
    for url, digest in archive.archive().items():
        if prior.link_inputs.route_digest(digest):
            files.add(digest)
            meta, _ = archive.pdf_options(url, digest)
            if isinstance(meta, tuple):
                codes.add(meta[0])
                names.add(meta[1])
    return seen, used, issuers, events


def build():
    seen, used, issuers, events = history()
    losses = {k: Counter() for k in USE}
    items = []
    # These bindings only exist during the one-shot extraction CLI.
    with (
        patch.multiple(prior, pages=pages, pdf=pdf, order=order),
        patch.object(selection, "USE", USE),
    ):
        for key, runner, roster in (
            ("company", prior.companies, issuers),
            ("panel", prior.panels, events),
        ):
            choices = runner(seen, roster, losses[key])
            items.extend(selection.admit(seen, key, choices, losses[key]))
    items.sort(key=lambda r: order("mix/" + r[0][0]))
    require(
        len({r[2] for r, _, _ in items}) == len(items)
        and not used.intersection(r[2] for r, _, _ in items),
        "repeated source",
    )

    labels = selection.groups(items)
    n = Counter()
    schedule = []
    tags = []
    for (row, origin, _), group in zip(items, labels, strict=True):
        row[4].append(n[row[1]] % 2)
        n[row[1]] += 1
        schedule.append([row[1], len(row[-1]), *row[4], group])
        tags.append(origin.get("end") or origin["family"])
    records = [r for r, _, _ in items]
    origins = [o for _, o, _ in items]
    for key, total in (("company", len(pdf.urls())), ("panel", len(pages.urls()))):
        require(n[key] + sum(losses[key].values()) == total, "unaccounted sample loss")
    summary = dict(
        archives={p.name: sha(p.read_bytes()) for p in (pdf.PINS, pages.OUT)},
        prior=sha(prior.SAMPLE.read_bytes()),
        material=sha(canonical(records)),
        provenance=sha(canonical(origins)),
        schedule=schedule,
        source_tags=tags,
        sources={k: cross_inputs.facts([r for r in records if r[1] == k]) for k in USE},
        losses=losses,
        clusters=len(set(labels)),
        n=len(items),
    )
    for dest, value in ((DATA, records), (LOCAL, origins)):
        if not dest.exists():
            with dest.open("xb") as stream:
                stream.write(canonical(value))
        require(dest.read_bytes() == canonical(value), "different held-out inputs")
    save(SAMPLE, summary)
    print(len(items), "groups", len(set(labels)), "series", Counter(tags))
    print(summary["sources"], losses)


if __name__ == "__main__":
    build()
