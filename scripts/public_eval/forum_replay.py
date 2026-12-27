"""Recreate pre-upgrade import receipts on known documents, including one content-control exception."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from meeting_agent.studio.word_import import MIME
from scripts.public_eval.field_archive import OUT
from scripts.public_eval.forum_archive import BASE, entries
from scripts.public_eval.word_archive import BASE as PREVIOUS
from scripts.public_eval.word_archive import cached, documents, reference
from scripts.public_eval.word_eval import API, compact


def exercise(exe, client, filename, folder, e):
    packet = (
        client.post(
            API + "/imports/word", content=cached(e, base=folder), headers={"Content-Type": MIME}
        )
        .raise_for_status()
        .json()
    )
    # The confirmation uses ordinary import. Candidates are left unselected.
    source = {
        "title": filename,
        "parts": [
            {
                "name": filename + ".docx",
                "format": "word_text",
                "content": json.dumps(packet, ensure_ascii=False, separators=(",", ":")),
            }
        ],
    }
    plan = client.post(API + "/imports/preview", json=source).raise_for_status().json()
    if plan["parts"][0]["word"].get("sections"):
        raise ValueError("unexpected automatic section")
    same_control = 0
    if filename == "forum-4":
        doc = reference(exe, e, base=folder)
        direct = [compact(p) for p in doc["plain"] if compact(p)]
        independent = [compact(p) for p in doc["controls"]]
        actual = [compact(b["text"]) for b in packet["blocks"]]
        if len(independent) != 1 or len(direct) != 192 or actual != independent + direct:
            raise ValueError("content-control title or following body changed")
        same_control = len(actual)
    return plan["preview_hash"], len(packet.get("candidates", [])), same_control


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python", type=Path)
    parser.add_argument("label", choices=["initial", "current"])
    args = parser.parse_args()
    destination = OUT / "forum"
    destination.mkdir(parents=True, exist_ok=True)
    freeze = destination / "receipts.json"
    signatures = {}
    stats = Counter()
    with TemporaryDirectory() as tmp:
        config = Settings(
            _env_file=None,
            provider="fake",
            api_tokens={},
            data_dir=Path(tmp),
            retrieval_mode="bm25",
            jev_mode="off",
        )
        with TestClient(create_app(config, FakeModel(), offline=True)) as client:
            for root, files in ((PREVIOUS, list(documents())), (BASE, entries())):
                for entry in files:
                    name = entry["id"]
                    mark, proposed, controls = exercise(args.python, client, name, root, entry)
                    signatures[name] = mark
                    stats.update(files=1, suggestions=proposed, adjusted_paragraphs=controls)
                    if root == PREVIOUS:
                        stats["prior_suggestions"] += proposed
            if client.get(API + "/library").raise_for_status().json()["meetings"]:
                raise ValueError("preview persisted")
    if args.label == "initial":
        payload = json.dumps(signatures, indent=2, sort_keys=True) + "\n"
        if freeze.exists() and freeze.read_text() != payload:
            raise SystemExit("frozen 1.33 receipts changed")
        freeze.write_text(payload)
    else:
        initial = json.loads(freeze.read_text())
        if initial.keys() != signatures.keys():
            raise ValueError("source set changed")
        stats["matched"] = sum(v == initial[k] for k, v in signatures.items())
        (destination / "plain.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(stats)


if __name__ == "__main__":
    main()
