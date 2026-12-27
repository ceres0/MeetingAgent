"""Frozen real-generation harness: one excerpt, two offline models, no labels or requests."""

import argparse
import hashlib
import json
import os
import time

from meeting_agent.studio.intelligence import POLICY, QUESTION
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.claim_local import MODEL
from scripts.public_eval.pair_prompt import CONDENSE

REV = "50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b"
Q4 = {
    "model.safetensors": "2a73c6c248601ab904e035548abd8e6abb65ea27dcb5f342fb0a8910eb44173f",
    "config.json": "574349e5a343236546fda55e4744a76e181f534182d7dc60ff1bad7e7a502849",
    "model.safetensors.index.json": "388d811b8b7c2608dd04cce1bcb04a8bf715d19b42790894e6d3427ff429a777",
    "special_tokens_map.json": "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd",
    "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
    "tokenizer_config.json": "4397cc477eb6d79715ccd2000accd6b3531928f30029665832fa1b255f24d2b9",
}
ASK = "发言人表达的核心信息是什么？请改写成一句简短的中文纪要，尽量压缩，保留关键事实、条件和语气。"
CHECK = "如果评审通过，我们会在周三提交试点报告；现在还没有获批。"


def checked4():
    root = WORK / "q4"
    if {f.name for f in root.iterdir()} != Q4.keys():
        raise ValueError("unexpected assets")
    for name, stamp in Q4.items():
        p = root / name
        if not p.is_file() or p.is_symlink():
            raise ValueError("unexpected asset type")
        with p.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != stamp:
                raise ValueError("changed local asset")
    from mlx_lm import load as mlx_load

    return mlx_load(
        str(root.resolve()), tokenizer_config={"trust_remote_code": False, "local_files_only": True}
    )


def prompt(tok, text, small, extra=""):
    payload = {
        "meeting_date": None,
        "timezone": None,
        "question": ASK,
        "turns": [["t1", None, text]],
    }
    user = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    system = POLICY + QUESTION + extra
    if small:
        return tok.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
    # Text-only Instruct 2507 format, without loading any external code/template.
    return f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n"


def digest_run(rows):
    return sha(
        json.dumps(
            [(v["key"], v["text"]) for v in rows], ensure_ascii=False, separators=(",", ":")
        ).encode()
    )


def inputs(stage):
    if stage == "smoke":
        return [("synthetic", CHECK)]
    p = WORK / (stage + ".json")
    if stage in {"support", "retest"}:
        record = load(PUBLIC / f"{stage}-sample.json")
    elif stage == "business":
        record = load(PUBLIC / "blind-business-files.json")
    else:
        record = load(PUBLIC / "blind-sample.json")["batches"][stage]
    if sha(p.read_bytes()) != record["input"]:
        raise ValueError("incorrect selection")
    if stage != "pilot":
        prior = "pilot" if stage == "transfer" else "transfer"
        if not (PUBLIC / f"blind-{prior}-review.json").is_file():
            raise ValueError("complete earlier reading first")
    return [(row[0], row[-1]) for row in load(p)]


def run(stage, name):
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("enable offline only")
    if (
        sha((POLICY + QUESTION + ASK).encode())
        != "695c3fa79c350d752772d4dcae6d879b891e8d4e3edfb6574d80835f5ffa5570"
    ):
        raise ValueError("use the pinned generation prompt")
    rows = inputs(stage)
    extra = CONDENSE if stage in {"support", "retest"} else ""
    if (
        extra
        and sha(extra.encode())
        != "915e1f6797ea0686de54a0124972a6a7f222a85b35386e1abf240dd0ed849b80"
    ):
        raise ValueError("unexpected instruction")
    dest = WORK / f"{stage}-{name}.json"
    if dest.exists() and stage != "smoke":
        raise ValueError("preserve first generations")
    from mlx_lm import generate
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    small = name == "small"
    model, tok = checked_model(MODEL) if small else checked4()
    results = []
    for key, text in rows:
        question = prompt(tok, text, small, extra)
        n = len(tok.encode(question, add_special_tokens=False))
        if n > 1200 or "<|im_" in text:
            raise ValueError("unexpected input")
        tick = time.perf_counter()
        raw = generate(
            model, tok, prompt=question, max_tokens=190, sampler=make_sampler(temp=0), verbose=False
        )
        results.append(
            {
                "key": key,
                "text": raw,
                "ms": round((time.perf_counter() - tick) * 1000, 2),
                "in": n,
                "out": len(tok.encode(raw, add_special_tokens=False)),
            }
        )
        if len(results) % 12 == 0:
            print(stage, len(results), flush=True)
    if stage == "smoke":
        print(name, repr(results[0]["text"])[:210], results[0]["ms"])
    else:
        dest.write_text(json.dumps(results, ensure_ascii=False))
        print(stage, len(results), digest_run(results), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=("smoke", "pilot", "transfer", "sealed", "business", "support", "retest")
    )
    parser.add_argument("name", choices=("small", "large"))
    args = parser.parse_args()
    run(args.stage, args.name)
