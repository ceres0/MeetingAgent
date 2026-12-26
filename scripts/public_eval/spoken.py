"""Offline task-cue coverage after real transcription. Keep recordings and text out of reports."""

import argparse
import hashlib
import json
import re
from collections import Counter
from zipfile import ZipFile

from meeting_agent import __version__
from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.library import ingest
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import ImportRequest, Intake
from meeting_agent.studio.transcript import load_document
from scripts.public_eval.mrda import channel
from scripts.public_eval.speech_data import CHECKSUM, FILE, RATE, ROOT, english, sha
from scripts.public_eval.speech_long import recordings

DRAFTS = ROOT / "drafts"
SCORES = ROOT / "scores/commitments"
DEV = {"Bed002", "Bmr005", "Bro005"}
STOP = set(
    """i me my we us our you your they he she them it its the that these there then if and but so or a an some is was were are am be being do did have had has not no yes let ll will might could can would should shall may must m re d s ve going gonna go get to for of as on at in with from around all like what who which where how when very out up well just one this those now uh um er ok okay right yeah oh sure mm hmm you know actually probably really here something maybe want got thing about more also think""".split()
)


def words(s):
    return set(re.findall("[a-z0-9]+", s.lower())) - STOP


def human(key):
    if sha(FILE) != CHECKSUM:
        raise ValueError("wrong corpus")
    with ZipFile(FILE) as zf:
        names = set(zf.namelist())
        rows = [r for r in sorted(english(zf, key)) if r.end > r.start >= 0]
        tracks = sorted({r.track for r in rows})
        marked = Counter()
        annotations = Counter()
        for t in tracks:
            lines, meta = channel(zf, key + "." + t, names)
            annotations.update(meta)
            marked.update((start, track, line) for start, track, line, tag in lines if tag is True)
        gold = []
        turns = []
        for r in rows:
            item = (r.start, r.track, r.text)
            if marked[item] > 0:
                gold.append(r)
                marked[item] -= 1
            turns.append(
                {
                    "speaker": "S" + str(1 + tracks.index(r.track)),
                    "timestamp_start": r.start,
                    "timestamp_end": r.end,
                    "text": r.text,
                }
            )
        if marked.total():
            raise ValueError("unaligned reference segment")
        if len(gold) != annotations["cc"] - annotations["cc_merged"] - annotations["cc_unmapped"]:
            raise ValueError("unexpected MRDA projection")
    return gold, {"turns": turns}, annotations["cc"]


def view(store, k, mode, packet):
    name = k + "-" + mode
    base = Intake(
        title=name,
        parts=[
            {
                "name": name + ".json",
                "format": "json",
                "content": json.dumps(packet, ensure_ascii=False, separators=(",", ":")),
            }
        ],
    )
    plan = ingest(store, "lab", base)
    commit = ImportRequest(
        **base.model_dump(), preview_hash=plan["preview_hash"], idempotency_key=name
    )
    record = ingest(store, "lab", commit)
    if not record["created"] or ingest(store, "lab", commit)["created"]:
        raise ValueError("receipt")
    doc = load_document(store, "lab", record["meeting_id"])
    if mode != "manual" and doc["speakers"]:
        raise ValueError("unexpected speaker inference")
    return doc, local_minutes(doc)


def match(gold, hypotheses, *, lexical=True):
    pairs = []
    for i, target in enumerate(gold):
        expected = words(target.text)
        for j, parts in enumerate(hypotheses):
            candidate = set()
            best = 0.0
            for turn in parts:
                left, right = turn["start"], turn["end"]
                overlap = min(right, target.end) - max(left, target.start)
                if overlap < 0.3:
                    continue
                fraction = overlap / min(right - left, target.end - target.start)
                if fraction < 0.30:
                    continue
                best = max(best, fraction)
                candidate.update(words(turn["text"]))
            shared = len(candidate & expected)
            if best and (not lexical or (expected and shared >= min(2, len(expected)))):
                pairs.append((-shared, -best, i, j))
    assigned, used = {}, set()
    for _, _, i, j in sorted(pairs):
        if i not in assigned and j not in used:
            assigned[i] = j
            used.add(j)
    return assigned


def cues(minutes):
    actions = [r["refs"] for r in minutes["actions"]]
    review = [r.get("refs") or [r["ref"]] for r in minutes["review_cues"]]
    review.extend([[r["ref"]] for r in minutes.get("recording_checks", [])])
    requests = [r.get("refs") or [r["ref"]] for r in minutes.get("request_cues", [])]
    return {
        "actions": actions,
        "with_review": actions + review,
        "with_requests": actions + review + requests,
    }


