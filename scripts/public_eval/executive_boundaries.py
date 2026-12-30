"""Verify speaker boundaries, disjoint URLs, issuer limits and role order without model outputs."""

import argparse
from collections import Counter
from datetime import date
from urllib.parse import urlsplit

from scripts.public_eval import executive_inputs as material
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "executive-boundaries.json"


def collect():
    p = load(material.SAMPLE)
    urls = material.pages.urls()
    require(
        p["material"] == sha(material.DATA.read_bytes())
        and p["provenance"] == sha(material.LOCAL.read_bytes()),
        "changed sample",
    )
    rows = []
    owners = {}
    for i, (q, origin) in enumerate(zip(load(material.DATA), load(material.LOCAL), strict=True)):
        k = origin["id"]
        parsed = material.article.parse(urls[k], material.pages.read(k))
        require(parsed is not None, "original changed")
        d, title, parts = parsed
        entity = material.people.issuer(title)
        require(
            entity
            and origin["member"] == material.order("owner/" + entity)
            and d == origin["day"]
            and origin["body"] == sha(canonical(parts)),
            "issuer mismatch",
        )
        group = owners.setdefault(entity, len(owners) + 1)
        labels, roles, staff = material.people.identify(parts)
        begin, end = q[3]
        starts = [j for j in labels if begin - 1 <= j < end]
        require(
            len(starts) == len(q[-1]) and starts[0] == begin - 1 and roles.get(end) == "q",
            "missing boundary",
        )
        ids = {}
        managers = set()
        analysts = set()
        # Stitch independently by locations, including every continuation.
        restored = []
        for j, nxt in zip(starts, starts[1:] + [end], strict=True):
            raw = material.people.HEAD.fullmatch(parts[j])
            speaker = labels[j][0]
            if speaker in staff:
                require(roles[j] == "a" and raw[1] == speaker, "unknown executive")
                managers.add(speaker)
            else:
                require(
                    roles[j] == "q" and material.people.analyst(raw[1]) == speaker,
                    "unknown analyst",
                )
                analysts.add(speaker)
            body = raw[2] + "".join(parts[j + 1 : nxt])
            code = ids.setdefault(speaker, "发言人" + chr(65 + len(ids)))
            restored.append([code, body])
        seq = "".join(roles[j] for j in starts)
        require(
            restored == q[-1]
            and seq == origin["roles"]
            and len(managers) == origin["managers"]
            and group == p["schedule"][i][-1]
            and material.attrs(restored) == q[4][:4]
            and material.scope("".join(v for _, v in restored)) == origin["dense"],
            "incorrect turn or role",
        )
        rows.append([k, starts, group, len(analysts), sha(canonical(q))])
    return dict(sample=sha(material.SAMPLE.read_bytes()), receipts=rows)


def verify():
    sample = load(material.SAMPLE)
    record = load(OUT)
    links = material.pages.urls()
    archive = material.pages.archive()
    plan = sample["schedule"]
    n = sample["n"]
    require(
        sample["pages"] == sha(material.pages.OUT.read_bytes())
        and sample["prior"] == sha(material.prior.SAMPLE.read_bytes())
        and record["sample"] == sha(material.SAMPLE.read_bytes())
        and len(plan)
        == n
        == len(record["receipts"])
        == len(sample["metadata"])
        == len(sample["checks"])
        and 0 < n <= material.LIMIT
        and sum(sample["losses"].values()) == len(links)
        and sample["losses"]["kept"] == n,
        "invalid intake",
    )
    seen = set()
    events = set()
    earlier = set()
    group = Counter()
    for i, (info, tag, extra, digest) in enumerate(
        zip(sample["metadata"], plan, sample["checks"], record["receipts"], strict=True)
    ):
        src, day, event, tokens, size, limits = info
        k, starts, firm, questions, h = digest
        roles, staff, old, dense = extra
        date_ = date.fromisoformat(day)
        quarter = (firm, date_.year, (date_.month - 1) // 3)
        require(
            src == k
            and 0 <= src < len(links)
            and len(archive[src]) == 64
            and src not in seen
            and quarter not in events
            and len(h) == 64
            and event is True
            and date(2018, 1, 1) <= date_ <= date(2026, 12, 28)
            and "/" + day + "/" in links[src]
            and urlsplit(links[src]).hostname in (material.article.TECH, material.article.MONEY),
            "not a dated call",
        )
        seen.add(k)
        events.add(quarter)
        group[firm] += 1
        require(
            tag[0] == "panel"
            and tag[1] == len(starts) == len(roles)
            and 4 <= len(roles) <= 8
            and 3 <= tag[2] < tag[1]
            and all(type(x) is bool for x in [*tag[3:6], old, dense])
            and tag[6:] == [i % 2, firm]
            and starts == sorted(set(starts))
            and limits[0] == starts[0] + 1
            and limits[1] > starts[-1]
            and 1 <= tokens <= material.prior.TOKEN_BUDGET
            and 130 <= size <= material.people.prior.MAX_WINDOW,
            "wrong order",
        )
        require(
            set(roles) == {"q", "a"}
            and roles.startswith("q")
            and roles.endswith("a")
            and "qq" not in roles
            and roles.count("q") >= 2
            and 1 <= questions <= roles.count("q")
            and 1 <= staff < roles.count("a")
            and questions + staff == tag[2],
            "incomplete block",
        )
        if old:
            earlier.add(i)
    require(
        max(group.values()) <= material.PER_ISSUER
        and set(group) == set(range(1, sample["clusters"] + 1)),
        "issuer duplication",
    )
    require(
        sample["sources"]["panel"]
        == dict(
            n=n,
            groups=n,
            turns=Counter(str(k[1]) for k in plan),
            without_digits=sum(k[3] for k in plan),
            three_speakers=n,
            participant_cue=sum(k[5] for k in plan),
            causal_cue=sum(k[4] for k in plan),
        ),
        "composition changed",
    )
    return earlier


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(OUT, collect())
    print("overlap", len(verify()))
