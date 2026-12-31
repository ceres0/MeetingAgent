"""Development-only follow-up on eight earlier discussions. Never touch panelist inputs."""

import argparse
import json
from collections import Counter
from unittest.mock import patch

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import POLICY
from scripts.public_eval import panelists_generation as trial
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.semantic_runner import save

ALTERNATIVE = """
请找出最直接回答 question 的两位发言人的原话。先选发言 refs，再逐字摘取动作所在的连续短语 evidence，最后提取该动作的实际执行者 actor。actor 只能逐字来自发言正文，必须与动作同句，不能填发言人标签。主体省略、代词不明或未指定时填空字符串。不要创造因果关系。不要用提问代替回答。
只输出 {"items":[{"refs":["t2"],"evidence":"连续原话约十五字","actor":"原文中的主体或空字符串"}]}。最多两条。无法回答输出 {"items":[]}。"""
HOME = trial.dev.HOME / "generation"
OUT = PUBLIC / "panelists-pilot.json"


def scores(arm):
    counts = Counter()
    path = HOME / f"cross-small-{arm}.json"
    for row, reply in zip(trial.rows(True), load(path), strict=True):
        turns = trial.payload(row)["turns"]
        counts.update(dict(input=reply["input"], output=reply["output"]))
        try:
            raw = json.loads(reply["text"])
            if arm == "pointer":
                for card in raw["items"]:
                    card["action"] = card["evidence"]
            chosen = trial.gen.project(raw, turns)["items"]
        except (TypeError, ValueError, KeyError, AgentError):
            counts["failed"] += 1
            continue
        counts["answered"] += bool(chosen)
        counts["selected"] += len(chosen)
        for card in raw["items"]:
            cited = [(s, t) for ref, s, t in turns if ref in card["refs"]]
            actor = card["actor"]
            counts["cards"] += 1
            counts["blank"] += not actor
            counts["speaker"] += any(actor == s for s, _ in cited)
            counts["evidence"] += any(card["evidence"] in t for _, t in cited)
            counts["together"] += bool(actor) and any(
                actor in sentence and card["evidence"] in sentence
                for _, t in cited
                for sentence in trial.gen.sentences(t)
            )
    return dict(counts, raw=sha(path.read_bytes()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--generate", action="store_true")
    args = cli.parse_args()
    system = POLICY + ALTERNATIVE
    if args.generate:
        with patch.dict(trial.ARMS, pointer=system):
            trial.record("small", "pointer", development=True)
    result = dict(system=sha(system.encode()), slots=scores("slots"), pointer=scores("pointer"))
    save(OUT, result)
    print(result)
