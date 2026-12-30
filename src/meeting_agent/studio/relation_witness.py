"""Test concentrated support for claims which change a binding, not the content.

Use the dates and actual speaker labels in this local window. An uncited
sentence may locate a competing subject, never supply the answer. The
returned excerpts are offsets into the unmodified source sentences.
"""

import re
from collections import defaultdict

from meeting_agent.studio import premise_map as m

CHANGE = re.compile("现在|后来|如今|直到|目前|之后才|转为|转向|开始转做|才进入")
PURPOSE = re.compile(
    m.END.pattern
    + "|原计划|是想|为了|希望|打算|目标|特意|原意|初衷|愿景|志在|意在|计划|有意|起初就|准备|立志|目的"
)
DISTRIBUTE = re.compile(
    r"(?:都|均|各自|分别|一致|共同)(?:曾|明确)?(?:提出|认为|表示|称|说|支持|同意|否认|要求|承诺|负责|反对|确认|接受|主张|宣布)"
)
AFFIRM = re.compile(
    r"^(?:我|我们|是|对|完全|这点|也|我方|跟前面|和前面){0,4}(?:赞同|认同|同意|一样|如此|也是|没错|确实|是的|是这样|对的|共同|一致)|同样|没意见|跟.+一样|我们也|同上|没有异议"
)
DELEGATED = re.compile(
    r"(?:由|交给|委托)([一-鿿a-z]{2,10}?)(?:来|牵头)?(?:负责|执行|落实|承担|交付|办理)"
)
FINAL = re.compile(
    "已(?:经)?(?:确定|敲定|安排|签署|获批|指定|同意|决定|确认|批准|定下)|正式(?:批准|授权|指派)|最终(?:决定|同意|确认)|一致(?:通过|同意|决定)"
)
INTENT = re.compile("征求|是否|未|没有|计划|可能|尚|待定|否认|希望|建议|如果|假设|或许|吗|[?？]")
OWN = re.compile("我们|我方|我司|本公司|本团队|本部门")
LEVEL = re.compile(r"^[a-z一-鿿·]{2,8}$|^(?:发言人|参会者)[a-z]$")
ROLE = re.compile(
    "^(?:报告人|董事长|参会者|发言人|主持人|记者|代表|嘉宾|同事|媒体|未知|用户|客户|公司|我们|部门|团队|小组|大家)$"
)
SPECIFIC = re.compile(
    r"^.{0,2}(?:有些|部分|一些|大家|比如|讨论|听说|他说|主张|原因|事情|这次|问题|当前|无论|建议|预测|回答|行业|我们|他们|自己)"
)
PAST = re.compile(m.HISTORY.pattern + "|当年|初期|早期|年初|当初")
EARLY = re.compile(
    r"当年|此前|最初|投资|早期|起初|出资|创立|成立|收购|当时|创业|最早|原来|当初|年前"
)


def artifact(key, local, *units):
    return key, [m.point(local, x) for x in dict.fromkeys(units)]


def timeline(line, local, sources):
    # A concrete target occurs only after the explicit change. If the
    # source also mentions a goal, or attests to that target earlier,
    # this direct check cannot establish a change of meaning.
    if not (end := m.END.search(line)) or CHANGE.search(line) or INTENT.search(line):
        return None
    before = line[: end.start()]
    if not EARLY.search(before) or any(PURPOSE.search(unit.text) for unit in sources):
        return None
    goal = m.terms(re.split("[,。:;!?]", line[end.end() :])[0])
    if len(goal) < 2:
        return None
    for i, unit in enumerate(sources):
        if unit.question or not (change := CHANGE.search(unit.text)):
            continue
        history = (
            "".join(x.text for x in sources[:i] if x.row == unit.row) + unit.text[: change.start()]
        )
        if not PAST.search(history):
            continue
        old = goal & m.terms(history)
        target = goal & m.terms(unit.text[change.end() :])
        if len(target - old) < 2 or len(target) < len(goal) * 0.36:
            continue
        if any(len(s.grams & goal) >= 2 for s in sources if s.row != unit.row):
            continue
        observed = m.terms(before)
        prior = [s for s in sources[: i + 1] if s.row == unit.row and not s.question]
        anchor = max(prior, key=lambda x: len(x.grams & observed))
        if observed & m.terms(history):
            return artifact("time", local, anchor, unit)
    return None


