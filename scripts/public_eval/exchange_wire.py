"""Same short, consecutive exchanges for both prompts. All first responses are immutable."""

import argparse
import copy
import json
import os
import time
from pathlib import Path

from meeting_agent.studio.exchange_prompt import SYNTHESIS, applies
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import POLICY, QUESTION, Statement, _validated
from scripts.public_eval.blind_model import MODEL, checked4, digest_run
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.exchange_inputs import HOME, SAMPLE, key
from scripts.public_eval.semantic_runner import save

BATCH = 8
LOCK = PUBLIC / "exchange-freeze.json"
GRADE = PUBLIC / "exchange-readings.json"
ROOT = Path(__file__).resolve().parents[2]
ARMS = ("prior", "joint")

# Keep development round zero reproducible without using it in blind evaluation.
ORIGINAL = """
按 question 归纳这几轮交流。先区分具体的发言人、提问和回应、所谈的机构与实际执行者。不能把问题里的假设当成事实，不能把个人意见归给别人或写成共同决定。若说话人身份不明，保留发言标签。代词所指不清就不要推断。
每个保留的事实都要有能直接支持它的引文。给出一条简短纪要，涉及不同发言时用分句区分，refs 覆盖各分句，按发言顺序列出。原话只说同时、先后、计划、相关或有条件时，不能写成因果、完成或确定生效。若没有说明因果，可以只写有依据的事项。数字、范围、主体、否定及前提保持不变。
只输出 {"items":[{"text":"一条简短纪要","refs":["t1","t2"]}]}。没有足够材料回答就输出 {"items":[]}。引用 ID 以实际材料为准。"""


def dest_name(stage, arm):
    return "joint2" if arm == "joint" and stage == "dev" else arm


SIZES = ("small", "large")
QUESTIONS = (
    "请结合这几轮发言，概括各方分别提到什么，涉及谁的工作或意见？请只写一条简短纪要。",
    "请结合前后发言，概括所讨论事项之间的关系，说明有依据的原因或条件。只写一条简短纪要。",
)


def question(row):
    return QUESTIONS[int(key("ask/" + row[0])[:8], 16) % 2]


def source(stage):
    path = HOME / (stage + ".json")
    if sha(path.read_bytes()) != load(SAMPLE)["groups"][stage]["input"]:
        raise ValueError("new roster")
    return load(path)


def payload(row):
    return {
        "question": question(row),
        "turns": [[f"t{i}", who, text] for i, (who, text) in enumerate(row[-1], 1)],
        "meeting_date": None,
        "timezone": None,
    }


def instruction(arm):
    return POLICY + (SYNTHESIS if arm == "joint" else QUESTION)


def encode(tok, small, data, arm):
    user = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if "<|" in user or "[INST]" in user:
        raise ValueError("reserved token")
    system = instruction(arm)
    if small:
        msg = tok.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
    else:
        msg = f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n"
    return tok.encode(msg, add_special_tokens=False)


def decode(n, text):
    try:
        r = json.loads(text)
        if not isinstance(r, dict) or set(r) != {"items"}:
            return "format", [], None
        items = _validated(r["items"], Statement, {f"t{i}": None for i in range(1, n + 1)}, 8)
        if not items:
            return "empty", [], None
        if len(items) != 1:
            return "multiple", [], None
        item = items[0]
        if not item["text"].strip() or "<|" in item["text"]:
            return "format", [], None
        return "ok", [int(s[1:]) for s in item["refs"]], item["text"]
    except (TypeError, ValueError, AgentError, KeyError):
        return "format", [], None


def freeze_check():
    spec = load(LOCK)
    if spec["batch"] != BATCH:
        raise ValueError("batch mismatch")
    for name, digest in spec["files"].items():
        p = (ROOT / name).resolve()
        if not p.is_relative_to(ROOT) or sha(p.read_bytes()) != digest:
            raise ValueError("modified " + name)
    return spec


