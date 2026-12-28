"""Run unchanged generation and masked reading on a second, untouched input set."""

import argparse
import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio.entailment import LocalEntailment
from scripts.public_eval import route_generate as generator
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_drafts import Meter, quantiles
from scripts.public_eval.route_replay import observed, run_local
from scripts.public_eval.transfer_inputs import HOME, SAMPLE

GRADE = PUBLIC / "transfer-readings.json"
LOCK = PUBLIC / "transfer-freeze.json"
VERSIONS = {"1.47.0": "baseline", "1.49.0": "failed", "1.50.0": "candidate"}


@contextmanager
def cohort():
    # Isolate the files, not the model or selection methods.
    with patch.multiple(generator, HOME=HOME, SAMPLE_FILE=SAMPLE, GRADE=GRADE, LOCK=LOCK):
        yield


def replay(path):
    version = VERSIONS[__version__]
    record = load(GRADE)
    hashes, pairs = generator.panel()
    if hashes != record["generations"] or load(SAMPLE)["input"] != record["input"]:
        raise ValueError("changed generations")
    net = Meter(LocalEntailment(path)) if version != "failed" else None
    data = []
    for (sample, pair), labels in zip(pairs, record["primary"], strict=True):
        key, kind, _, _, stratum, _, _, src = sample
        for (model, raw, status, text), label in zip(pair, labels, strict=True):
            if (status == "ok") == (label == "X"):
                raise ValueError("invalid reading")
            if version == "failed":
                data.append({"id": key + ":" + model, "outcome": observed(src, raw)[0]})
                continue
            plain = observed(src, raw)
            forced = observed(src, raw, strict=True)
            attempts = net.calls
            optional = observed(src, raw, net=net)
            data.append(
                {
                    "id": key + ":" + model,
                    "key": key,
                    "domain": kind,
                    "layer": stratum,
                    "model": model,
                    "status": status,
                    "label": label,
                    "source": src,
                    "claim": text,
                    "copy": norm(src) == norm(text),
                    "short": bool(norm(text)) and 10 * len(norm(text)) <= 9 * len(norm(src)),
                    "normal": plain,
                    "strict": forced,
                    "local": run_local(src, raw) if model == "small" else None,
                    "nli": optional,
                    "attempts": net.calls - attempts,
                }
            )
    f = HOME / f"test-{version}.json"
    if f.exists() and f.read_bytes() != canonical(data):
        raise ValueError("changed server")
    f.write_bytes(canonical(data))
    info = {"identity": sha(f.read_bytes()), "version": __version__}
    if net:
        info.update(
            calls=net.calls,
            tokens=net.tokens,
            skipped=net.skipped,
            ms=quantiles(net.ns) if net.ns else None,
        )
    dest = HOME / (version + "-telemetry.json")
    if dest.exists():
        earlier = load(dest)
        if net:
            info["ms"] = earlier["ms"]
        if info != earlier:
            raise ValueError("changed usage")
    else:
        dest.write_text(json.dumps(info, sort_keys=True))
    print(version, len(data), info)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", choices=generator.GENERATORS)
    g.add_argument("--display", choices=("p", "q"))
    g.add_argument("--lock", action="store_true")
    g.add_argument("--replay", type=Path)
    a = p.parse_args()
    with cohort():
        if a.generate:
            generator.generate(a.generate)
        elif a.display:
            generator.display(a.display == "q")
        elif a.lock:
            generator.lock()
        else:
            replay(a.replay)
