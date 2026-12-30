"""Compare complete replies with a shorter prefix from each unchanged stream."""

import argparse
import json
from collections import Counter

from scripts.public_eval import turns_generate as gen
from scripts.public_eval import turns_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_wire import decode
from scripts.public_eval.round_formats import navigation
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "turns-length.json"
SIZES = ("small", "large")
STATES = ("ok", "multiple", "empty", "long_refs", "invalid_at_cap", "invalid")


def state(row, width, tokens, limit):
    name = decode(width, row["raw"])[0]
    if name != "format":
        return name
    if navigation(dict(row, status="format")):
        return "long_refs"
    try:
        json.loads(row["raw"])
    except (ValueError, RecursionError):
        if tokens == limit:
            return "invalid_at_cap"
    return "invalid"


def capture():
    pack = load(wire.PACK)
    require(sha(canonical(pack)) == load(wire.GRADE)["pack"], "changed original")
    material = {tag: load(wire.HOME / ("cross-" + tag + "-prior.json")) for tag in SIZES}
    observed = []
    streams = []
    for i, item in enumerate(pack["rows"]):
        key = next(m for m in SIZES if item["id"].endswith("-" + m + "-prior"))
        row = material[key][i // 2]
        width = len(item["payload"]["turns"])
        require(
            item["id"] == row["key"] + "-" + key + "-prior"
            and item["raw"] == row["text"]
            and len(row["tokens"]) == row["output"]
            and row["stream"] == sha(canonical(row["tokens"])),
            "stream identity",
        )
        count = row["output"]
        prev = state(dict(item, raw=row["short"]), width, min(count, gen.SHORT), gen.SHORT)
        full = state(item, width, count, gen.MAXIMUM)
        observed.append([key, row["input"], count, prev, full, row["short"] == row["text"]])
        streams.append([row["key"], row["stream"], row["short"], row["text"]])
    return observed, sha(canonical(streams))


def inspect(records, groups, requests):
    require(len(records) == len(requests) == 2 * len(groups), "one record per request")
    for i, (tag, n, k, short, full, same) in enumerate(records):
        expected = groups[i // 2][2] == (i % 2 == 0)
        require(
            (tag == "small") == expected
            and tag in SIZES
            and type(n) is int
            and type(k) is int
            and 0 < n <= 1800
            and 0 < k <= gen.MAXIMUM
            and type(same) is bool
            and short in STATES
            and full in STATES
            and (not same or short == full or (short == "invalid_at_cap" and full == "invalid"))
            and (same or k > gen.SHORT)
            and (short != "invalid_at_cap" or k >= gen.SHORT)
            and (full != "invalid_at_cap" or k == gen.MAXIMUM)
            and requests[i][0] == (full if full in ("ok", "empty", "multiple") else "format"),
            "different prefix, cap or format",
        )


def summarize(records, digest):
    form = load(wire.GRADE)
    require(
        len(digest) == 64
        and form["generation"] == sha(wire.GEN.read_bytes())
        and form["freeze"] == sha(wire.LOCK.read_bytes()),
        "different streams",
    )
    inspect(records, form["groups"], form["requests"])
    generation = load(wire.GEN)
    groups = {}
    for key in ("all", *SIZES):
        rows = [row for row in records if key == "all" or row[0] == key]
        counts = dict(
            requests=len(rows), input=sum(v[1] for v in rows), output=sum(v[2] for v in rows)
        )
        if key != "all":
            require(all(generation[key][k] == v for k, v in counts.items()), "changed budget")

        def readable(label):
            return label in ("ok", "multiple")

        groups[key] = dict(
            **counts,
            short_budget=sum(min(gen.SHORT, v[2]) for v in rows),
            prefix=Counter(v[3] for v in rows),
            complete=Counter(v[4] for v in rows),
            transitions=Counter(v[3] + "_" + v[4] for v in rows),
            new=sum(not readable(v[3]) and readable(v[4]) for v in rows),
            lost=sum(readable(v[3]) and not readable(v[4]) for v in rows),
            changes=sum(not v[5] for v in rows),
        )
    return dict(input=sha(wire.GRADE.read_bytes()), pairs=digest, groups=groups, records=records)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(OUT, summarize(*capture()))
    old = load(OUT)
    require(old == summarize(old["records"], old["pairs"]), "different comparison")
    print(old["groups"]["all"])
