"""Create the eighth holdout from pinned public text, without inspecting model responses."""

import re
from collections import Counter
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import anchor_boundaries as boundaries
from scripts.public_eval import anchor_inputs as prior
from scripts.public_eval import anchor_provenance as audit
from scripts.public_eval import balance_panels as pages
from scripts.public_eval import balance_pdf as pdf
from scripts.public_eval import cross_inputs, link_inputs
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = pdf.HOME
DATA = HOME / "balance.json"
SAMPLE = PUBLIC / "balance-sample.json"
LOCAL = HOME / "locations.json"
QUESTION_ROLE = prior.QUESTION_ROLE
QUESTION_EFFECT = prior.QUESTION_EFFECT
question = prior.question
USE = {"company": 130, "panel": 100}
basic = prior.basic
speakers = prior.speakers
NEXT = re.compile(
    r"^(?:(?:[（(]?[0-9一二三四五六七八九十]{1,3}[)）．.、：:]|第?[0-9一二三四五六七八九十]{1,3}问|(?:投资者|提问|问题|问|Q)[（(]?[0-9一二三四五六七八九十]{0,3}[)）、:：.．])[^\n]{0,160}(?:答|复|A)[0-9]{0,3}[：:、])",
    re.I,
)
CLOSE = re.compile(
    r"^(?:附件清单|日期[:：]|参会人员|附件[:：]|本次活动中是否|活动过程中是否|接待过程中是否)"
)
INLINE = re.compile(
    r"(?:问|答|提问|回答|主持|现场|记者|观众|網友|嘉宾|聽眾|來賓|网友)[0-9一二三四五六七八九十]{1,3}[\]）)、.：:]|(?:记者|主持人|觀眾|现场提问|参会人员)[：:]"
)
ROLE_LABEL = re.compile(
    r"协会|股东|嘉宾|董事|委员|公司|集团|现场|现场观众|提问|主持[:：]|发言|答复|媒体|提問|记者|编辑|有限公司|读者|網友|觀眾|听众|企业|客户"
)


def order(key):
    return sha(("balance/sample/1/" + key).encode())


def signed_end(pages, number, response):
    if not (1 <= number <= len(pages)):
        return None
    page = basic.scrub(pages[number - 1])
    if page.count(response) != 1:
        return None
    tail = page.split(response, 1)[1]
    if tail:
        if CLOSE.match(tail):
            return "footer"
        if NEXT.match(tail):
            return "next"
        return None
    if len(pages) == number and number < 18:
        return "end"
    if len(pages) <= number:
        return None
    following = boundaries.PAGE_HEADER.sub("", basic.scrub(pages[number]), count=1)
    if NEXT.match(following):
        return "page_question"
    return "page_footer" if CLOSE.match(following) else None


def eligible(x, y, options):
    for location, records in options:
        p = location[0]
        trail = records[-1][-1]
        left = signed_end(x, p, trail)
        if left and left == signed_end(y, p, trail):
            yield location, records


def clean(options):
    for pos, t in options:
        if not any(audit.flag(s) or INLINE.search(s) for _, s in t):
            yield pos, t


def history():
    seen, used, codes, names, text, files = prior.history()
    require(
        sha(prior.DATA.read_bytes()) == load(prior.SAMPLE)["material"]
        and sha(prior.LOCAL.read_bytes()) == load(prior.SAMPLE)["provenance"],
        "changed sources",
    )
    days = set()
    events = []
    for item, origin in zip(load(prior.DATA), load(prior.LOCAL), strict=True):
        used.add(item[2])
        seen.add(basic.grams(basic.norm("".join(s for _, s in item[-1]))))
        if item[1] == "panel":
            days.add((origin["family"], origin["day"]))
            raw = prior.pages.read(origin["id"])
            events.append(speakers.identities(speakers.paragraphs(speakers.decode(raw))))
    before = set()
    for i in range(len(prior.pages.urls())):
        raw = prior.pages.read(i)
        if raw:
            parts = speakers.paragraphs(speakers.decode(raw))
            if parts:
                before.add(sha(canonical(parts)))
    for url, key in prior.pdf.reader().archive().items():
        if link_inputs.route_digest(key):
            files.add(key)
            meta, _ = prior.pdf.reader().pdf_options(url, key)
            if isinstance(meta, tuple):
                codes.add(meta[0])
                names.add(meta[1])
    return seen, used, (codes, names, text, files), (before, days, events)


