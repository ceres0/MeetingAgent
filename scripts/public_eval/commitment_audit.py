"""Reconstruct two post-selection audits. Export counts only, never actual quotations."""

import argparse
import hashlib
import json
from collections import Counter

from scripts.public_eval.commitment_eval import DEST, cases, local_minutes, material, sources

SAMPLES = {
    "bounded": (
        "dev",
        60,
        "18dde7647a4517a85eeb62d97bfd18932956e6b8a17ba43e6ceb2ad73c33af88",
        "PGIIGCNCICPGGGCCIINPDGIGGGRGCDGGPIDGGGIIIRGCGCGICIGIIIIICCRR",
    ),
    "final": (
        "review",
        80,
        "e80d50b5fc21408555b763b99910cd4f39ba345bb57a777d475b2cb7a0af65c2",
        "GICGRGGGGGRCDCGNGGRCCCGGNDRGDCIRGCGCGCCGGCRGGCCIRDCGGGGGRGGNICRGGDRGDICCGRGNGGDC",
    ),
}


def audit(name):
    split, count, digest, labels = SAMPLES[name]
    used = cases()
    candidates = []
    for section, oid, body in sources(Counter()):
        if section != split:
            continue
        doc = material(body)
        avoid = {line for _, line, _ in used[oid]}
        positions = {t["id"]: t["source_line"] for t in doc["turns"]}
        for cue in local_minutes(doc).get("followup_cues", ()):
            line = positions[cue["ref"]]
            if line not in avoid:
                key = hashlib.sha256((oid + "/" + str(line)).encode()).hexdigest()
                candidates.append((key, oid))
    sample = sorted(candidates)[:count]
    signature = hashlib.sha256("".join(k for k, _ in sample).encode()).hexdigest()
    if signature != digest or len(labels) != count or len(set(sample)) != count:
        raise ValueError("unexpected inspection order")
    return {
        "split": split,
        "scope": len(candidates),
        "inputs": signature,
        "files": len({o for _, o in sample}),
        "labels": dict(Counter(labels)),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", choices=SAMPLES)
    a = p.parse_args()
    results = audit(a.name)
    (DEST / ("audit-" + a.name + ".json")).write_text(
        json.dumps(results, sort_keys=True, indent=2) + "\n"
    )
    print(results)
