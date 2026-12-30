"""Audit missing first answers without rewriting, truncating or completing any of them."""

import argparse
from collections import Counter

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import POLICY, QUESTION
from meeting_agent.studio.source_receipt import SourceReceipt
from scripts.public_eval import round_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "round-formats.json"
SIZES = ("small", "large")
LIMIT = 210


def navigation(row):
    """Only IDs obtained from the real, all-or-nothing job adapter count."""
    if row["status"] != "format":
        return 0
    gate = Recorded(row)
    adapter = SourceReceipt(gate)
    try:
        adapter.complete("recorded", POLICY + QUESTION, row["payload"], 2200)
    except AgentError as err:
        require(err.code == "invalid_response" and not adapter.refs, "unrecognized rejection")
        return 0
    require(gate.calls == 1 and adapter.refs, "unclassified schema failure")
    return len(adapter.refs)


def capture():
    wire.restore()
    pack = load(wire.PACK)
    runs = {k: load(wire.HOME / f"cross-{k}-prior.json") for k in SIZES}
    counts = []
    for i, row in enumerate(pack["rows"]):
        k = next(v for v in SIZES if row["id"].endswith(f"-{v}-prior"))
        data = runs[k][i // 2]
        require(
            data["text"] == row["raw"] and row["id"] == data["key"] + f"-{k}-prior",
            "reordered reply",
        )
        counts.append([data["input"], data["output"], navigation(row)])
    return counts


def inspect_request(state, counts, width):
    supplied, spent, links = counts
    require(
        all(type(n) is int for n in counts) and 0 < supplied <= 1800 and 0 < spent <= LIMIT,
        "invalid token count",
    )
    if state == "format":
        require(
            6 <= links <= width or (links == 0 and spent == LIMIT),
            "rejected response does not match observed classes",
        )
        return "over_citation_limit" if links else "invalid_json_at_cap"
    require(links == 0 and state in ("ok", "empty", "multiple"), "unexpected links or state")
    return state


def summarize(counts):
    form = load(wire.GRADE)
    material = load(wire.inputs.SAMPLE)
    generation = load(wire.GEN)
    require(
        form["generation"] == sha(wire.GEN.read_bytes())
        and form["input"] == material["material"]
        and len(counts) == len(form["requests"]) == len(material["schedule"]) * 2
        and form["freeze"] == sha(wire.LOCK.read_bytes()),
        "changed form",
    )
    events = []
    timing = {k: Counter() for k in SIZES}
    for i, ((state, claims), detail) in enumerate(zip(form["requests"], counts, strict=True)):
        index = i // 2
        n, _, small_first = form["groups"][index]
        _, width, people, plain, _, _, question, _ = material["schedule"][index]
        require(width == n, "changed number of turns")
        name = SIZES[int(small_first != (i % 2 == 0))]
        problem = inspect_request(state, detail, n)
        supplied, spent, links = detail
        timing[name].update(input=supplied, output=spent, requests=1)
        require(bool(claims) == (state in ("ok", "multiple")), "invalid statement count")
        overlap = (
            "role" if not question else "effect",
            "three_plus" if people >= 3 else "pair",
            "short" if material["metadata"][index][4] <= 790 else "long",
            "no_digits" if plain else "digits",
            "turns_" + str(width),
            "speakers_" + str(people),
        )
        events.append((index, name, state, problem, overlap, links, spent))
    for k in SIZES:
        require(
            all(generation[k][key] == v for key, v in timing[k].items())
            and Counter(y[2] for y in events if y[1] == k) == generation[k]["state"],
            "generation cost mismatch",
        )
    parts = {}
    for group in ["all", *SIZES, *sorted({g for v in events for g in v[4]})]:
        subset = [v for v in events if group == "all" or group == v[1] or group in v[4]]
        valid = Counter(z[0] for z in subset if z[2] in ("ok", "multiple"))
        parts[group] = dict(
            requests=len(subset),
            windows=len({v[0] for v in subset}),
            parsed=sum(valid.values()),
            at_least_one=len(valid),
            two=sum(n == 2 for n in valid.values()),
            reasons=dict(Counter(v[3] for v in subset)),
            navigable_widths=dict(Counter(str(v[5]) for v in subset if v[5])),
            output_tokens=sum(v[6] for v in subset),
            discarded_format_tokens=sum(v[6] for v in subset if v[2] == "format"),
        )
    return dict(
        form=sha(wire.GRADE.read_bytes()),
        sample=sha(wire.inputs.SAMPLE.read_bytes()),
        counts=counts,
        parts=parts,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    if parser.parse_args().capture:
        save(OUT, summarize(capture()))
    data = load(OUT)
    require(canonical(summarize(data["counts"])) == canonical(data), "format audit drift")
    print("first replies", data["parts"]["all"])
