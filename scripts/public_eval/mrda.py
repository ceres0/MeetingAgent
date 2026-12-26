"""Read public ICSI manual segments, then align MRDA self-inclusive commitment tags.

Use lexical word IDs for projection. No dialogue act information or reference
summaries enter the application. Do not open the separately licensed ASR files.
"""

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from scripts.public_eval.collect import HOME, sha
from scripts.public_eval.sources import DATA, SPLITS, Record, lines

CHECKSUM = "e4ab79a8b638bdd29121d744c452c680fe23791e406ffe5125e2f5b118923439"
URL = "https://groups.inf.ed.ac.uk/ami/ICSICorpusAnnotations/ICSI_plus_NXT.zip"
FILE = DATA / "ICSI_plus_NXT.zip"
ID = "{http://nite.sourceforge.net/}id"
DATASET = HOME / "mrda-segments"
PARTITIONS = ("train", "dev", "test", "external")
CC = re.compile(r"(?<![a-z])cc(?![a-z])")


def word_indexes(item, ids):
    result = []
    for span in item:
        keys = re.findall(r"id\(([^)]+)\)", span.get("href", ""))
        if not keys:
            continue
        result.extend(range(ids[keys[0]], ids[keys[-1]] + 1))
    return result


def channel(zf, stem, names):
    words = ET.fromstring(zf.read(f"ICSIplus/Words/{stem}.words.xml"))
    ids = {w.get(ID): i for i, w in enumerate(words)}
    attr = [w.text.strip() if w.tag == "w" and w.text else "" for w in words]
    owner = {}
    rows = []
    stats = Counter()
    for segment in ET.fromstring(zf.read(f"ICSIplus/Segments/{stem}.segs.xml")):
        indexes = [i for i in word_indexes(segment, ids) if attr[i]]
        stats["segments"] += 1
        if not indexes:
            stats["empty"] += 1
            continue
        rows.append(
            [
                float(segment.get("starttime")),
                stem.split(".")[1],
                " ".join(attr[i] for i in indexes),
                False,
            ]
        )
        for i in indexes:
            owner.setdefault(i, len(rows) - 1)
    file = f"ICSIplus/DialogueActs/{stem}.dialogue-acts.xml"
    if file not in names:
        stats["unannotated_turns"] += len(rows)
        for row in rows:
            row[-1] = None
        return rows, stats
    for act in ET.fromstring(zf.read(file)):
        if not CC.search(act.get("type", "")):
            continue
        stats["cc"] += 1
        count = Counter(owner[i] for i in word_indexes(act, ids) if i in owner)
        if not count:
            stats["cc_unmapped"] += 1
            continue
        idx = min(count, key=lambda i: (-count[i], i))
        if rows[idx][-1]:
            stats["cc_merged"] += 1
        rows[idx][-1] = True
    return rows, stats


def split_by_meeting():
    return {
        path.stem: split
        for split, folder in SPLITS.items()
        for path in (DATA / "QMSum/data/Academic").joinpath(folder).glob("*.json")
    }


def prepare():
    if sha(FILE) != CHECKSUM:
        raise ValueError("unexpected ICSI file")
    partitions = split_by_meeting()
    if Counter(partitions.values()) != {"train": 41, "dev": 9, "test": 9}:
        raise ValueError("first verify pinned academic splits")
    DATASET.mkdir(parents=True, mode=0o700, exist_ok=True)
    result = {"url": URL, "sha256": CHECKSUM, "partitions": {}}
    with ZipFile(FILE) as zf:
        names = set(zf.namelist())
        files = sorted(
            Path(name).name.removesuffix(".segs.xml")
            for name in names
            if name.startswith("ICSIplus/Segments/") and name.endswith(".segs.xml")
        )
        meetings = sorted({f.split(".")[0] for f in files})
        assert len(meetings) == 75 and set(partitions) <= set(meetings)
        for part in PARTITIONS:
            totals = Counter()
            signature = hashlib.sha256()
            cases = []
            for key in meetings:
                if partitions.get(key, "external") != part:
                    continue
                rows = []
                for stem in (f for f in files if f.startswith(key + ".")):
                    data, stats = channel(zf, stem, names)
                    rows.extend(data)
                    totals.update(stats)
                rows.sort(key=lambda r: (r[0], r[1]))
                speakers = {s: i + 1 for i, s in enumerate(sorted({r[1] for r in rows}))}
                turns = [["Speaker " + str(speakers[s]), text] for _, s, text, _ in rows]
                marks = [i for i, t in enumerate(rows) if t[3]]
                totals.update(records=1, turns=len(turns), marked=len(marks))
                encoded = (
                    json.dumps(
                        {
                            "key": key,
                            "turns": turns,
                            "marked": marks,
                            "ignore": [i for i, t in enumerate(rows) if t[3] is None],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                signature.update(encoded.encode())
                cases.append(encoded)
            target = DATASET / (part + ".jsonl")
            if target.exists():
                if sha(target) != signature.hexdigest():
                    raise ValueError("source preprocessed differently")
            else:
                with target.open("x", encoding="utf-8") as f:
                    f.writelines(cases)
                target.chmod(0o600)
            assert totals["cc"] == totals["marked"] + totals["cc_unmapped"] + totals["cc_merged"]
            result["partitions"][part] = {**dict(totals), "signature": signature.hexdigest()}
    return result


def dataset(split):
    assert split in PARTITIONS
    for r in lines(DATASET / (split + ".jsonl")):
        yield Record(
            "mrda",
            split,
            r["key"],
            r["key"],
            r["turns"],
            labels={"actions": set(r["marked"]), "decisions": set(), "ignore": set(r["ignore"])},
        ).validate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", type=Path)
    args = parser.parse_args()
    manifest = prepare()
    print(json.dumps(manifest, indent=2))
    if args.write:
        with args.write.open("x") as f:
            json.dump(manifest, f, indent=2)
            f.write("\n")
