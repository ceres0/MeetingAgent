"""Fixed Chinese goal-only MLX diagnostic. No transcripts or task rows."""

import json
import os

from scripts.public_eval.claim_local import MODEL, WORK
from scripts.public_eval.inquiry_goals import PROMPTS

CHOICES = (
    (
        "用户希望查看这个主题的哪一次记录？只输出一个字，最早的一次回答早，最近的一次回答近。",
        "早近",
    ),
    (
        "判断需要原始依据还是最新情况。开端、历史缘由和第一次，请输出1。近期状态、当前进度和最后一次，请输出2。只输出一个数字。",
        "12",
    ),
    (
        "根据查询意图，只回答早或近。问起因、背景、最先提出的记录答早。问现状、更新、后来和最近的记录答近。例：最近一次定了什么？近。例：最初由谁提出？早。",
        "早近",
    ),
)


def main():
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("enable offline mode")
    import mlx.core as mx

    from meeting_agent.studio.local_planner import checked_model

    model, tok = checked_model(MODEL)
    data = []
    for system, labels in CHOICES:
        ids = [tok.encode(v, add_special_tokens=False) for v in labels]
        if any(len(t) != 1 for t in ids):
            raise ValueError("unexpected tokenization")
        answers = []
        for pair in PROMPTS:
            for goal in pair:
                prompt = tok.apply_chat_template(
                    [{"role": "system", "content": system}, {"role": "user", "content": goal}],
                    tokenize=False,
                    enable_thinking=False,
                    add_generation_prompt=True,
                )
                logits = model(mx.array([tok.encode(prompt, add_special_tokens=False)]))[0, -1]
                result = logits[mx.array([v[0] for v in ids])].astype(mx.float32).tolist()
                answers.append(round(result[0] - result[1], 4))
        data.append(answers)
        print(answers, sum((n > 0) == (i % 2 == 0) for i, n in enumerate(answers)), flush=True)
    (WORK / "votes.json").write_text(json.dumps(data))


if __name__ == "__main__":
    main()
