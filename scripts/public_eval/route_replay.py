"""Replay original responses through installed products, never a parallel decision simulator.

Run with 1.47 on PYTHONPATH for the reference and the shipping sources
for the challenger. Raw answers, scores and per-item latency stay private.
"""

import argparse
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio.entailment import LocalEntailment
from meeting_agent.studio.rewrite import RewriteRequest, rewrite
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_wire import replay
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_drafts import Meter, Recorded, quantiles
from scripts.public_eval.route_generate import GRADE, HOME, SAMPLE_FILE, panel


def run_local(source, raw):
    doc = {
        "revision": 0,
        "source_revision": "0" * 64,
        "content_revision": 0,
        "turns": [{"id": "t1", "text": source}],
    }
    payload = RewriteRequest(ref="t1", source_revision=doc["source_revision"], base_revision=0)
    engine = Recorded(source, raw)
    result = rewrite(doc, payload, engine)
    if engine.calls != 1:
        raise ValueError("unexpected fallback")
    return result["state"] == "draft"


def observed(source, raw, strict=False, net=None):
    checks = []

    def track(obj):
        if obj.get("claim_checks", {}).get("failed"):
            raise ValueError("NLI failure")
        for key in ("withheld", "claim_advice"):
            for note in obj.get(key, []):
                if "route" in note:
                    checks.append((note["issue"], note["route"]["action"], note["route"]["check"]))

    result = replay(source, raw, net, compact=True, strict=strict, observe=track)
    if len(checks) > 1:
        raise ValueError("not a single response")
    return [*result, checks[0] if checks else None]


def run(model):
    if __version__ not in {"1.47.0", "1.48.0", "1.49.0"}:
        raise ValueError("unexpected product")
    tag = "baseline" if __version__ == "1.47.0" else "candidate"
    record = load(GRADE)
    digests, pairs = panel()
    if record["input"] != load(SAMPLE_FILE)["input"] or digests != record["generations"]:
        raise ValueError("inputs or outputs changed")
    net = Meter(LocalEntailment(model)) if model else None
    rows = []
    for (data, pair), labels in zip(pairs, record["primary"], strict=True):
        key, kind, _, _, stratum, _, _, source = data
        for (size, raw, state, text), label in zip(pair, labels, strict=True):
            if (state == "ok") != (label != "X"):
                raise ValueError("incorrect status")
            clean = norm(text)
            basic = observed(source, raw)
            strict = observed(source, raw, strict=True)
            row = {
                "id": key + ":" + size,
                "key": key,
                "domain": kind,
                "layer": stratum,
                "model": size,
                "label": label,
                "source": source,
                "claim": text,
                "status": state,
                "copy": clean == norm(source),
                "short": bool(clean) and 10 * len(clean) <= 9 * len(norm(source)),
                "normal": basic,
                "strict": strict,
                "local": run_local(source, raw) if size == "small" else None,
            }
            if net:
                before = net.calls
                row["nli"] = observed(source, raw, net=net)
                row["attempts"] = net.calls - before
                if row["attempts"] not in (0, 1):
                    raise ValueError("unexpected additional calls")
            rows.append(row)
    dest = HOME / f"test-{tag}.json"
    if dest.exists() and dest.read_bytes() != canonical(rows):
        raise ValueError("unexpected policy drift")
    dest.write_bytes(canonical(rows))
    meta = {
        "version": __version__,
        "calls": net.calls if net else 0,
        "skipped": net.skipped if net else 0,
        "tokens": net.tokens if net else 0,
        "ms": quantiles(net.ns) if net and net.ns else None,
        "identity": sha(dest.read_bytes()),
    }
    f = HOME / f"{tag}-telemetry.json"
    if f.exists():
        meta["ms"] = load(f)["ms"]
        if meta != load(f):
            raise ValueError("verify the installed version")
    else:
        f.write_bytes(canonical(meta))
    print(tag, len(rows), meta, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", type=Path)
    run(p.parse_args().model)
