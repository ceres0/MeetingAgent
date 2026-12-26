"""Offline MLX replay of reviewed source snippets. No hosted API or app data is used."""

import argparse
import json
import os
import time
from pathlib import Path

from meeting_agent.storage import _json
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from scripts.public_eval.collect import HOME, sha
from scripts.public_eval.live_compare import RUNS, Excerpt, doc_for


class OnDevice:
    available = True
    provider = "MLX"
    endpoint = "local"
    models = ["Qwen3-1.7B-4bit"]

    def __init__(self):
        from mlx_lm import load

        path = HOME / "models/qwen"
        if (
            sha(path / "model.safetensors")
            != "0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f"
        ):
            raise ValueError("expected pinned MLX weights")
        self.model, self.tok = load(str(path), tokenizer_config={"trust_remote_code": False})

    def complete(self, model, system, payload, tokens):
        from mlx_lm import generate as complete
        from mlx_lm.sample_utils import make_sampler

        prompt = self.tok.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": _json(payload)}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        answer = complete(
            self.model,
            self.tok,
            prompt=prompt,
            max_tokens=min(tokens, 420),
            sampler=make_sampler(temp=0.0),
            verbose=False,
        )
        try:
            raw = json.loads(answer)
            if not isinstance(raw, dict):
                raise ValueError("object expected")
        except ValueError:
            raise AgentError("invalid_response") from None
        return raw, len(self.tok.encode(prompt)) + len(self.tok.encode(answer))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("packet", type=Path)
    p.add_argument("--run", required=True)
    p.add_argument(
        "--variant",
        choices=["current", "concise", "verbatim", "selective", "direct", "precise", "single"],
        default="current",
    )
    args = p.parse_args()
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        p.error("set both model libraries offline")
    path = RUNS.parent / "mlx" / args.run
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    from meeting_agent.studio import intelligence as intel
    from scripts.public_eval.prompts import CONCISE, SELECTIVE, VERBATIM, verify

    if args.variant == "concise":
        intel.QUESTION = CONCISE
    if args.variant in {"direct", "precise", "single"}:
        from scripts.public_eval import prompts

        intel.QUESTION = getattr(prompts, args.variant.upper())
    gateway = OnDevice()
    for r in json.loads(args.packet.read_text()):
        e = Excerpt.model_validate(r)
        doc = doc_for(e)
        req = ToolRequest(
            question=e.question,
            source_revision=doc["source_revision"],
            base_revision=0,
            tool="ask",
            model=gateway.models[0],
        )
        started = time.monotonic()
        try:
            plan = prepare(doc, req, gateway, "independent")
            if args.variant in {"verbatim", "selective"}:
                strict = args.variant == "verbatim"
                raw, count = gateway.complete(
                    req.model,
                    intel.POLICY + (VERBATIM if strict else SELECTIVE),
                    {
                        "meeting_date": None,
                        "timezone": None,
                        "question": req.question,
                        "turns": plan.windows[0],
                    },
                    1600,
                )
                items = verify(raw, {t["id"]: t for t in plan.turns}, require_quote=strict)
                result = {"items": items, "tokens": count, "insufficient": not items}
            else:
                result = generate(gateway, doc, req, plan, lambda _: None)
        except AgentError as exc:
            result = {"error": exc.code}
        item = {"case": e.case, "answer": result, "seconds": round(time.monotonic() - started, 3)}
        with (path / (e.case + ".result.json")).open("x", encoding="utf-8") as f:
            json.dump(item, f, ensure_ascii=False)
        print(e.case, item["seconds"], result.get("error", "ok"), flush=True)


if __name__ == "__main__":
    main()