def generate(stage, size):
    if stage == "test":
        freeze_check()
    if any(os.getenv(k) != "1" for k in ("TRANSFORMERS_OFFLINE", "HF_HUB_OFFLINE")):
        raise ValueError("local only")
    import mlx.core as mx
    from mlx_lm import batch_generate
    from mlx_lm.models.cache import make_prompt_cache
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    samples = source(stage)
    model, tok = checked_model(MODEL) if size == "small" else checked4()
    mx.set_cache_limit(160 * 1024**2)
    for arm in ARMS:
        name = dest_name(stage, arm)
        dest = HOME / f"{stage}-{size}-{name}.json"
        seq = [encode(tok, size == "small", payload(row), arm) for row in samples]
        if max(map(len, seq)) > 1800 or not all(
            applies(question(row), len(row[-1])) for row in samples
        ):
            raise ValueError("prompt or eligibility drift")
        prefix = os.path.commonprefix([*seq, encode(tok, size == "small", {}, arm)])
        if not 100 <= len(prefix) < min(map(len, seq)):
            raise ValueError("invalid shared prompt")
        cache = make_prompt_cache(model)
        tick = time.perf_counter()
        mx.eval(model.model(mx.array([prefix]), cache=cache))
        warm = time.perf_counter() - tick
        out = []
        for i in range(0, len(seq), BATCH):
            group = seq[i : i + BATCH]
            stamp = sha(canonical(group))
            target = HOME / f"{stage}-{size}-{name}-{i}.json"
            if not target.exists():
                if dest.exists():
                    raise ValueError("missing provenance")
                start = time.perf_counter()
                batch = batch_generate(
                    model,
                    tok,
                    [v[len(prefix) :] for v in group],
                    prompt_caches=[copy.deepcopy(cache) for _ in group],
                    max_tokens=210,
                    verbose=False,
                    return_token_ids=True,
                    sampler=make_sampler(temp=0),
                    completion_batch_size=BATCH,
                    prefill_batch_size=BATCH,
                )
                block = [
                    {
                        "key": samples[i + j][0],
                        "text": t,
                        "input": len(tokens),
                        "output": len(b),
                        "prefix": len(prefix),
                    }
                    for j, (tokens, t, b) in enumerate(
                        zip(group, batch.texts, batch.token_ids, strict=True)
                    )
                ]
                save(
                    target,
                    {
                        "input": stamp,
                        "rows": block,
                        "ms": round(
                            1000 * (time.perf_counter() - start + (warm if i == 0 else 0)), 3
                        ),
                    },
                )
            old = load(target)
            if old["input"] != stamp or any(x.offset != len(prefix) for x in cache):
                raise ValueError("changed shared state")
            out.extend(old["rows"])
            print(stage, size, arm, len(out), len(seq), old["ms"], flush=True)
        if [r["key"] for r in out] != [r[0] for r in samples]:
            raise ValueError("order drift")
        save(dest, out)


def panel(stage):
    samples = source(stage)
    streams = {
        f"{n}-{a}": load(HOME / f"{stage}-{n}-{dest_name(stage, a)}.json")
        for n in SIZES
        for a in ARMS
    }
    for v in streams.values():
        if [r["key"] for r in v] != [r[0] for r in samples]:
            raise ValueError("unpaired")
    result = []
    for i, row in enumerate(samples):
        candidates = []
        for name, stream in streams.items():
            data = stream[i]["text"]
            status, refs, t = decode(len(row[-1]), data)
            candidates.append((name, data, status, refs, t))
        candidates.sort(key=lambda c: key("blind-dual/" + row[0] + c[0]))
        result.append((row, candidates))
    return {k: digest_run(v) for k, v in streams.items()}, result


def masked(stage):
    unique = {}
    for row, items in panel(stage)[1]:
        for _, _, status, refs, t in items:
            if status == "ok":
                k = sha(canonical([row[0], sorted(refs), t]))
                unique[k] = {"key": k, "turns": row[-1], "refs": sorted(refs), "claim": t}
    return [unique[k] for k in sorted(unique)]


def display(stage):
    for i, (row, items) in enumerate(panel(stage)[1], 1):
        values = []
        given = {}
        for _, _, state, refs, t in items:
            code = tuple(sorted(refs)), t
            if state != "ok":
                values.append("∅")
            elif code in given:
                values.append("=" + str(given[code]))
            else:
                given[code] = len(values) + 1
                values.append("".join(map(str, code[0])) + " " + t)
        print(
            json.dumps(
                [
                    i,
                    "角色" if question(row) == QUESTIONS[0] else "关系",
                    *[str(i) + " " + who + " " + v for i, (who, v) in enumerate(row[-1], 1)],
                    values,
                ],
                ensure_ascii=False,
            )
        )


def lock(stage):
    signatures, pairs = panel(stage)
    data = load(HOME / f"{stage}-main.json")
    tags = data["labels"]
    anchors = data["evidence"]
    if len(tags) != len(pairs):
        raise ValueError("length")
    notes = {}
    for i, ((row, candidates), codes) in enumerate(zip(pairs, tags, strict=True)):
        given = {}
        if len(codes) != 4 or not set(codes) <= set("ATCSOUX"):
            raise ValueError("invalid tag")
        for j, ((_, _, status, refs, t), label) in enumerate(zip(candidates, codes, strict=True)):
            idx = str(4 * i + j + 1)
            code = tuple(sorted(refs)), t
            if (label == "X") != (status != "ok") or (code in given and given[code] != label):
                raise ValueError("inconsistent answer " + idx)
            given[code] = label
            if label in "TSCOU":
                item = anchors[idx]
                if not (
                    len(item) == 3
                    and item[0] in ("D", "I", "U")
                    and (item[0] == "U") == (label == "U")
                    and item[1]
                    and all(1 <= int(k) <= len(row[-1]) for k in item[1])
                    and len(item[2]) >= 4
                ):
                    raise ValueError("untraceable " + idx)
                notes[idx] = item[:2]
    if set(notes) != set(anchors):
        raise ValueError("unexpected notes")
    record = {
        "input": load(SAMPLE)["groups"][stage]["input"],
        "generations": signatures,
        "labels": tags,
        "basis": notes,
    }
    save(GRADE if stage == "test" else HOME / "dev-readings.json", record)
    print("locked", len(pairs) * 4)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("dev", "test"))
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--generate", choices=SIZES)
    action.add_argument("--display", action="store_true")
    action.add_argument("--lock", action="store_true")
    args = p.parse_args()
    if args.generate:
        generate(args.stage, args.generate)
    elif args.display:
        display(args.stage)
    else:
        lock(args.stage)
