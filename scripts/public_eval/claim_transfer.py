"""Build a separate paired local-generation diagnostic from later public meetings."""

import argparse
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data/local/inquiry-1227"
EXTRA = """遇到如果、除非、尚未、可能、建议等限定词，把限定词连同约束对象一起保留。请勿扩大发言人的范围或把预测改成事实。难以简写时可以保留原句。"""


def select():
    import re
    from collections import Counter

    from scripts.public_eval.claim_cases import CLEAN, LABEL, changes, sources

    known = {s for _, _, _, s, _ in json.loads((WORK / "pairs.json").read_text())}
    pool = []
    for group, oid, raw in sources(Counter()):
        if group != "review":
            continue
        started = False
        for i, line in enumerate(raw.splitlines()):
            if LABEL.fullmatch(line):
                started = True
                continue
            if not started or line.startswith(("#", ">", "-", " ", "*")):
                continue
            for j, s in enumerate(re.split(r"[。！]", line)):
                s = s.strip()
                if not CLEAN.fullmatch(s) or s in known:
                    continue
                for name, _ in changes(s):
                    key = hashlib.sha256(f"second:{oid}:{i}:{j}:{s}:{name}".encode()).hexdigest()
                    pool.append((key, name, oid, s))
    groups = Counter()
    used = set()
    rows = []
    for key, name, oid, s in sorted(pool):
        if oid in used or s in known or groups[name] >= 10:
            continue
        used.add(oid)
        known.add(s)
        rows.append([key, s])
        groups[name] += 1
    if len(rows) != 40:
        raise ValueError("unexpected sample")
    save(rows, "transfer")


def save(rows, name):
    path = WORK / (name + ".json")
    value = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    if path.exists() and path.read_text() != value:
        raise ValueError("preserve the earlier round")
    path.write_text(value)
    print(name, len(rows), hashlib.sha256(value.encode()).hexdigest(), flush=True)


def generate():
    from scripts.public_eval.claim_local import MODEL, POLICY, hash_file

    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("offline only")
    if (
        hash_file(WORK / "transfer.json")
        != "ac51005bd3a9b5b52ad6949a7410e6be295658f086602fe940cbe6c958847ee0"
    ):
        raise ValueError("wrong sample")
    from mlx_lm import generate as complete
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    model, tok = checked_model(MODEL)
    blind = []
    for i, (key, text) in enumerate(json.loads((WORK / "transfer.json").read_text()), 1):
        group = []
        for policy in (POLICY, POLICY + EXTRA):
            prompt = tok.apply_chat_template(
                [
                    {"role": "system", "content": policy},
                    {"role": "user", "content": json.dumps({"发言": text}, ensure_ascii=False)},
                ],
                tokenize=False,
                enable_thinking=False,
                add_generation_prompt=True,
            )
            answer = complete(
                model,
                tok,
                prompt=prompt,
                max_tokens=90,
                sampler=make_sampler(temp=0),
                verbose=False,
            )
            group.append(answer.strip())
        if flipped(key):
            group.reverse()
        blind.append([key, text, *group])
        if i % 10 == 0:
            print(i, flush=True)
    save(blind, "paired")


def flipped(key):
    return int(hashlib.sha256(("order:" + key).encode()).hexdigest(), 16) % 2


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--generate", action="store_true")
    generate() if p.parse_args().generate else select()
