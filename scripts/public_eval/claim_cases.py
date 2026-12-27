"""Freeze public-only evidence pairs. Only digests and counts may leave data/local."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict

from scripts.public_eval.field_archive import HOME
from scripts.public_eval.heading_archive import LABEL, REV, git, sources
from scripts.public_eval.sources import digest, records

WORK = HOME.parent / "inquiry-1227"
# Sampling expressions are separate from production. The edits have a known
# mechanical effect; this does not guarantee the resulting prose is fluent.
FLIPS = {
    "negation": {
        "不同意": "同意",
        "不支持": "支持",
        "不需要": "需要",
        "不能": "能",
        "不可以": "可以",
        "不會": "會",
        "不應該": "應該",
        "不適合": "適合",
        "不採用": "採用",
        "不希望": "希望",
        "不可能": "可能",
        "沒有辦法": "有辦法",
        "無法": "能夠",
    },
    "state": {
        "尚未": "已經",
        "還沒有": "已經",
        "已經完成": "尚未完成",
        "已經通過": "尚未通過",
        "還沒完成": "已經完成",
        "未通過": "已通過",
    },
    "proposal": {"建議": "決定", "可以考慮": "決定", "提議": "決議"},
}
CONDITIONAL = re.compile(r"^(?:[一-鿿]{0,4})?(?:如果|假如|倘若)[^，,]{4,32}[，,]\s*(.{7,60})$")
CLEAN = re.compile(r"^[一-鿿0-9，、,：；「」『』%（） ·、]{11,78}$")
SPECIAL = re.compile(r"訪談|採訪|訪問|演講|記者會|宣講|專訪|會議")
EXTRA = re.compile(r"討論|座談|會前|工作坊|協作|交流")


def unseen():
    files = []
    for item in git("ls-tree", "-z", "-l", REV).decode().split("\0"):
        if not item:
            continue
        meta, name = item.split("\t", 1)
        mode, kind, key, n = meta.split()
        if (
            mode == "100644"
            and kind == "blob"
            and 400 <= int(n) <= 800000
            and re.fullmatch(r"20\d\d-\d\d-\d\d-[^/]+\.md", name)
            and EXTRA.search(name)
            and not SPECIAL.search(name)
        ):
            files.append((key, int(n)))
    if not 1 <= len(files) <= 160:
        raise ValueError("unexpected file list")
    raw = git("cat-file", "--batch", stdin=b"".join(k.encode() + b"\n" for k, _ in files))
    pos = 0
    for key, n in files:
        start = raw.index(b"\n", pos) + 1
        body = raw[start : start + n]
        if (
            raw[pos:start].decode().strip() != f"{key} blob {n}"
            or hashlib.sha1(b"blob " + str(n).encode() + b"\0" + body).hexdigest() != key
        ):
            raise ValueError("changed document")
        pos = start + n + 1
        text = body.decode("utf-8-sig")
        speakers = {s[1].strip() for line in text.splitlines() if (s := LABEL.fullmatch(line))}
        if len(speakers) >= 2 and len(re.findall("[一-鿿]", text)) >= 400:
            yield "extra", key, text


def changes(sentence):
    for name, edits in FLIPS.items():
        for before, after in edits.items():
            if sentence.count(before) == 1:
                i = sentence.index(before)
                if (i and sentence[i - 1] in "不沒是未並有能") or len(sentence) - i - len(
                    before
                ) < 3:
                    continue
                yield name, sentence.replace(before, after)
                break
    if (m := CONDITIONAL.fullmatch(sentence)) and not re.search("如果|假如|倘若", m[1]):
        yield "condition", m[1]


def freeze():
    seen = set()
    all_lines = set()
    census = defaultdict(Counter)
    cases = []
    for records_ in (sources(Counter()), unseen()):
        for split, key, text in records_:
            sig = digest(re.sub(r"\s+|(?m:^# [^\n]*)", "", text))
            if sig in seen:
                continue
            seen.add(sig)
            if split == "review":
                # Exclude prior meeting sentences from the separate discussion set.
                all_lines.update(s.strip() for s in re.split(r"[。！\n]", text))
                continue
            census[split]["files"] += 1
            buckets = defaultdict(list)
            has_speaker = False
            for j, line in enumerate(text.splitlines()):
                if LABEL.fullmatch(line):
                    has_speaker = True
                    continue
                if not has_speaker or line.startswith(("#", ">", "-", " ", "*")):
                    continue
                for i, phrase in enumerate(re.split(r"[。！]", line)):
                    s = phrase.strip()
                    if not CLEAN.fullmatch(s) or s in all_lines:
                        continue
                    all_lines.add(s)
                    for name, other in changes(s):
                        code = digest(f"{key}:{j}:{i}:{name}:{s}:{other}")
                        buckets[name].append((code, s, other))
            if buckets:
                census[split]["sampled"] += 1
            for kind, rows in sorted(buckets.items()):
                code, source, other = min(rows)
                cases.append([split, kind, code, source, other])
                census[split][kind] += 1
    return cases, census


def natural():
    """Keep reference text intact. Constrain inputs by length before scoring."""
    examples = []
    inventory = defaultdict(Counter)
    for name in ("vcsum", "academic", "committee"):
        for split in ("dev", "test"):
            counts = inventory[name + "-" + split]
            for d in records(name, split):
                candidates = []
                for index, q in enumerate(d.queries):
                    counts["total"] += 1
                    source = [
                        d.turns[i][1]
                        for i in sorted({i for a, b in q.spans for i in range(a, b + 1)})
                    ]
                    if not source or not q.reference.strip():
                        counts["empty"] += 1
                    elif len(source) > 5 or sum(map(len, source)) > 500 or len(q.reference) > 200:
                        counts["long"] += 1
                    else:
                        candidates.append([digest(f"{d.uid}:{index}"), source, q.reference])
                counts["selected"] += len(candidates)
                examples.extend([[split, name, *x] for x in candidates])
    return examples, inventory


def write():
    WORK.mkdir(exist_ok=True, parents=True)
    for name, (rows, totals) in (("pairs", freeze()), ("natural", natural())):
        content = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        dest = WORK / (name + ".json")
        if dest.exists() and dest.read_text() != content:
            raise ValueError("frozen input differs")
        dest.write_text(content)
        info = {"fingerprint": digest(content), "counts": totals, "items": len(rows)}
        (WORK / (name + "-meta.json")).write_text(json.dumps(info, indent=2) + "\n")
        print(name, json.dumps(info))


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    write()
