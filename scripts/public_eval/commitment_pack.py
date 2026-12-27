"""Build de-identified, unlabelled public lines before offline comparison."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from meeting_agent.studio.masking import DisclosureMask
from scripts.public_eval.bootstrap import weights
from scripts.public_eval.commitment_sample import DEST, inventory
from scripts.public_eval.heading_archive import LABEL, sources


def main():
    selected, _ = inventory()
    positions = {(o, i): key for key, (_, _, o, i) in selected.items()}
    packed = {}
    for _, oid, body in sources(Counter()):
        raw = body.splitlines()
        names = {
            m[1].strip() for line in raw if (m := LABEL.fullmatch(line)) and len(m[1].strip()) >= 2
        }
        guard = DisclosureMask([{"speaker": n, "text": ""} for n in names], "", "", [])
        for i, line in enumerate(raw, 1):
            if key := positions.get((oid, i)):
                masked = re.sub(r"〔成员[A-Z]+〕", "某", guard.text(line))
                packed[key] = re.sub(r"[A-Za-z]+(?:\s+[A-Za-z]+){0,4}\b", "X", masked)
    if len(packed) != 500:
        raise ValueError("incomplete source sample")
    data = json.dumps(packed, ensure_ascii=False, sort_keys=True).encode()
    _, rev, files = weights("qwen")
    info = {
        "revision": rev,
        "hashes": {Path(k).name: v for k, v in files.items()},
        "input": hashlib.sha256(data).hexdigest(),
    }
    for name, blob in (("local-lines", data), ("local-model", json.dumps(info).encode())):
        path = DEST / (name + ".json")
        if path.exists():
            if path.read_bytes() != blob:
                raise ValueError("public-only evaluation input mismatch")
        else:
            with path.open("xb") as f:
                path.chmod(0o600)
                f.write(blob)
    print(len(packed), "prepared, no prediction labels supplied")


if __name__ == "__main__":
    main()