def recordings_group(lang, split):
    for row, part, path in recordings():
        if row["language"] != lang:
            continue
        if split == "all" or ((row["id"] in DEV) == (split == "dev")):
            yield row, part, path


def alternative(turns, minutes):
    from scripts.public_eval.cue_rerank import FOLDER, extras, promises, review

    models = json.loads((FOLDER / "weights.json").read_text())
    used = {r for item in minutes["actions"] for r in item["refs"]} | {
        r["ref"] for r in minutes.get("recording_checks", [])
    }
    ranked = review(
        extras(turns, promises.evidence(turns)),
        models,
        {i for i, t in enumerate(turns) if t["id"] in used},
    )
    if [turns[i]["id"] for i in ranked["base"]] != [r["ref"] for r in minutes["review_cues"]]:
        raise ValueError("different baseline")
    return cues({**minutes, "review_cues": [{"ref": turns[i]["id"]} for i in ranked["point_mix"]]})[
        "with_review"
    ]


def evaluate(lang, mode, split, compare=False):
    store = Store(":memory:")
    hashes = hashlib.sha256()
    counts = Counter()
    values = {}
    try:
        with store._connection() as db:
            db.executescript(SCHEMA)
        for row, _part, _path in recordings_group(lang, split):
            key = row["id"]
            if lang == "en":
                gold, original, acts = human(key)
            else:
                gold, original, acts = [], None, 0
            if mode == "manual":
                if lang != "en":
                    raise ValueError("no manual trial")
                packet = original
            else:
                packet = json.loads((DRAFTS / f"{key}-{mode}.json").read_text())
                if packet["mode"] != mode or round(packet["duration"] * RATE) != row["frames"]:
                    raise ValueError("incomplete transcription")
            hashes.update(json.dumps(packet, sort_keys=True).encode())
            doc, minutes = view(store, key, mode, packet)
            turns = doc["turns"]
            ids = {t["id"]: t for t in turns}
            stages = cues(minutes)
            if compare:
                stages["mix"] = alternative(turns, minutes)
                if len(stages["mix"]) != len(stages["with_review"]):
                    raise ValueError("changed review budget")
            stages["all"] = [[t["id"]] for t in turns]
            totals = Counter(
                files=1,
                acts=acts,
                marked=len(gold),
                unscorable=sum(not words(r.text) for r in gold),
                turns=len(turns),
                assignments=sum(bool(t["owner"]) for t in minutes["actions"]),
            )
            totals.update(
                {
                    "deferred_" + kind: sum(
                        item["kind"] == kind for item in minutes.get("recording_checks", [])
                    )
                    for kind in ("check_owner", "incomplete_object")
                }
            )
            for name, groups in stages.items():
                spans = [[ids[v] for v in refs] for refs in groups]
                found = match(gold, spans)
                time_only = match(gold, spans, lexical=False)
                totals.update(
                    {
                        name + "_count": len(spans),
                        name + "_hit": len(found),
                        name + "_time": len(time_only),
                    }
                )
            if not gold and lang == "en":
                totals.update(unmarked_meeting_candidates=len(stages["with_requests"]))
            counts.update(totals)
            values[key] = dict(totals)
        with store._connection() as db:
            if db.execute("SELECT count(*) FROM tasks").fetchone()[0]:
                raise ValueError("unexpected task")
    finally:
        store.close()
    return {
        "version": __version__,
        "counts": dict(counts),
        "inputs": hashes.hexdigest(),
        "per_file": values,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lang", choices=["zh", "en"])
    parser.add_argument("modes", nargs="+", choices=["manual", "auto", "en_plus"])
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--label", required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9]{1,28}", args.label):
        raise ValueError("unexpected label")
    SCORES.mkdir(exist_ok=True, parents=True, mode=0o700)
    for mode in args.modes:
        file = SCORES / f"{args.label}-{args.lang}-{args.split}-{mode}.json"
        if file.exists():
            raise ValueError("results already available")
        info = evaluate(args.lang, mode, args.split, args.compare)
        with file.open("x") as f:
            json.dump(info, f, indent=2)
        print(mode, info["counts"], flush=True)


if __name__ == "__main__":
    main()