def companies(seen, roster, loss):
    source = pdf.reader()
    codes, names, text, files = roster
    out = []
    for url, key in sorted(source.archive().items(), key=lambda v: order(v[0])):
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
        x, y = [load(pdf.REFERENCE / (key + suffix)) for suffix in (".json", "-pypdf.json")]
        if not y or source.header(y[0], source.identity(url)[0]) != meta:
            loss["metadata"] += 1
            continue
        choices = list(cross_inputs.questions(x, y))
        if not choices:
            loss["no_window"] += 1
            continue
        usable = list(eligible(x, y, choices))
        if not usable:
            loss["unclear_end"] += 1
            continue
        pair = prior.select(seen, order(key), "company", clean(usable))
        if not pair:
            loss["screen"] += 1
            continue
        record = pair[0]
        tag = signed_end(x, record[3][0], record[-1][-1][-1])
        out.append((*pair, dict(dataset="pdf", id=key, end=tag), set()))
    return out


def filtered_windows(parts):
    names = speakers.turns(parts)
    for loc, records in clean(speakers.windows(parts)):
        labels = [v[2] for v in names if v and loc[0] - 1 <= v[0] < loc[1]]
        if len(labels) != len(records):
            continue
        if any(ROLE_LABEL.search(n) for n in labels if n != "主持人"):
            continue
        if any(s.count(who) > 1 for who, s in records):
            continue
        yield loc, records


def panels(seen, roster, loss):
    before, days, events = roster
    results = []
    for i, url in enumerate(pages.urls()):
        raw = pages.read(i)
        if not raw:
            loss["fetch"] += 1
            continue
        day = prior.publication(url)
        require(bool(day) and day <= "2026-12-28", "incorrect calendar")
        parts = speakers.paragraphs(speakers.decode(raw))
        if not parts:
            loss["format"] += 1
            continue
        stamp = sha(canonical(parts))
        if stamp in before:
            loss["duplicate"] += 1
            continue
        before.add(stamp)
        family = urlsplit(url).hostname.split(".")[1]
        group = speakers.identities(parts)
        if (family, day) in days or any(
            len(group & v) >= max(2, min(len(group), len(v)) * 0.5) for v in events
        ):
            loss["earlier_event"] += 1
            continue
        pair = prior.select(seen, order(stamp), "panel", filtered_windows(parts))
        if not pair:
            loss["no_window"] += 1
            continue
        results.append(
            (*pair, dict(dataset="web", id=i, day=day, family=family, body=stamp), group)
        )
    return results


def build():
    seen, used, issuers, events = history()
    losses = {k: Counter() for k in USE}
    items = []
    for name, fn, roster in (("company", companies, issuers), ("panel", panels, events)):
        candidates = fn(seen, roster, losses[name])
        with patch.object(prior, "USE", USE):
            items.extend(prior.admit(seen, name, candidates, losses[name]))
    items.sort(key=lambda r: order("mix/" + r[0][0]))
    require(
        len({r[2] for r, _, _ in items}) == len(items)
        and not used.intersection(r[2] for r, _, _ in items),
        "duplicate group",
    )
    labels = prior.groups(items)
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
    for k, count in (("company", len(pdf.urls())), ("panel", len(pages.urls()))):
        require(n[k] + sum(losses[k].values()) == count, "unexplained loss")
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
            with dest.open("xb") as out:
                out.write(canonical(value))
        require(dest.read_bytes() == canonical(value), "different sample")
    save(SAMPLE, summary)
    print("holdout", len(items), "clusters", len(set(labels)), Counter(tags))
    print(summary["sources"], losses)


if __name__ == "__main__":
    build()
