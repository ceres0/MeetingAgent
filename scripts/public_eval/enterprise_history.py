"""Re-use only public, earlier generated evidence, rebased on the archived 1.43 server."""

import json
from collections import Counter

from scripts.public_eval.blind_read import labeled
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_sources import PUBLIC, load, sha
from scripts.public_eval.blind_sources import WORK as OLD
from scripts.public_eval.blind_wire import replay
from scripts.public_eval.enterprise_archive import WORK, canonical
from scripts.public_eval.pair_generate import BATCHES, digest_answers, records

OLD_STAGES = ("pilot", "transfer", "sealed", "business", "support", "retest")
DOMAINS = {
    "web": "web",
    "pdf": "pdf",
    "business": "issuer",
    "issuers": "issuer",
    "issuer": "issuer",
    "committee": "council",
    "council": "council",
    "year24": "un",
    "year25": "un",
}


def entry(stage, key, slot, domain, name, src, claim, label, raw, state, compact):
    policy, caution = replay(src, raw, compact=compact)
    if state != "ok" and label != "X":
        raise ValueError("invalid judgment")
    return {
        "id": key + ":" + slot,
        "key": key,
        "stage": stage,
        "domain": DOMAINS.get(domain, "community"),
        "status": state,
        "source": src,
        "claim": claim,
        "label": label,
        "model": name,
        "before": policy,
        "notice": caution,
        "copy": norm(src) == norm(claim),
        "short": bool(norm(claim)) and 10 * len(norm(claim)) <= 9 * len(norm(src)),
    }


def single(stage):
    replies = {
        m: {r["key"]: r["text"] for r in load(OLD / f"{stage}-{m}.json")}
        for m in ("small", "large")
    }
    tags = {r[0]: r[1] for r in load(OLD / (stage + ".json"))}
    for _, _, k, s, m, state, t, y in labeled(stage):
        yield entry(
            stage, k, m, tags[k], m, s, t, y, replies[m][k], state, stage in {"support", "retest"}
        )


def doubles(batch):
    locked = load(batch.reviews)
    if digest_answers(batch) != locked["output"]:
        raise ValueError("different prompts")
    for (_, key, domain, model, src, pair), labels in zip(
        records(batch), locked["labels"], strict=True
    ):
        for (arm, packet, state, claim), label in zip(pair, labels, strict=True):
            yield entry(
                batch.name,
                key,
                arm,
                domain,
                model,
                src,
                claim,
                label,
                packet["reply"],
                state,
                arm == "concise",
            )


def save(data, target, summary_path):
    docs = Counter(r["key"] for r in data)
    if set(docs.values()) != {2} or len({r["id"] for r in data}) != len(data):
        raise ValueError("unexpected keys")
    if len({norm(r["source"]) for r in data}) != len(docs):
        raise ValueError("repeated normalized quote")
    output = canonical(data)
    dest = WORK / f"{target}-rows.json"
    if dest.exists() and dest.read_bytes() != output:
        raise ValueError("preserve original server outputs")
    dest.write_bytes(output)
    groups = {}
    for name in sorted({r["domain"] for r in data} | {"all", "retest", "six"}):

        def included(x, name=name):
            if name == "six":
                return x["stage"] == "retest" and x["domain"] == "issuer"
            return name in ("all", x["domain"]) or (name == "retest" and x["stage"] == name)

        rows = [r for r in data if included(r)]
        counts = Counter(r["label"] for r in rows)
        counts.update(
            n=len(rows),
            eligible=sum(
                r["before"] == "pass" and r["status"] == "ok" and not r["copy"] for r in rows
            ),
            miss=sum(r["label"] == "R" and r["before"] == "pass" for r in rows),
            false_stop=sum(r["label"] == "A" and r["before"] != "pass" for r in rows),
            useful=sum(r["label"] == "A" and r["before"] == "pass" and r["short"] for r in rows),
        )
        groups[name] = dict(counts)
    assert sum(v["n"] for k, v in groups.items() if k not in {"all", "retest", "six"}) == len(data)
    result = {"digest": sha(output), "documents": len(docs), "groups": groups}
    if summary_path.exists() and load(summary_path) != result:
        raise ValueError("different baseline or panel")
    summary_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


if __name__ == "__main__":
    rows = [r for stage in OLD_STAGES for r in single(stage)]
    rows.extend(row for batch in BATCHES.values() for row in doubles(batch))
    summary = save(rows, "archive", PUBLIC / "enterprise-history.json")
    assert summary["documents"] == 456 and summary["groups"]["six"]["miss"] == 6
    print(summary["groups"])
