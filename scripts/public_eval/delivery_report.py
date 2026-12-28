"""Replay the delivered user-facing choices without replacing a production policy."""

import argparse
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import intelligence as api
from meeting_agent.studio.rewrite import RewriteRequest, rewrite
from scripts.public_eval import confirm_runner, reading_kit
from scripts.public_eval.blind_wire import ASK, Recorded
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_drafts import Recorded as LocalReply
from scripts.public_eval.enterprise_replay import numbers
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

MODES = {"daily": {}, "balanced": {"balanced_evidence": True}, "strict": {"strict_evidence": True}}
OUT = PUBLIC / "delivery-comparison.json"


def check_pair(s, raw):
    doc = {
        "meeting_id": "probe",
        "title": "meeting",
        "content_revision": 0,
        "revision": 0,
        "source_revision": "0" * 64,
        "meeting_date": None,
        "meeting_timezone": None,
        "turns": [{"id": "t1", "text": s, "speaker": None}],
    }
    view = None
    digests = set()
    checks = []
    for name, opts in MODES.items():
        req = api.ToolRequest(
            tool="ask",
            model="recorded",
            question=ASK,
            source_revision=doc["source_revision"],
            base_revision=0,
            condense=True,
            mask_sensitive=False,
            **opts,
        )
        service = Recorded(s, raw, True)
        plan = api.prepare(doc, req, service, "probe")
        digests.add(plan.preview["preview_hash"])
        if view is None:
            view = plan.preview["disclosure"]
        require(plan.preview["disclosure"] == view, "review changes provider data")
        try:
            value = api.generate(service, doc, req, plan, lambda _: None)
        except api.AgentError:
            checks.append(1)
            continue
        require(
            value["strict_evidence"] == (name == "strict")
            and value["balanced_evidence"] == (name == "balanced"),
            "wrong mode",
        )
        require(value["claim_checks"]["attempts"] == 0, "unexpected NLI")
        if len(value["items"]) != 1 or value.get("withheld"):
            checks.append(1)
        else:
            checks.append(2 if value.get("claim_advice") else 0)
    require(len(digests) == len(MODES), "review hash collision")
    local = []
    for opts in MODES.values():
        engine = LocalReply(s, raw)
        req = RewriteRequest(
            ref="t1", base_revision=0, source_revision=doc["source_revision"], **opts
        )
        draft = rewrite(doc, req, engine)
        require(engine.calls == 1, "unexpected repeat generation")
        local.append(draft["state"] == "draft")
    return checks, local


def roster(stage):
    mod = confirm_runner if stage == "original" else reading_kit.MODULES[stage]
    with patch.multiple(mod.generator, HOME=mod.HOME, SAMPLE_FILE=mod.SAMPLE):
        hashes, items = mod.generator.panel()
    grade = load(mod.GRADE)
    require(hashes == grade["generations"], "not registered replies")
    name = "candidate" if stage == "original" else "baseline"
    old = load(mod.HOME / f"test-{name}.json")
    rows = []
    for (row, pair), tags in zip(items, grade["primary"], strict=True):
        for (model, raw, status, text), label in zip(pair, tags, strict=True):
            r = old[len(rows)]
            require(
                (row[-1], model, status, text, label)
                == tuple(r[k] for k in ("source", "model", "status", "claim", "label")),
                "different replay",
            )
            checks, local = check_pair(row[-1], raw)
            require((r["normal"][0] == "pass") == (checks[0] != 1), "changed daily action")
            if model == "small":
                require(local[0] == r["local"], "changed local result")
            rows.append([r["short"], r["copy"], checks, local if model == "small" else None])
    return rows


def analyze(data):
    result = {}
    for stage in ("original", "semantic", "selective", "market"):
        mod = confirm_runner if stage == "original" else reading_kit.MODULES[stage]
        table = (
            load(PUBLIC / f"{stage}-decisions.json") if stage in ("selective", "market") else None
        )
        labels = "".join(load(mod.GRADE)["primary"])
        split = (
            2 * sum(load(mod.SAMPLE)["batches"][k]["n"] for k in ("alpha", "beta"))
            if stage == "semantic"
            else len(labels)
        )
        groups = {}
        for i, ((short, copy, checks, local), tag) in enumerate(
            zip(data[stage], labels, strict=True)
        ):
            if table:
                expected = dict(zip(table["order"], table["rows"][i], strict=True))
                require(
                    (expected["flat"] == 1) == (checks[1] == 1)
                    and (expected["before"] == 1) == (checks[0] == 1),
                    "bad delivered pair",
                )
            d = {"label": tag, "short": short, "copy": copy, "local": local}
            for mode, x in zip(MODES, checks, strict=True):
                require(type(x) is int and x in (0, 1, 2), "bad wire decision")
                d[mode] = "withheld" if x == 1 else "pass"
                d[mode + "_notice"] = x == 2
            groups.setdefault(stage if i < split else "past", []).append(d)
        for k, rows in groups.items():
            require(
                sum(r["local"] is not None for r in rows) * 2 == len(rows), "missing local draft"
            )
            result[k] = {
                name: numbers(rows, name)
                | {"local_drafts": sum(r["local"][j] for r in rows if r["local"] is not None)}
                for j, name in enumerate(MODES)
            }
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        require(__version__ == "1.56.0", "check deployed version")
        data = {k: roster(k) for k in ("original", "semantic", "selective", "market")}
        save(OUT, {"version": __version__, "pairs": data, "summary": analyze(data)})
    saved = load(OUT)
    require(analyze(saved["pairs"]) == saved["summary"], "different outcome")
    for k, group in saved["summary"].items():
        print(
            k,
            {
                name: [r["miss"], r["R"], r["false"], r["A"], r["usable"], r["warned"]]
                for name, r in group.items()
            },
        )