def shared(line, local, sources):
    # Resolve literal names as well as anonymous labels. An unqualified
    # collective summary does not license this stricter test.
    f = DISTRIBUTE.search(line)
    if not f or f.start() > 42 or f.start() < 4:
        return None
    prefix = line[: f.start()]
    claims = re.split(r"、|以及|和|与|及", prefix)
    if not 2 <= len(claims) <= 5:
        return None
    names = []
    for item in claims:
        if names and re.fullmatch("[a-z]", item) and m.ROLE.fullmatch(names[0]):
            item = names[0][:-1] + item
        if not LEVEL.fullmatch(item) or ROLE.fullmatch(item):
            return None
        names.append(item)
    if len(set(names)) != len(names):
        return None
    by = defaultdict(list)
    for unit in sources:
        if not unit.question:
            by[unit.author].append(unit)
    if not set(names) <= by.keys() or any(
        AFFIRM.search(x.text)
        or re.search(
            r"这个(?:问题|话题|观点|看法|说法)|这一点|同感|以上|上述|刚才|说得对|沿用", x.text
        )
        for x in sources
    ):
        return None
    predicate = re.split("[,。;!?]", line[f.end() :].lstrip(",:"))[0]
    target = m.terms(predicate)
    if len(target) < 5 or re.match("因|由于|虽然|考虑到|根据|既然|如果|除非|鉴于", predicate):
        return None
    for name in names:
        positive = max(by[name], key=lambda x: len(x.grams & target))
        if len(positive.grams & target) < 0.65 * len(target):
            continue
        for other in names:
            group = by[other]
            if other == name or len("".join(x.text for x in group)) < 10:
                continue
            rival = set().union(*(x.grams for x in group))
            if not rival & target:
                return artifact("shared", local, positive, group[0])
    return None


def reassigned(line, local, rows, sources):
    # Restrict the proof to a named prefix competing with a first-person
    # answer from another speaker. Never make an identity decision based
    # on a question, on a first name inside another word, or on a title.
    if not (head := m.owner_prefix(line)) or SPECIFIC.search(head) or ROLE.fullmatch(head):
        return None
    if any(head in x.text or head in x.author for x in sources):
        return None
    if any(head in x.text and x.question for x in rows):
        return None
    if not re.fullmatch(r"[一-鿿]{2,10}", head) or head.endswith(
        ("总", "先生", "女士", "博士", "老师", "代表", "经理", "负责人")
    ):
        return None
    rest = m.terms(line[len(head) :])
    if len(rest) < 9:
        return None
    for answer in sources:
        if (
            answer.question
            or not OWN.search(answer.text)
            or len(rest & answer.grams) < 0.65 * len(rest)
        ):
            continue
        if any(x.author == answer.author and head in x.text for x in rows):
            continue
        for rival in rows:
            if rival.ref or rival.question or rival.author == answer.author or not rival.author:
                continue
            if not re.match(
                r"^(?:我们的|来自|关于|此前|我们|我在|未来|目前)?" + re.escape(head), rival.text
            ):
                continue
            if len(rival.grams & rest) > 0.15 * len(rest) or len(rival.text) < 12:
                continue
            return artifact("actor", local, answer, rival)
    return None


def assigned(line, local, sources):
    # A named authorization in a claim has to be locatable as a decision.
    for phrase in m.SENTENCE.findall(line):
        concrete = next(
            (s for s in phrase.split(",") if FINAL.search(s) and not INTENT.search(s)), None
        )
        if not concrete or "?" in phrase:
            continue
        role = DELEGATED.search(concrete)
        if not role or ROLE.fullmatch(role[1]):
            continue
        if any(role[1] in s.text or role[1] in s.author or FINAL.search(s.text) for s in sources):
            continue
        topic = m.terms(phrase)
        related = max(sources, key=lambda s: len(s.grams & topic))
        if len(related.grams & topic) >= 2 and len(m.terms(concrete) - related.grams) >= 5:
            return artifact("authorization", local, related)
    return None


def find(local, refs, text):
    line = m.roles.norm(text)
    joint = DISTRIBUTE.search(line)
    time = m.END.search(line)
    explicit = FINAL.search(line)
    subject = m.owner_prefix(line)
    if not (joint or time or explicit or subject):
        return None
    rows = list(m.segments(local, refs))
    sources = [t for t in rows if t.ref]
    if not sources or not all(s.author for s in sources):
        return None
    return (
        (assigned(line, local, sources) if explicit else None)
        or (shared(line, local, sources) if joint else None)
        or (timeline(line, local, sources) if time else None)
        or (reassigned(line, local, rows, sources) if subject else None)
    )
