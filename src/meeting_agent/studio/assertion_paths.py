"""Local proposition alignment for evidence triage.

Map claim spans back to positions in the submitted evidence. A match can
cross a comma, but changing turn, role or direction incurs an explicit cost.
An independently matched neighboring turn is diagnostic only. It never
supplies missing evidence. Normalized strings are never used as UI offsets.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import fsum

from meeting_agent.studio import clause_trace as cues
from meeting_agent.studio import joint_evidence as links
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition
from meeting_agent.studio.turn_alignment import GENERIC

SEGMENT = re.compile(r"[^,，。;；！!？?\n]+")
CLAIM = re.compile(r"[^,。;!?\n]+")
WORD = re.compile(r"[a-z0-9一-鿿]+")
ABSTRACT = re.compile("发言人[a-z]|提问方|答复方|回答方|参会者[一二三四五六七八九a-z]")
DUTY = re.compile("负责|承办|办理|担任|落实|执行|指示|安排|承接|分工|需要|应当|确认|委托|承诺")
EXPECTED = re.compile("希望|争取|预期|预计|若|如果|拟|计划|致力|可能|待定|有望|考[虑慮]|初步")
DONE = re.compile("已经|已于|已[经将有做]|完成|取得|做了|采取了|实现了|正在")
REPORTED = re.compile("询问|提问|是否|想问|问到|提出问题|关心|征询|未明确|疑问|不确定|不清楚|尚未")
ACT = re.compile(
    "指示|负责|提出|主张|赞成|强调|决定|安排|建议|确认|要求|说明|指出|希望|认为|计划|需要|同意"
)
RELATION = re.compile(
    "目的|意图|旨在|以便|为了|带来|帮助|促进|通过|推动|提升|增强|减少|降低|改善|导致|因为|由于|用来|从而|影响|原因"
)
CONFLICT = re.compile("否认|未明确|没有|尚未|暂不|并非|无需|不会|仍未|并未|不能|不一定")
SUBJECT_RE = re.compile(r"(?:发言人|成员|参会者|发言者)[a-z甲乙丙丁]|提问方|答复方|回答方")
AXES = (
    ("duty", DUTY),
    ("purpose", cues.CONCEPT),
    ("method", cues.MEDIUM),
    ("report", REPORTED),
    ("future", EXPECTED),
    ("done", DONE),
    ("negative", CONFLICT),
    ("condition", links.CONDITION),
    ("agent", roles.SUBJECT),
    ("stage", roles.ACTIVITY),
    ("verb", ACT),
    ("change", cues.CHANGE),
    ("origin", RELATION),
    ("modal", cues.MODAL),
    ("question", cues.QUESTION),
)


@dataclass(frozen=True)
class Unit:
    row: int
    start: int
    end: int
    text: str
    speaker: str
    cited: bool
    question: bool


def words(s):
    return "".join(WORD.findall(s))


def units(local, refs):
    for i, t in enumerate(local):
        who = roles.norm(t.get("speaker") or "").strip()
        question = proposition.is_question(t)
        for m in SEGMENT.finditer(t["text"]):
            raw = m[0]
            if not raw.strip():
                continue
            value = roles.norm(raw)
            if words(value):
                yield Unit(i, m.start(), m.end(), value, who, t["id"] in refs, question)


def grams(text):
    for seq in WORD.findall(text):
        for i in range(len(seq) - 1):
            part = seq[i : i + 2]
            if part not in GENERIC:
                yield part


def ratio(a, b):
    return a / max(1, b)


class Graph:
    def __init__(self, units):
        self.units = units
        self.q = {i for i, x in enumerate(units) if x.question}
        self.cited = {i for i, x in enumerate(units) if x.cited}
        self.answers = self.cited - self.q
        self.unquoted = set(range(len(units))) - self.cited - self.q
        self.index = defaultdict(set)
        for i, unit in enumerate(units):
            for t in grams(unit.text):
                self.index[t].add(i)

    def score(self, text):
        terms = list(dict.fromkeys(grams(text)))
        hits = [self.index.get(s, set()) for s in terms]
        denom = max(1, len(terms))
        support = Counter(i for group in hits for i in group)
        turn = Counter(k for group in hits for k in {self.units[v].row for v in group})
        actors = Counter(k for group in hits for k in {self.units[v].speaker for v in group})

        def first(pool):
            return min(pool, key=lambda i: (-support[i], not self.units[i].cited, i), default=None)

        top = first(set(support) & self.answers)
        rivals = first(set(support) & self.unquoted)
        query = first(set(support) & self.q)
        inside = first(set(support) & self.cited)
        best = first(support)
        counts = Counter()
        longest = streak = 0
        for match in hits:
            if match & self.cited:
                counts["quoted"] += 1
            if match & self.answers:
                counts["answer"] += 1
                if not (match & self.q):
                    counts["new"] += 1
            elif match & self.q:
                counts["hypothesis"] += 1
            elif match:
                counts["uncited"] += 1
            if not match:
                counts["added"] += 1
                streak += 1
                longest = max(streak, longest)
            else:
                streak = 0
        counts["insert"] = longest
        counts["coherent"] = support[inside]
        counts["use"] = support[top]
        counts["better"] = max(0, support[rivals] - support[inside])
        counts["asked"] = max(0, support[query] - support[top])
        counts["distributed"] = counts["quoted"] - support[inside]
        counts["split"] = max(0, counts["quoted"] - max(turn.values(), default=0))
        counts["speakers"] = max(0, counts["quoted"] - max(actors.values(), default=0))
        return {k: round(v / denom, 6) for k, v in counts.items() if v}, (
            inside,
            rivals,
            query,
            best,
        )


def measure(local, refs, text):
    if not (
        4 <= len(local) <= 25
        and 1 <= len(refs) <= 5
        and len(set(refs)) == len(refs)
        and set(refs) <= {t["id"] for t in local}
        and len(text) <= 800
        and all(len(t["text"]) <= 1000 for t in local)
        and len({t.get("part") for t in local}) == 1
        and sum(len(t["text"]) for t in local) <= 7200
    ):
        return {}, []
    corpus = list(units(local, refs))
    if not corpus or len(corpus) > 140:
        return {}, []
    line = roles.norm(text)
    if not line:
        return {}, []
    graph = Graph(corpus)
    if not graph.cited:
        return {}, []
    masked = ABSTRACT.sub(" ", line)
    span = words(masked)
    if not span:
        return {}, []
    quoted = [roles.norm(t["text"]) for t in local if t["id"] in refs]
    direct = any(span in words(v) for v in quoted)
    tokens, centers = graph.score(masked)
    feats = {k: v for k, v in tokens.items()}

    def add(k, v=1.0):
        if v > 0:
            feats[k] = max(feats.get(k, 0), round(min(v, 1.0), 6))

    add("literal", direct)
    add("abstract", bool(ABSTRACT.search(line)))
    add("short", min(1, 12 / len(span)))
    add("spec", len(refs) / 5)
    add("statements", len(list(CLAIM.finditer(line))) / 10)
    add("mixed", len({u.speaker for u in corpus if u.cited}) >= 2)
    add("speech", len({u.speaker for u in corpus if u.cited and not u.question}) >= 2)
    add("declarative", bool(graph.answers) and not bool(graph.cited & graph.q))
    add("only_questions", not graph.answers)
    add("borrow", tokens.get("hypothesis", 0) + tokens.get("uncited", 0))
    add("retold", bool(REPORTED.search(line)))
    add("short_source", max(map(len, quoted)) < 20)
    add("one_to_many", len(corpus) / 80)
    for key, phrase in (
        ("digits", line),
        ("quoted_digits", " ".join(quoted)),
        ("background_digits", " ".join(u.text for u in corpus)),
    ):
        add(key, len(re.findall(r"\d+(?:\.\d+)?", phrase)) / 5)
    answers = " ".join(x.text for x in corpus if x.cited and not x.question)
    other = " ".join(x.text for x in corpus if x.question)
    for kind, op in AXES:
        ca = {m[0] for m in op.finditer(masked)}
        source = {m[0] for m in op.finditer(answers)}
        if ca:
            add(kind)
            add("novel_" + kind, ratio(len(ca - source), len(ca)))
            add("copied_" + kind, ratio(len(ca & source), len(ca)))
            if ca - source and any(z in other for z in ca - source):
                add("asked_" + kind)
        elif source:
            add("lost_" + kind)

    # Align consecutive arguments and compare the cost of binding them
    # to the same proposition against unrestricted matches.
    points = []
    segments = []
    scope = []
    current = ""
    speakers = {u.speaker for u in corpus if u.speaker}
    last = -1
    for j, m in enumerate(CLAIM.finditer(line)):
        if j >= 42:
            return {}, []
        label = SUBJECT_RE.search(m[0])
        if label:
            current = label[0]
        elif last >= 0 and re.search("[。!?;]", line[last : m.start()]):
            current = ""
        last = m.end()
        part = SUBJECT_RE.sub(" ", m[0])
        if len(words(part)) < 3:
            continue
        data, at = graph.score(part)
        here, beyond, question, best = at
        scope.append(data)
        point = here if here is not None else best
        for key in (
            "added",
            "insert",
            "uncited",
            "better",
            "hypothesis",
            "asked",
            "split",
            "speakers",
            "distributed",
        ):
            add("peak_" + key, data.get(key, 0))
        if point is not None:
            u = corpus[point]
            if current and current in speakers and u.speaker != current:
                add("misplaced", data.get("coherent", 0))
                add("opposing", bool(roles.SPEECH.search(part)))
            if u.question and not REPORTED.search(m[0]):
                add("stated", data.get("coherent", 0))
            if beyond is not None and data.get("better", 0) > 0:
                points.extend([beyond, point])
            if question is not None and data.get("hypothesis", 0) > 0:
                points.extend([question, point])
            if EXPECTED.search(u.text) and DONE.search(part) and not EXPECTED.search(part):
                add("shift", data.get("coherent", 0))
            if DUTY.search(part) and not DUTY.search(u.text):
                add("assign", data.get("coherent", 0))
            if current and DUTY.search(part):
                add("typed_assignment")
        segments.append((m, part, here))
    if scope:
        for key in ("coherent", "answer", "added", "insert", "hypothesis", "uncited"):
            seq = [x.get(key, 0) for x in scope]
            add("avg_" + key, fsum(seq) / len(seq))
            add("spread_" + key, max(seq) - min(seq))
    counts = Counter()
    pairs = 0
    for (a, lhs, i), (b, rhs, j) in zip(segments, segments[1:], strict=False):
        if i is None or j is None:
            continue
        strong = bool(re.search("[。!?;]", line[a.end() : b.start()]))
        left, right = corpus[i], corpus[j]
        pairs += 1
        same = left.row == right.row
        counts["turns"] += not same
        counts["changed"] += left.speaker != right.speaker
        counts["back"] += i > j
        counts["local"] += same and i <= j <= i + 1
        if i == j:
            counts["together"] += 1
        if not same:
            if not strong and not SUBJECT_RE.search(b[0]):
                add("splice")
            if left.question != right.question:
                add("conversation")
            if left.speaker != right.speaker and not strong:
                add("cross_voice")
        trigger = cues.CONCEPT.search(rhs) or cues.MEDIUM.search(lhs) or RELATION.search(rhs)
        if trigger:
            add("bridge")
            if not same and not strong:
                add("jump")
                points.extend([i, j])
            nearby = corpus[max(0, j - 1) : j + 2]
            if not any(
                RELATION.search(z.text) or cues.CONCEPT.search(z.text)
                for z in nearby
                if z.row == right.row
            ):
                add("unmarked")
            if not same and (left.question or right.question):
                add("attached_question")
            if not same or i > j or j > i + 3:
                add("distant_relation")
    for k, v in counts.items():
        add("edge_" + k, ratio(v, pairs))

    # A diagnostic trace can point to a contrast, never attach it as a citation.
    anchors = []
    for p in [
        *points,
        *centers,
        *(s[2] for s in segments),
        max(graph.cited, key=lambda i: (len(corpus[i].text), -i)),
    ]:
        if p is None:
            continue
        u = corpus[p]
        if any(v["ref"] == local[u.row]["id"] for v in anchors):
            continue
        anchors.append(
            dict(
                ref=local[u.row]["id"],
                start=u.start,
                end=u.end,
                cited=u.cited,
                kind="anchor" if u.cited else "contrast",
            )
        )
        if len(anchors) >= 2 and any(x["cited"] for x in anchors):
            break
    return feats, anchors
