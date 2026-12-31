"""Local-only evidence forms. No service decisions or system prompts in these packets."""

import argparse
import json
import random
from pathlib import Path

from meeting_agent.studio import intelligence
from meeting_agent.studio.gateway import AgentError
from scripts.public_eval import panelists_generation as trial
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = trial.src.HOME / "generation"
MODES = ("prior", "action", "extract", "fixed")
# Only calibration examples. Never included in the quality comparison.
CONTROLS = [
    (
        "哪一方负责哪项工作？",
        [("甲", "由乙方维修照明，后续检查还没有指定单位。"), ("乙", "维修计划仍在等审批。")],
        [
            (1, "乙方维修照明。", "A"),
            (1, "甲方承接了照明维修。", "S"),
            (1, "检查已有指定单位。", "O"),
        ],
    ),
    (
        "措施和结果之间有什么关系？",
        [("甲", "仓库调整了出货时间。"), ("乙", "同期工单减少，原因尚在核实。")],
        [
            (2, "工单减少的原因还未确定。", "A"),
            (2, "出货时间调整使工单减少。", "C"),
            (1, "仓库把出货时间提前了。", "O"),
        ],
    ),
]


def first(size, arm):
    path = HOME / f"cross-{size}-{arm}.json"
    data = load(path)
    blocks = [
        load(path.with_name(f"{path.stem}-{i}.json")) for i in range(0, len(data), trial.wire.BATCH)
    ]
    require(data == [v for block in blocks for v in block["rows"]], "changed batches")
    require([v["key"] for v in data] == [r[0] for r in trial.rows()], "pairing")
    require(
        all(
            len(r["tokens"]) == r["output"] <= 420 and r["stream"] == sha(canonical(r["tokens"]))
            for r in data
        ),
        "tokens",
    )
    return data, dict(
        input=sum(v["input"] for v in data),
        output=sum(v["output"] for v in data),
        ms=round(sum(b["ms"] for b in blocks)),
        stream=sha(path.read_bytes()),
    )


def decode(text, data, mode):
    try:
        raw = json.loads(text)
        if mode in ("extract", "action"):
            raw = trial.gen.project(raw, data["turns"], extract=mode == "extract")
        if not isinstance(raw, dict) or set(raw) != {"items"}:
            raise AgentError("invalid_response")
        return intelligence._validated(
            raw["items"], intelligence.Statement, {ref: None for ref, *_ in data["turns"]}, 8
        )
    except (ValueError, AgentError):
        return None


def bundle():
    trial.check()
    unique, pack, costs = {}, {}, {}
    for size in trial.wire.SIZES:
        for arm in trial.ARMS:
            data, costs[size + "-" + arm] = first(size, arm)
            for i, (row, response) in enumerate(zip(trial.rows(), data, strict=True)):
                modes = ("prior", "fixed") if arm == "prior" else ("action", "extract")
                for mode in modes:
                    body = trial.payload(row)
                    raw = (
                        canonical(trial.fixed(row)).decode()
                        if mode == "fixed"
                        else response["text"]
                    )
                    items = decode(raw, body, mode)
                    codes = []
                    for item in items or []:
                        key = sha(canonical([i, sorted(item["refs"]), item["text"]]))
                        unique[key] = (i, item)
                        codes.append(key)
                    pack.setdefault(mode, []).append(
                        dict(payload=body, raw=raw, items=items, ids=codes)
                    )
    order = {k: i for i, k in enumerate(sorted(unique))}
    for samples in pack.values():
        for sample in samples:
            sample["ids"] = [order[k] for k in sample["ids"]]
    return [unique[k] for k in sorted(unique)], pack, costs


def form(keys, seed, selected=None):
    require(sha(keys.read_bytes()) == trial.check()["keys"], "key facts")
    topics = []
    for row, pair in zip(trial.rows(), load(keys), strict=True):
        topics.append([trial.src.question(row), row[-1], [a[1] for a in pair], []])
    items, _, _ = bundle()
    for uid, (index, item) in enumerate(items):
        if selected is None or uid in selected:
            topics[index][3].append([uid, ",".join(item["refs"]), item["text"]])
    rng = random.Random(seed)
    if selected is None:
        for j, (question, turns, examples) in enumerate(CONTROLS):
            topics.append(
                [
                    question,
                    turns,
                    [],
                    [[-1 - 3 * j - i, "t" + str(t), s] for i, (t, s, _) in enumerate(examples)],
                ]
            )
    rng.shuffle(topics)
    order = []
    out = []

    def emit(record):
        uid, refs, claim = record
        order.append(uid)
        out.append(f"{len(order)} [{refs}] {claim}")

    for question, turns, facts, cards in topics:
        if not cards:
            continue
        rng.shuffle(cards)
        out.extend(
            ["", "题 " + question]
            + [f"t{i} {speaker} {text}" for i, (speaker, text) in enumerate(turns, 1)]
        )
        out.append("关键点 " + " / ".join(facts))
        for record in cards:
            emit(record)
    if selected is None:
        for uid in rng.sample(range(len(items)), 12):
            index, item = items[uid]
            row = trial.rows()[index]
            out.extend(
                ["", "题 " + trial.src.question(row)]
                + [f"t{i} {speaker} {text}" for i, (speaker, text) in enumerate(row[-1], 1)]
            )
            out.append("关键点 " + " / ".join(v[1] for v in load(keys)[index]))
            emit([uid, ",".join(item["refs"]), item["text"]])
    return "\n".join(out), order


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    args = cli.parse_args()
    for name, seed in (("left", 2001), ("right", 2002)):
        material, sequence = form(args.folder / "keys.json", seed)
        save(args.folder / (name + ".json"), sequence)
        (args.folder / (name + ".txt")).write_text(material)
        print(name, len(sequence))
