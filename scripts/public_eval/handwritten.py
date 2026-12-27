"""Line-level checks for written meeting markers and explicit @mentions in local-only outputs."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.masking import DisclosureMask
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.brief_issues import REV, TEST, files
from scripts.public_eval.field_archive import OUT

DEST = OUT / "marked"
AT = re.compile(r"(?<![a-zA-Z0-9_@./%+-])@[a-z0-9](?:[a-z0-9_.-]{0,62}[a-z0-9])?", re.I | re.ASCII)
MARKER = re.compile(r"^(action(?:\s+item)?|to[ -]?do|ai|decision|resolution)\b(.*)$", re.I)
SPLIT = re.compile(r"^(?:\s*[:：]\s*|\s+(?:will|to|shall)\s+)", re.I)
UNSURE = re.compile(r"\?|\b(?:maybe|proposed|might|pending|tbd|should we|not decided)\b", re.I)


def mentions(text):
    return {
        m[0].casefold() for m in AT.finditer(re.sub(r"(?:https?|ftp)://\S+", " ", text, flags=re.I))
    }


def cases(body):
    cursor = 0
    for raw in body.splitlines(keepends=True):
        pos = cursor + len(raw) - len(raw.lstrip())
        cursor += len(raw)
        x = (
            re.sub(r"^(?:[-*+#>]\s+|\d+[.)]\s+|#{1,6}\s+)+", "", raw.strip())
            .replace("**", "")
            .strip()
        )
        match = MARKER.match(x)
        if not match:
            continue
        tag = match[1].lower()
        rest = match[2].strip()
        value = rest.lstrip(":： -").strip()
        tags = list(AT.finditer(value))
        direct = bool(re.match(r"^[([]?@[a-z0-9]", value, re.I))
        if tag == "ai" and not direct:
            yield pos, "ai_control", None, False
            continue
        if not (rest.startswith((":", "：")) or direct):
            continue
        if len(re.sub(r"\W", "", AT.sub("", value))) < 4 or UNSURE.search(value):
            yield pos, "thin", None, False
            continue
        if tag in {"decision", "resolution"}:
            yield pos, "decision", None, False
            continue
        owner = None
        if direct and len(tags) == 1 and SPLIT.match(value[tags[0].end() :].lstrip(")]")):
            owner = tags[0][0][1:].lower()
        kind = "ai" if tag == "ai" else "todo" if tag.startswith("to") else "action"
        yield pos, kind, owner, len(tags) > 1


def events(body, doc, notes):
    counts = Counter(
        files=1,
        turns=len(doc["turns"]),
        actions=len(notes["actions"]),
        decisions=len(notes["decisions"]),
    )
    sources = {v["id"]: v for v in doc["turns"]}
    direct = defaultdict(list)
    for v in notes["actions"]:
        for ref in v["refs"]:
            direct[ref].append((v.get("owner") or "").lower().lstrip("@"))
    review = {
        v["ref"]
        for k in ("review_cues", "request_cues", "written_checks")
        for v in notes.get(k, [])
    }
    decisions = {r for v in notes["decisions"] for r in v["refs"]}
    labeled = set()
    for pos, kind, who, multi in cases(body):
        anchor = next((v for v in sources.values() if v["char_start"] <= pos < v["char_end"]), None)
        if not anchor:
            counts["unmapped"] += 1
            continue
        ref = anchor["id"]
        labeled.add(ref)
        c = Counter(
            n=1,
            action=int(bool(direct[ref])),
            decided=int(ref in decisions),
            review=int(ref in review),
            found=int(bool(direct[ref]) or ref in review),
        )
        if who:
            c.update(
                named=1,
                owner=int(who in direct[ref]),
                different=int(any(n and n != who for n in direct[ref])),
            )
        if multi:
            c.update(multiple=1, preselected=int(any(direct[ref])))
        counts.update({kind + "_" + k: v for k, v in c.items()})
    counts.update(
        other_actions=len({k for k, v in direct.items() if v} - labeled),
        other_reviews=len(review - labeled),
        other_decisions=len(decisions - labeled),
    )
    return counts


def privacy(body, doc):
    expected = mentions(body)
    totals = Counter(handles=len(expected), files_with_handles=int(bool(expected)))
    if not expected:
        return totals
    mask = DisclosureMask(doc["turns"], "", "", [])
    outputs = {"preview": "\n".join(v["text"] for v in mask.rows(doc["turns"]))}
    for fmt in ("text", "markdown", "json"):
        spec = Export(
            source_revision=doc["source_revision"],
            base_revision=0,
            format=fmt,
            mask_sensitive=True,
            include_evidence=True,
            include_chapters=True,
            include_agenda=True,
        )
        text = export_document(doc, None, [], spec)["content"]
        outputs[fmt] = re.sub(r"\\([_#\[*|])", r"\1", text) if fmt == "markdown" else text
    for k, text in outputs.items():
        seen = expected.intersection(v[0].casefold() for v in AT.finditer(text))
        totals.update({k + "_visible": len(seen), k + "_affected": int(bool(seen))})
    return totals


def material(part):
    seen = set()
    for path, oid, raw in files():
        if oid in seen:
            continue
        seen.add(oid)
        if part != ("test" if path.split("/")[0] in TEST else "dev"):
            continue
        entry, parts = normalize(
            Intake(
                title="Public note", parts=[{"format": "text", "name": "entry.md", "content": raw}]
            )
        )
        doc = document(
            {
                **entry.model_dump(mode="json"),
                "source_revision": hashlib.sha256(raw.encode()).hexdigest(),
            },
            parts,
            [],
        )
        yield oid, entry.transcript, doc


def measure(part):
    corpus = hashlib.sha256()
    a = Counter()
    b = Counter()
    for oid, body, doc in material(part):
        corpus.update(oid.encode())
        a.update(events(body, doc, local_minutes(doc)))
        b.update(privacy(body, doc))
    return {"source": REV, "inputs": corpus.hexdigest(), "events": dict(a), "privacy": dict(b)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label")
    p.add_argument("split", choices=["dev", "test", "both"])
    args = p.parse_args()
    if not re.fullmatch("[a-z0-9]{1,25}", args.label):
        raise ValueError("label")
    DEST.mkdir(mode=0o700, parents=True, exist_ok=True)
    for part in ("dev", "test") if args.split == "both" else (args.split,):
        target = DEST / f"{args.label}-{part}.json"
        if target.exists():
            raise ValueError("answer already recorded")
        data = measure(part)
        with target.open("x") as f:
            json.dump(data, f, indent=2)
        print(part, data["privacy"], flush=True)


if __name__ == "__main__":
    main()
