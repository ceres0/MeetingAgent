"""Read verified, non-executed root Markdown documents from the public transcript snapshot."""

import hashlib
import re
import subprocess
from collections import Counter
from datetime import date

from scripts.public_eval.field_archive import HOME, OUT

REV = "1811451dd372195908cb6adfcd149307f58c4010"
ROOT = HOME / "open-transcripts"
DEST = OUT / "speaker-headings"
LABEL = re.compile(r"^###[ \t]+([^\r\n]{1,80})[：:][ \t\r]*$")


def git(*args, stdin=None):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", str(ROOT), *args], input=stdin, timeout=75
    )


def paths():
    items = []
    for line in git("ls-tree", "-r", "-z", "-l", REV).decode().split("\0"):
        if not line:
            continue
        header, path = line.split("\t", 1)
        mode, kind, oid, n = header.split()
        if not (
            mode == "100644"
            and kind == "blob"
            and "會議" in path
            and re.fullmatch(r"20\d\d-\d\d-\d\d-[^/]+\.md", path)
        ):
            continue
        items.append((path, oid, int(n)))
    if len(items) != 455 or sum(n for _, _, n in items) > 90000000:
        raise ValueError("different candidate set")
    return items


def sources(counts):
    items = paths()
    payload = git("cat-file", "--batch", stdin=b"".join(k.encode() + b"\n" for _, k, _ in items))
    seen = set()
    selected = set()
    pos = 0
    for path, oid, n in items:
        start = payload.index(b"\n", pos) + 1
        body = payload[start : start + n]
        if (
            payload[pos:start].decode().strip() != f"{oid} blob {n}"
            or hashlib.sha1(b"blob " + str(n).encode() + b"\0" + body).hexdigest() != oid
        ):
            raise ValueError("blob length or identity mismatch")
        pos = start + n + 1
        counts["candidates"] += 1
        day = date.fromisoformat(path[:10])
        if day > date(2026, 12, 26) or re.search(r"訪談|採訪|訪問|演講|記者會|宣講|專訪", path):
            counts["other"] += 1
            continue
        text = body.decode("utf-8-sig")
        names = [m[1].strip() for line in text.splitlines() if (m := LABEL.fullmatch(line))]
        if len(names) < 4 or len(set(names)) < 2 or len(re.findall("[一-鿿]", text)) < 400:
            counts["weak"] += 1
            continue
        signature = hashlib.sha256(re.sub(r"\s+|(?m:^# [^\n]*)", "", text).encode()).hexdigest()
        if signature in seen:
            counts["duplicated"] += 1
            continue
        seen.add(signature)
        selected.add(path)
        split = "dev" if day.year <= 2018 else "review"
        counts[split] += 1
        yield split, oid, text
    pairs = [s.split("\t") for s in git("show", REV + ":.alternates").decode().splitlines()]
    if any(all(p in selected for p in pair) for pair in pairs):
        raise ValueError("overlapping translations")
    if len(selected) != 442 or pos != len(payload):
        raise ValueError("invalid snapshot")


if __name__ == "__main__":
    totals = Counter()
    print(sum(len(text) for _, _, text in sources(totals)), "characters", totals)
