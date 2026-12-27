"""Actual local minutes preflight, including documents too large for one analysis operation."""

import argparse
import json
from collections import Counter
from types import SimpleNamespace

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import ToolRequest, prepare
from scripts.public_eval.heading_archive import DEST, LABEL, sources
from scripts.public_eval.heading_mask import fold, legacy


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=["initial", "final"])
    args = p.parse_args()
    api = SimpleNamespace(available=True, endpoint="local", models=["fixture"], provider="fixture")
    stats = Counter()
    for _, _, body in sources(Counter()):
        d = {**legacy(body), "meeting_id": "local-only"}
        payload = ToolRequest(
            tool="minutes",
            mask_sensitive=True,
            model="fixture",
            source_revision=d["source_revision"],
            base_revision=0,
        )
        try:
            plan = prepare(d, payload, api, "test")
        except AgentError as e:
            if e.code != "document_too_long":
                raise
            stats["too_long"] += 1
            continue
        preview = plan.preview["disclosure"]["turns"]
        if preview != [row for window in plan.windows for row in window]:
            raise ValueError("shown content differs")
        stats["files"] += 1
        for t, rendered in zip(d["turns"], preview, strict=True):
            raw = t["quote"].strip()
            if not raw.startswith("### "):
                continue
            k = "marked" if LABEL.fullmatch(raw) else "unmarked"
            name = raw[4:].rstrip(":：").strip()
            stats[k] += 1
            stats[k + "_visible"] += int(fold(name) in fold(rendered[2]))
    DEST.mkdir(parents=True, exist_ok=True)
    (DEST / ("preflight-" + args.stage + ".json")).write_text(
        json.dumps(stats, indent=2, sort_keys=True) + "\n"
    )
    print(stats)


if __name__ == "__main__":
    main()
