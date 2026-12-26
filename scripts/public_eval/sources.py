"""Source-side adapters. Only normalized utterances enter the application.

No private references, extracts, generated answers, archives or existing business
databases are touched. Metadata for scoring stays on the evaluator side.
"""

import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path

from scripts.public_eval.collect import DOWNLOADS, ROOT, sha

VCSUM = Path(
    os.environ.get(
        "STUDIO_VCSUM", ROOT / "data/local/meeting-corpus/source/public/raw/vcsum/vcsum_data"
    )
)
DATA = Path(os.environ.get("STUDIO_DATASETS", DOWNLOADS))
DOMAINS = {"academic": "Academic", "committee": "Committee", "scenario": "Product"}
SPLITS = {"train": "train", "dev": "val", "test": "test"}
BANK_ORIGINAL = {
    "train": "94bb74e4fe25d1f6f692a060133fd550ec81f1173264a8f146c9a1ee18206874",
    "validation": "efd90b86345fe7d75d44502ae394d352e977956b2a3983df11ea8a25cd78bf99",
    "test": "a26c61f1ac554e654bd4e439324a3a3caab5269050c8e378c1a4e615124e44bc",
}
TEAMS = {
    "train": {"tc", "cinder", "glance", "ironic"},
    "dev": {"nova", "networking"},
    "test": {"manila", "kolla"},
}
BANK_CITIES = {
    "train": {"AlamedaCC", "BostonCC", "LongBeachCC", "KingCountyCC"},
    "dev": {"DenverCityCouncil"},
    "test": {"SeattleCityCouncil"},
}
ALL = (*DOMAINS, "vcsum", "mot", "bank", "opendev", "debian", "w3c")


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lines(path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


@dataclass(frozen=True)
class Probe:
    question: str
    spans: tuple[tuple[int, int], ...]
    # The source answer is used only for an evidence-text similarity diagnostic.
    reference: str = ""


@dataclass
class Record:
    corpus: str
    split: str
    key: str
    group: str
    turns: list[tuple[str | None, str]]
    queries: list[Probe] = field(default_factory=list)
    summary: str = ""
    labels: dict[str, set[int]] = field(default_factory=dict)
    highlights: list[list[int]] = field(default_factory=list)
    format: str = "json"
    date: str | None = None
    owners: dict[int, str] = field(default_factory=dict)

    @property
    def uid(self):
        return digest(self.corpus + ":" + self.key)[:20]

    @property
    def text_hash(self):
        return digest("\n".join(body for _, body in self.turns))

    def payload(self, *, empty=False, blind=False):
        import_data = {"title": "Meeting", "meeting_date": self.date}
        if self.format == "text":
            text = "\n".join(without_markers(t) if blind else t for _, t in self.turns)
            return {**import_data, "parts": [{"format": "text", "content": text}]}
        records = [
            {"speaker": speaker, "text": text}
            for speaker, text in self.turns
            if text.strip() or empty
        ]
        body = json.dumps({"turns": records}, ensure_ascii=False, separators=(",", ":"))
        return {**import_data, "parts": [{"format": "json", "content": body}]}

    def validate(self):
        if not self.turns or not any(t.strip() for _, t in self.turns):
            raise ValueError(f"empty {self.uid}")
        for query in self.queries:
            if (
                not query.question.strip()
                or not query.spans
                or any(not 0 <= a <= b < len(self.turns) for a, b in query.spans)
            ):
                raise ValueError(f"invalid question range {self.uid}")
        if self.highlights and (
            len(self.highlights) != len(self.turns)
            or any(
                len(flags) != len(turn[1])
                for flags, turn in zip(self.highlights, self.turns, strict=True)
            )
        ):
            raise ValueError(f"invalid highlight {self.uid}")
        return self


def qmsum(domain, split):
    folder = DATA / "QMSum/data" / DOMAINS[domain] / SPLITS[split]
    for file in sorted(folder.glob("*.json")):
        m = json.loads(file.read_text(encoding="utf-8"))
        turns = [(e["speaker"].strip() or None, e["content"]) for e in m["meeting_transcripts"]]
        probes = [
            Probe(
                q["query"], tuple((int(a), int(b)) for a, b in q["relevant_text_span"]), q["answer"]
            )
            for q in m["specific_query_list"]
        ]
        group = file.stem[:-1] if domain == "scenario" else file.stem
        yield Record(domain, split, file.stem, group, turns, probes).validate()


def vcsum(split):
    index = {q["av_num"]: q for q in lines(VCSUM / "overall_context.txt")}
    highs = {q["av_num"]: q["highlights"] for q in lines(VCSUM / "overall_highlights.txt")}
    probes = defaultdict(list)
    for q in lines(VCSUM / f"short_{split}.txt"):
        key = q["av_num"]
        raw = index[key]["context"]
        part = q["context"]
        matches = [i for i in range(len(raw)) if raw[i : i + len(part)] == part]
        if len(matches) != 1:
            raise ValueError("Cannot uniquely project a topic onto the complete meeting")
        a = matches[0]
        probes[key].append(Probe(q["agenda"], ((a, a + len(part) - 1),), q["discussion"]))
    for q in lines(VCSUM / f"long_{split}.txt"):
        key = q["av_num"]
        item = index[key]
        turns = [
            ("发言人" + str(who), "".join(text))
            for who, text in zip(item["speaker"], item["context"], strict=True)
        ]
        flags = [[v for sentence in turn for v in sentence] for turn in highs[key]]
        yield Record(
            "vcsum", split, str(key), str(key), turns, probes[key], q["summary"], highlights=flags
        ).validate()


def bank():
    for old_split, expected in BANK_ORIGINAL.items():
        path = DATA / f"meetingbank-{old_split}.json"
        if sha(path) != expected:
            raise ValueError("MeetingBank content does not match pinned upstream LFS object")
        for row in lines(path):
            key = row["uid"]
            city = key.split("_")[0]
            day = re.search(r"_(\d{8})_", key)
            if not day:
                raise ValueError("No session key")
            split = next(k for k, v in BANK_CITIES.items() if city in v)
            group = city + "_" + day[1]
            yield Record(
                "bank",
                split,
                key,
                group,
                [(None, row["transcript"])],
                summary=row["summary"],
                format="text",
            ).validate()


_MOT_HEADER = re.compile(
    r"【([^】]{1,120})】\s*\d{4}(?:-|年)\d{1,2}(?:-|月)\d{1,2}日?\s*\d\d?:\d\d:\d\d"
)


def mot():
    for file in sorted((DATA / "mot").glob("t*.html")):
        page = file.read_text(encoding="utf-8")
        day = re.search(r'<meta name="PubDate" content="(\d{4}-\d\d-\d\d)', page)[1]
        split = {"2024": "train", "2025": "dev", "2026": "test"}[day[:4]]
        block = page.split("TRS_UEDITOR")[-1].split("</div>")[0]
        txt = unescape(re.sub(r"<[^>]*>", "", block))
        headings = list(_MOT_HEADER.finditer(txt))
        if len(headings) != txt.count("【"):
            raise ValueError(f"unrecognized briefing format {file.name}")
        # Questions are removed from the transcript; their gold labels are the
        # subsequent answer blocks, not the journalist's own words.
        rows = []
        for i, h in enumerate(headings):
            speaker = h[1].strip()
            body = txt[
                h.end() : headings[i + 1].start() if i + 1 < len(headings) else len(txt)
            ].strip()
            reporter = bool(re.search(r"记者|提问", speaker))
            if day == "2026-11-30":
                # The November source labels media outlets without a reporter suffix.
                reporter = not bool(re.search(r"交通运输部|司长|发言人|局长|主任|处长", speaker))
            rows.append((speaker, body, reporter))
        transcript, probes = [], []
        q, first = None, 0
        for name, body, reporter in [*rows, ("", "", True)]:
            if reporter:
                if q and first < len(transcript):
                    probes.append(Probe(q, ((first, len(transcript) - 1),)))
                q, first = body, len(transcript)
            else:
                transcript.append((name, body))
        if not probes or any(q.question in b for q in probes for _, b in transcript):
            raise ValueError("Missing, duplicated or leaked briefing questions")
        yield Record("mot", split, file.stem, day, transcript, probes, date=day).validate()


_IRC = re.compile(r"^\d{2}:\d{2}:\d{2} <([^>]+)>\s*(.*)$")
_MARKER = re.compile(r"^#(action|agreed)\b[ :]*(\S.*)", re.I)


def opendev():
    for team in sorted(set.union(*TEAMS.values())):
        split = next(k for k, v in TEAMS.items() if team in v)
        for file in sorted((DATA / "opendev").glob(team + ".*.log.txt")):
            yield chat_record(file, "opendev", team, split)


def chat_record(file, corpus, team, split):
    text = file.read_text(encoding="utf-8")
    if not re.search(r"#startmeeting\b", text):
        raise ValueError("Invalid meeting log")
    turns = [(None, line) for line in text.splitlines() if line.strip()]
    marks = {"actions": set(), "decisions": set()}
    names = {m[1].lower() for _, line in turns if (m := _IRC.match(line))}
    owners = {}
    for i, (_, line) in enumerate(turns):
        m = _IRC.match(line)
        if not m or m[1].casefold() in {"opendevmeet", "meetbot"}:
            continue
        marker = _MARKER.match(m[2])
        if not marker:
            continue
        if marker[1].lower() == "action":
            marks["actions"].add(i)
            name = marker[2].split()[0].strip("@:,").lower()
            if name in names:
                owners[i] = name
        else:
            marks["decisions"].add(i)
    return Record(
        corpus,
        split,
        file.stem,
        file.stem if corpus == "debian" else team,
        turns,
        labels=marks,
        format="text",
        owners=owners,
        date=file.name.split(".")[1][:10],
    ).validate()


def debian():
    for f in sorted((DATA / "debian").glob("*.log.txt")):
        yield chat_record(
            f, "debian", f.name.split(".")[0], "dev" if ".2024-" in f.name else "test"
        )


def w3c():
    for f in sorted((DATA / "w3c").glob("*.html")):
        raw = f.read_text(encoding="utf-8")
        if "<main" not in raw or "</main>" not in raw:
            raise ValueError(f"Unrecognized W3C body in {f.name}")
        block = raw.split("<main", 1)[1].split("</main>", 1)[0]
        turns = []
        labels = {"actions": set(), "decisions": set(), "proposed": set()}
        for attrs, body in re.findall(r"<p\s+([^>]*)>(.*?)</p>", block, re.S):
            if not (match := re.search(r'class=["\x27]?(\w+)', attrs)):
                continue
            cls = match[1]
            if cls not in {"resolution", "action", "summary", "irc", "phone"}:
                continue
            text = " ".join(unescape(re.sub("<[^>]*>", "", body)).split())
            if not text:
                continue
            if cls == "resolution":
                labels["decisions"].add(len(turns))
            elif cls == "action":
                labels["actions"].add(len(turns))
            elif re.search(r"PROPOSED RESOLUTION\s*:", text, re.I):
                labels["proposed"].add(len(turns))
            turns.append((None, text))
        yield Record(
            "w3c",
            "dev" if f.stem.startswith("2025") else "test",
            f.stem,
            f.stem,
            turns,
            format="text",
            labels=labels,
            date=f.stem,
        ).validate()


def without_markers(line):
    text = re.sub(r"^(\d\d:\d\d:\d\d <[^>]+>\s*)#(?:action|agreed)\b[ :]*", r"\1", line, flags=re.I)
    return re.sub(r"^(?:ACTION|RESOLUTION)\s*:\s*", "", text, flags=re.I)


def records(corpus, split):
    if corpus not in ALL or split not in SPLITS:
        raise ValueError("Unsupported source or split")
    if corpus in DOMAINS:
        yield from qmsum(corpus, split)
    elif corpus == "vcsum":
        yield from vcsum(split)
    else:
        fn = {"mot": mot, "opendev": opendev, "bank": bank, "debian": debian, "w3c": w3c}[corpus]
        yield from (r for r in fn() if r.split == split)


def inventory(corpora):
    result = {}
    for corpus in corpora:
        groups = {}
        seen = Counter()
        records_by_digest = {}
        row = {}
        for split in ("dev", "test") if corpus in {"debian", "w3c"} else SPLITS:
            n = turns = queries = empty = chars = longest = 0
            labels = Counter()
            signature = hashlib.sha256()
            for r in records(corpus, split):
                previous = groups.setdefault(r.group, split)
                if previous != split and corpus != "scenario":
                    raise ValueError(f"source group crossed partitions in {corpus}")
                if records_by_digest.setdefault(r.text_hash, split) != split:
                    raise ValueError(f"identical transcript crossed partitions in {corpus}")
                seen[r.group] += 1
                n += 1
                turns += len(r.turns)
                queries += len(r.queries)
                empty += sum(not t.strip() for _, t in r.turns)
                chars += sum(len(t) for _, t in r.turns)
                longest = max(longest, sum(len(t) for _, t in r.turns))
                labels.update({k: len(v) for k, v in r.labels.items()})
                # Include both the actual inputs and labels to catch annotation drift.
                signature.update(
                    json.dumps(
                        [
                            r.uid,
                            r.group,
                            r.turns,
                            r.summary,
                            [[q.question, q.spans, q.reference] for q in r.queries],
                            r.highlights,
                            {k: sorted(v) for k, v in r.labels.items()},
                            r.owners,
                        ],
                        ensure_ascii=False,
                        sort_keys=True,
                    ).encode()
                )
            if not n:
                raise ValueError(f"No records in {corpus}/{split}")
            row[split] = {
                "records": n,
                "turns": turns,
                "queries": queries,
                "characters": chars,
                "empty_turns": empty,
                "longest": longest,
                **labels,
                "signature": signature.hexdigest(),
            }
        result[corpus] = {"groups": len(seen), "partitions": row}
    return result
