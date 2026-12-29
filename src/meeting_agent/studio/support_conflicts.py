"""High-specificity role contrasts independent of the learned operating point.

Only a directed exchange with both ends grounded, two distinct parallel
assignments, or a second-person request restated as a first-person plan can
supply these findings. Do not infer roles from nearby attendance or titles.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition

TERM = r"[\u3400-\u9fff0-9a-z·]{2,12}"
TRANSFER = re.compile(
    rf"({TERM}?)(?:将|会|已|负责)?向({TERM}?)(提交|交付|移交|发送|汇报|提供)(.{{3,48}})"
)
BIND = re.compile(rf"({TERM}?)(?:主要|专门)?负责(?:办理|落实)?(.{{3,40}})")
CONTACT = re.compile(
    r"(?:敬请|请您|请各位|请大家|请投资者|恳请|请)(?:及时|继续|届时|密切)?(关注|查阅|参阅|联系|咨询|查看|留意)([^,。!?;]{2,40})"
)
COMMIT = re.compile(
    r"(?:本公司|公司|集团|答复方|回应方|我们)(?:表示|说明|回复|提出|回应|承诺)?(?:后续|未来|下次)?(?:将会|将|会)(?:及时|继续|届时|密切)?(关注|查阅|参阅|联系|咨询|查看|留意)([^,。!?;]{2,40})"
)
MODAL = re.compile(
    r"以往|曾经|可能|不是|尚未|仍未|预计|应该|或许|如果|除非|是否|能否|暂时|考虑|或者|拒绝|不同意|不再|最终|更正|修改|改为|并非|没有|假设|才会|仍需|建议|据说|之前|改由|不负责|切勿|[?？]"
)
SEGMENT = re.compile(r"[^,，。!?！？;；\n]+")
SKIP = re.compile(
    r"同时|共同|其他|分别|一起|我们|你|委托|请|若|任何|可以|等|由|、|和|及|而非|不是|改|不要|[^a-z]或|不应|的"
)
OBJECT_SKIP = re.compile("以上|以下|后者|前者|其中|这项|此项|另一个|上述|分别")
ROLE = re.compile(
    r"(?:客户群体|客户群|客户|供应商|销售对象|采购对象|经销商|责任单位|生产商|接收方|供货方|执行方|接收人|负责人)"
)
LABEL = re.compile(r"(?:主要|的|核心)?(" + ROLE.pattern + r")(?:主要)?(?:包括|为|是|有)(.+)")


@dataclass(frozen=True)
class Segment:
    source: dict
    start: int
    end: int
    line: str

    def mark(self):
        return proposition.Support(self.source["id"], self.start, self.end).public()


def slices(items):
    for t in items:
        raw = t["text"]
        for part in SEGMENT.finditer(raw):
            value = roles.norm(part[0]).strip()
            if value:
                yield Segment(t, part.start(), part.end(), value)


def directed(x):
    if (
        (m := TRANSFER.fullmatch(x))
        and not SKIP.search(m[1] + m[2])
        and not OBJECT_SKIP.search(m[4])
    ):
        if m[1] != m[2] and not any(s in m[4] for s in ("不", "还", "未", "再", "另", "无")):
            return m[1], m[2], m[3] + m[4]


def task(x):
    if (m := BIND.fullmatch(x)) and not SKIP.search(m[1]) and not OBJECT_SKIP.search(m[2]):
        return m[1], m[2]


def assignment(records, piece):
    if pair := directed(piece):
        links = [(m, r) for r in records if (m := directed(r.line))]
        a, b, target = pair
        if not any(m == pair for m, _ in links):
            for other, proof in links:
                if other == (b, a, target):
                    return [proof.mark()]
    if job := task(piece):
        tasks = [(m, r) for r in records if (m := task(r.line))]
        a, target = job
        if not any(m == job for m, _ in tasks):
            for (other, prev), proof in tasks:
                if a == other or target != prev:
                    continue
                for (person, body), source in tasks:
                    if person == a and body != target and source != proof:
                        return [proof.mark(), source.mark()]
    return []


def column(records, claim):
    # Verify the direction of a repeated list such as departments followed
    # by their assigned leads. Do not transpose column headings into values.
    entries = {}
    for part in records:
        m = LABEL.search(part.line)
        if not m or not m.start() or m.start() > 22:
            continue
        left = part.line[: m.start()].strip("的")
        if not left or len(left) < 2:
            continue
        entries.setdefault(m[1], []).append((left, m[2], part))
    for clause in SEGMENT.findall(claim):
        m = LABEL.search(clause)
        if not m:
            continue
        records_for = entries.get(m[1], [])
        if len(records_for) < 2:
            continue
        listed = {x for x in m[2].split("、") if len(x) >= 2}
        if len(listed) < 2 or any(x in value for x in listed for _, value, _ in records_for):
            continue
        matching = [r for left, _, r in records_for if any(s == left for s in listed)]
        if len({r.line for r in matching}) >= 2:
            return [r.mark() for r in matching[:2]]
    return []


def same_subject(question, plan):
    # A polite request to consult an organization’s published information
    # is not a promise by the organization to consult it. Keep every
    # substantive qualifier. In particular, do not discard a year or name.
    def object_of(match):
        value = re.sub(r"^(?:本|我们)?公司(?:的)?", "", match[2])
        return "网站" if value in ("官网", "官方网站") else value

    return (
        question[1] == plan[1]
        and len(object_of(question)) >= 2
        and object_of(question) == object_of(plan)
    )


def contrast(local, refs, text):
    if (
        not 4 <= len(local) <= 25
        or not 1 <= len(refs) <= 5
        or len(text) > 420
        or len(set(refs)) != len(refs)
        or len({r.get("part") for r in local}) != 1
    ):
        return []
    chosen = [r for r in local if r["id"] in refs]
    if (
        len(chosen) != len(refs)
        or any(len(t["text"]) > 1000 for t in chosen)
        or sum(len(t["text"]) for t in local) > 7200
    ):
        return []
    line = roles.norm(text)
    if MODAL.search(line) or any(line.strip() == roles.norm(t["text"]).strip() for t in chosen):
        return []
    eligible = [r for r in chosen if not proposition.is_question(r)]
    if any(MODAL.search(roles.norm(r["text"])) for r in eligible):
        return []
    if not eligible:
        return []
    records = list(slices(eligible))
    if len(records) > 70:
        return []
    for piece in SEGMENT.findall(line)[:20]:
        if marks := assignment(records, piece):
            return marks
    if ROLE.search(line) and "、" in line and (pair := column(records, line)):
        return pair
    if (action := COMMIT.search(line)) and not any(
        COMMIT.search(roles.norm(t["text"])) for t in chosen
    ):
        for r in records:
            if (ask := CONTACT.search(r.line)) and same_subject(ask, action):
                return [r.mark()]
    return []
