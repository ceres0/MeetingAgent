"""Trace unsupported edits within a statement, preserving the original source offsets.

Mask the text of a question, the named speaker and each cited turn separately.
What disappears under each intervention? The classifier uses only the shape
and distribution of those losses, never words, people, institutions or dates.
"""

import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise

from meeting_agent.studio import exchange_check as turns
from meeting_agent.studio import joint_evidence as joint
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition
from meeting_agent.studio.turn_alignment import GENERIC, Alignment, shingles, surface

PARTS = joint.SEGMENT
PLAIN = re.compile(r"[。;!?\n]")
CONCEPT = re.compile(
    r"意图(?:是|在于)?|意在|旨在|以期|用以|目的(?:是|在于)|致力于|有助于|进而|从而|意欲|借此|以便|为此|"
    r"以(?=控|减|达|确|提|实|推|带|加|增|响|应|促|降|保|解|防|支|争|避|完|让|满|使|化|维)|"
    r"为了|来源于|由此|凭借|有利于|使得|(?<!原)因(?!(?:素|应|果|此|缘))|得益于|归因于|引发|因此|导致|(?<!制)造成|带来|驱动|促使"
)
MEDIUM = re.compile("通过|利用|藉由|借助|采用|基于|依靠|依托|透过|以此|凭借|借由")
CHANGE = re.compile(
    "推动|促进|提升|提高|增加|带动|减少|改善|降低|增强|扩大|实现|支持|保障|加快|确保|强化|解决|加大|联动|协同|助力|应对"
)
RESPONSIBLE = re.compile(
    "负责|执行|提出|提供|主管|供应|投资|承担|发言人|确认|批准|授权|转让|推荐|记录|建议|认为|承诺|说明|指出|提到|报道|介绍|主张|表示|要求|接受|同意|实施|决定|合作|主要由"
)
TITLE = re.compile(
    r"(?:(?:[一-鿿]{1,3})?(?:董事长|副总|秘书|总监|总经理|总裁|董秘|部长|经理|负责人|老师|教授|[一-鿿]总)(?:先生|女士)?)(?=(?:明确|曾|也|还)?(?:表示|回答|指出|回复|确认|认为|说明|介绍|提及|提出|称|说|提到))"
)
QUESTION = re.compile(
    "是否|可能吗|为何|如何|会不会|有没有|有无|能否|希望|建议|想问|请问|请教|什么|哪些|怎样|吗|是不是|可不可以|什么时候|有何"
)
QUALIFY = re.compile(
    r"尚待|可能|未必|没有明确|无法确认|未说明|不排除|有望|并不表示|尚未|暂未|还需|若(?!干)|如果|视情况|一旦|暂不"
)
AS_REPORT = re.compile(
    "问题是|提问方|回答了|询问|关心|待核实|无法判断|没有透露|未明确|有无|有否|是否|提问|讨论|未说明|能否|有待|质疑|问及|未知|属于猜测|尚未明确|不清楚|不确定|[?？]"
)
DECLARE = re.compile(
    r"拟(?:在|于|将|定|向)|目前|将|已|正在|计划|表示|说明|考虑|预计|积极|未来|签署|宣布|通过|涉及|有意|肯定|讨论|推动|完成|采用|公布|取得|成立|采用|建设|建立|关注|努力|转向|确认|强调|安排|决定|行动|引入|支持"
)
PASSIVE = re.compile(
    r"受(?:到)?|源自|随着|影响|波动|所致|有所|由于|下行|出现|得益于|恢复|下降|有利于|下跌|回落|向好|改善|增长|上涨|减少"
)
CONTROL = re.compile(
    "提升|降低|增加|提高|扩大|减少|推进|改变|控制|优化|调高|下调|上调|限制|拉动|推动|设立|引入|争取|布局|开拓|加强|压缩|发布"
)
ACCORD = re.compile("正是|没错|是的|对的|确定|同意|赞同|符合|认可|确实如此|没有问题")
REPORT_ONLY = re.compile("请.*(?:披露|公告|定期报告|查阅|关注|年报|回复)|以.*披露.*为准")
ROLE = roles.SUBJECT
MODAL = re.compile(
    "提议|建议|考虑|已有|承诺|同意|认同|认为|保证|希望|估计|提供|调整|根据|预期|会|可以|完成|投入|愿意|计划|预计|负责|申请|决定|提出"
)
CONNECT = re.compile(
    "因为|由于|因此|得益|从而|意图|有助|依托|依靠|引发|旨在|为了|借此|因而|导致|通过|影响|为此|目的|带动|因应|出于|前提"
)
YES_OR_NO = re.compile("有无|会不会|是否|有没有|能否|是不是|可以吗|对不对")
EXPLICIT_ACTION = re.compile(
    r"公司(?:未来|近期|目前|之后|已有|表示|明确|已|正|将|拟|还|也|有|在|会|确定){0,4}(?:计划|承诺|拟|提出|预计|同意|确认|表示|尝试|考虑|决定|开展|负责|启动|采取|推进)"
)
ASK_SPEAKER = {"提问方", "提问", "问", "q", "提问人", "投资者问", "投资者提问", "询问方"}


@dataclass(frozen=True)
class Signal:
    key: str
    points: tuple
    weight: float


def bag(t):
    return {v for _, v in shingles(surface(t)) if v not in GENERIC and not v.isdigit()}


def chunks(t):
    return [s.strip() for s in PARTS.split(t)[:24] if len(s.strip()) >= 3]


def ratio(x, y):
    return len(x & y) / max(1, len(x))


def inspect(local, refs, text):
    if (
        not 4 <= len(local) <= 25
        or not 1 <= len(refs) <= 5
        or not 5 <= len(text) <= 800
        or len(set(refs)) != len(refs)
        or len({v.get("part") for v in local}) != 1
        or any(len(t["text"]) > 1000 for t in local)
        or sum(len(t["text"]) for t in local) > 7200
    ):
        return {}, None
    line = proposition.plain(text)
    notes = [roles.norm(t["text"]) for t in local]
    if not line or any(t["id"] in refs and line == proposition.plain(t["text"]) for t in local):
        return {}, None
    index = Alignment([dict(t, text=t["text"].translate(roles.CHARACTERS)) for t in local], refs)
    if len(index.cited) != len(refs) or turns.exact_report(index, line) is True:
        return {}, None
    questions = {
        j
        for j, t in enumerate(local)
        if index.speakers[j] in ASK_SPEAKER or proposition.is_question(t)
    }
    cited = index.cited
    others = index.context - questions
    responses = cited - questions
    words = lru_cache(maxsize=192)(bag)
    phrase = words(line)
    if len(phrase) < 2:
        return {}, None
    match = lru_cache(maxsize=84)(index.rank)
    spans = [words(s) for s in notes]

    def union(indices):
        return set().union(*(spans[j] for j in indices))

    answers = union(responses)
    common = union(cited)
    competing = union(others) - answers
    premise = union(questions) - answers
    all_terms = answers | premise | competing
    atoms = [
        (m[0], words(m[0]), j)
        for j in sorted(responses)
        for m in list(proposition.SEGMENT.finditer(notes[j]))[:28]
    ]
    facts = Counter()
    leads = []

    def add(name, value=1.0):
        if value > 0:
            facts[name] = max(facts[name], min(1.0, float(value)))

    def cue(key, points, weight):
        if points:
            leads.append(Signal(key, tuple(points), weight))

    def put(f, kind):
        return index.mark(f, kind)

    parts = chunks(line)
    # Compare the best unconstrained atom against a support path that retains
    # the same speaker, source and clause. Character recall is kept separately.
    if not parts:
        return {}, None
    add("size", min(320, len(line)) / 320)
    add("part", len(parts) / 8)
    add("cites", len(cited) / 5)
    add("questions", len(cited & questions) / len(cited))
    add("answer_only", not bool(cited & questions))
    add("reported", bool(AS_REPORT.search(line)))
    add("qualified", bool(QUALIFY.search(line)))
    add("declaration", bool(DECLARE.search(line)))
    add("information", len(phrase) / max(1, len(line)))
    add("new", 1 - ratio(phrase, common))
    add("unknown", 1 - ratio(phrase, all_terms))
    add("foreign", ratio(phrase, competing))
    add("premise", ratio(phrase, premise))
    add("unsupported", 1 - ratio(phrase, answers))
    add(
        "single_loss",
        ratio(phrase, answers) - max((ratio(phrase, spans[j]) for j in responses), default=0),
    )
    add("spread", ratio(phrase, answers) - max((ratio(phrase, v) for s, v, j in atoms), default=0))
    add("operator", len(CONCEPT.findall(line)) / 3)
    add("method", bool(MEDIUM.search(line)))
    add("outcome", len(CHANGE.findall(line)) / 3)
    add("attribution", len(RESPONSIBLE.findall(line)) / 4)
    add("parties", len(set(ROLE.findall(line))) / 4)
    add("many", bool(re.search("双方|各方|均已|大家|全体|一致|我们都|共同", line)))
    add("digits", bool(re.search(r"\d", line)))
    add("anonymous", any(k in ASK_SPEAKER for k in index.speakers))
    body = "\n".join(notes[j] for j in sorted(responses))
    add("new_link", sum(m[0] not in body for m in CONCEPT.finditer(line)) / 2)
    add("new_control", sum(m not in body for m in CONTROL.findall(line)) / 3)
    add("new_role", sum(m not in body for m in ROLE.findall(line)) / 3)
    add("new_move", sum(m not in body for m in MODAL.findall(line)) / 3)
    add("no_respondent", not bool(responses))
    add("weak_reply", bool(REPORT_ONLY.search(body)))
    add("hedged_source", bool(QUALIFY.search(body)))
    add("lost_caveat", QUALIFY.search(body) is not None and not QUALIFY.search(line))
    add("purpose", bool(re.search("旨在|目的是|意图|以期|意在|从而|以便", line)))
    prior = None
    origins = set()
    floors = []
    for part in parts:
        terms = words(part)
        if len(terms) < 2:
            continue
        d = match(part)
        a = d.top(responses)
        q = d.top(questions)
        o = d.top(others)
        coverage = ratio(terms, answers)
        floors.append(coverage)
        new = 1 - coverage
        add("atom_gap", new)
        add("ask_change", ratio(terms, premise))
        add("unquoted", ratio(terms, competing))
        add("origin_gap", coverage - max((ratio(terms, vals) for _, vals, k in atoms), default=0))
        add("unanchored", not a or a.longest < 3)
        if a:
            origins.add(a.turn)
            if prior is not None and a.turn != prior:
                add("transition")
            prior = a.turn
            src = notes[a.turn]
            add("echo", a.longest / len(part))
            add(
                "flip",
                bool(re.search("目前|已经|已|将|正在", part))
                and not re.search("已经|已|正在|将", src),
            )
        if o and o.longest >= 4 and o.covered >= 3 and (not a or o.weight > a.weight + 1.5):
            add("outside", ratio(terms, spans[o.turn]))
            if len((terms & spans[o.turn]) - common) >= 3 and not AS_REPORT.search(line):
                cue("credit", [put(o, "context")] + ([put(a, "anchor")] if a else []), 1.2 + new)
        if q and q.longest >= 3 and q.covered >= 2:
            qgap = ratio(terms, premise)
            add("depends", qgap)
            if qgap and YES_OR_NO.search(notes[q.turn]):
                add("proposal", qgap)
            if qgap and q.turn in cited:
                add("prompt_share", qgap)
            if qgap and (not a or q.weight > a.weight):
                add("question_wins", qgap)
            if (
                qgap >= 0.18
                and not AS_REPORT.search(line)
                and not QUALIFY.search(part)
                and (q.longest >= 4 or len(terms & premise) >= 3)
            ):
                pts = [put(q, "question")]
                if a:
                    pts.append(put(a, "anchor"))
                if q.turn + 1 in responses and ACCORD.search(notes[q.turn + 1][:16]):
                    add("confirmed")
                else:
                    cue("premise", pts, 1.25 + qgap)
            if qgap and (DECLARE.search(part) or RESPONSIBLE.search(part)):
                add("action_question", qgap)
        if len(terms) >= 4 and new > 0.25 and a:
            cue("fragment", [put(a, "anchor")], new)
    if floors:
        add("average_loss", 1 - sum(floors) / len(floors))
        add("variance", max(floors) - min(floors))
    add("origins", len(origins) / 4)

    # Test every claimed predicate against a local witness rather than the
    # paragraph-wide collection of words. Limit pairs before scoring.
    relations = []
    for x in PLAIN.split(line)[:12]:
        if not x:
            continue
        for token in list(CONCEPT.finditer(x))[:8]:
            first = x[: token.start()].rstrip(", ").rsplit(",", 1)[-1][-75:]
            second = x[token.end() :].strip(" ,").split(",")[0][:78]
            if len(first) < 3 and "," in x[token.end() :]:
                first, second = x[token.end() :].strip(", ").split(",", 1)
            if min(len(first), len(second)) >= 3:
                relations.append((first, second, token[0]))
        for token in list(MEDIUM.finditer(x))[:4]:
            suffix = x[token.end() :]
            if "," in suffix:
                first, second = suffix.split(",", 1)
                if len(first) >= 4:
                    relations.append((first[-66:], second[:66], token[0]))
        seq = chunks(x)
        for first, second in pairwise(seq):
            if CHANGE.match(second) or re.match("得以|加强|完成|体现|以此|最终|用来", second):
                relations.append((first[-48:], second[:50], ""))
    add("relations", len(relations) / 4)
    for first, second, op in relations[:12]:
        x, y = words(first), words(second)
        x, y = x - y, y - x
        if min(len(x), len(y)) < 2:
            continue
        left, right = match(first).top(responses), match(second).top(responses)
        a, b = ratio(x, answers), ratio(y, answers)
        add("direction", abs(a - b))
        add("new_target", max(0, a - b))
        add("new_origin", max(0, b - a))
        add("endpoints", min(a, b))
        add("premise_target", ratio(y, premise))
        add("premise_origin", ratio(x, premise))
        if op not in body:
            add("op_added")
        scores = [(min(ratio(x, v), ratio(y, v)), s, k) for s, v, k in atoms]
        joint = max((v for v, _, _ in scores), default=0)
        single = max((min(ratio(x, spans[k]), ratio(y, spans[k])) for k in responses), default=0)
        licensed = max(
            (v for v, s, k in scores if (op and op in s) or CONNECT.search(s)), default=0
        )
        add("single_gap", min(a, b) - single)
        add("together_gap", min(a, b) - joint)
        add("connect_gap", min(a, b) - licensed)
        add("licensed", licensed)
        add("joint", joint)
        if not left or left.longest < 3:
            continue
        q = match(second).top(questions)
        if q and q.longest >= 3 and ratio(y, premise) > 0.23 and b < 0.48:
            add("goal_in_question", ratio(y, premise))
            cue("goal", [put(left, "anchor"), put(q, "question")], 2 + ratio(y, premise))
        if right and right.longest >= 3:
            distinct = left.turn != right.turn
            split = distinct or left.end <= right.start or right.end <= left.start
            if distinct:
                add("two_sources")
            if split and joint < 0.55 and (min(a, b) - joint > 0.18 or op and op not in body):
                add("dispersed", min(a, b) - joint)
                cue("link", [put(left, "cause"), put(right, "effect")], 1.5 + min(a, b) - joint)
            if not distinct and split and op:
                lo, hi = sorted((left, right), key=lambda q: q.start)
                across = local[lo.turn]["text"][lo.end : hi.start]
                if PLAIN.search(roles.norm(across)):
                    add("reset", min(a, b))
                if op not in roles.norm(across):
                    add("splice", min(a, b))
        if min(a, b) < 0.5 and a > 0.36 and len(y) >= 3 and left.longest >= 4:
            cue("goal", [put(left, "anchor")], 1.22 + a - b)
    # Rather than assuming the person greeted in a question is the speaker,
    # compare an explicit role signature to the person or team being addressed.
    for m in list(TITLE.finditer(line))[:5]:
        term = m[0].removeprefix("公司")
        if term in body or term in index.speakers or len(term) < 2:
            continue
        prompt = match(term).top(questions)
        if not prompt or prompt.longest < len(term):
            continue
        if not re.search(r"您好|你好|请问|想问|您[好对说能]", notes[prompt.turn]):
            continue
        reply = match(line[m.end() : m.end() + 45]).top(responses)
        if not reply:
            continue
        add("addressee")
        cue("address", [put(prompt, "question"), put(reply, "anchor")], 3.0)
    for actor, claim in list(turns.introductions(index, line))[:8]:
        own = {j for j in responses if index.speakers[j] == actor}
        if not own or actor in ASK_SPEAKER or actor == "答复方":
            continue
        add("voice")
        allowed = union(own)
        for part in chunks(claim)[:6]:
            key = words(part)
            if len(key) < 3:
                continue
            ranking = match(part)
            rival = ranking.top(responses - own)
            mine = ranking.top(own)
            if not rival or rival.longest < 3:
                continue
            ratio_r = ratio(key, spans[rival.turn])
            missing = ratio(key, spans[rival.turn] - allowed)
            add("actor_gap", missing)
            add("rival", ratio_r - ratio(key, allowed))
            if (
                not AS_REPORT.search(part)
                and actor not in notes[rival.turn]
                and missing > 0.34
                and rival.covered >= 3
            ):
                cue(
                    "speaker",
                    [put(rival, "voice")] + ([put(mine, "contrast")] if mine else []),
                    1.85 + missing,
                )
    if not AS_REPORT.search(line):
        # An agentive rewrite of an event whose source only mentions
        # a fluctuation, especially next to the real mitigating action.
        for change in list(CONTROL.finditer(line))[:9]:
            term = re.split(
                "[和及、与并]", PARTS.split(line[change.end() :], maxsplit=1)[0], maxsplit=1
            )[0][:12]
            if len(term) < 3 or change[0] + term[:3] in body:
                continue
            hit = match(term).top(responses)
            if not hit or hit.longest < 3:
                continue
            k = hit.turn
            around = roles.norm(local[k]["text"][max(0, hit.start - 13) : hit.end + 10])
            if PASSIVE.search(around) and not re.search(
                re.escape(change[0]) + ".{0,3}" + re.escape(term[:3]), around
            ):
                add("external_state")
                if MEDIUM.search(line[max(0, change.start() - 14) : change.start()]) and re.search(
                    "价格|成本|利率|汇率|需求|行情|环境|运价|利息|利差|原料|市况", term
                ):
                    add("event_as_action")
                    cue("agency", [put(hit, "contrast")], 2.35)
        if EXPLICIT_ACTION.search(line):
            add("commitment")
        # A recipient can be repeated as the subject of a second clause
        # and accidentally inherit another party's commitment.
        for decl in list(re.finditer("承诺|承担|负责|提交|申请|增持|收购|交付|批准|组织", line))[
            :8
        ]:
            scope = PLAIN.split(line[: decl.start()])[-1]
            tail = PARTS.split(line[decl.end() :])[0][:34]
            actors = list(
                re.finditer(
                    "(?:^|,)(公司|本公司|我司|子公司|股东|集团|部门|客户|委托方|对方|合作方|第三方)",
                    scope,
                )
            )
            if len(words(tail)) < 2 or not actors or roles.ROLE_TYPES.get(actors[-1][1]) != "host":
                continue
            anchor = match(tail).top(responses)
            if not anchor or anchor.longest < 4:
                continue
            who = notes[anchor.turn]
            candidates = [
                m
                for m in re.finditer(re.escape(decl[0]), who)
                if ratio(words(tail), words(who[m.end() : m.end() + 48])) >= 0.32
            ]
            if len(candidates) != 1:
                continue
            where = candidates[0]
            after = who[where.end() : where.end() + 80]
            clause = PARTS.split(who[: where.start()])[-1]
            if re.search("子公司|股东|集团|董事|合伙人|承包方|客户|委托方|第三方", clause):
                add("transfer")
                directed = bool(
                    re.search("给(?:本公司|我司|公司|我们)|向(?:我司|本公司|我们)", after)
                )
                if directed:
                    add("inbound")
                if len(clause) >= 2 and not any(
                    k in scope
                    for k in ("该公司", "控股股东", "其承诺", "公司收到", "其子公司", "集团公司")
                ):
                    cue("assignment", [put(anchor, "contrast")], 2.32 + directed)
        # Compare proposed actions with the adjacent reply as well as
        # with all replies. A positive confirmation defeats this test.
        for p in parts:
            if not (DECLARE.search(p) or RESPONSIBLE.search(p)) or len(words(p)) < 3:
                continue
            q = match(p).top(questions)
            if not q or q.longest < 3 or q.turn + 1 not in responses:
                continue
            a = q.turn + 1
            if index.speakers[q.turn] not in ASK_SPEAKER or index.speakers[a] != "答复方":
                continue
            if re.search(
                "建议|可能|待核实|希望|没有|无计划|尚未|无法|是否|关注公告|以公告|不确定", p
            ):
                continue
            act = match(p).top({a})
            target = words(p)
            original = notes[a]
            local_gap = ratio(target, spans[q.turn] - spans[a])
            global_gap = ratio(target, premise)
            if local_gap <= 0.12 and global_gap <= 0.12:
                continue
            add("leak", local_gap)
            add("echo_elsewhere", local_gap - global_gap)
            if REPORT_ONLY.search(original):
                add("deferral", local_gap)
            if EXPLICIT_ACTION.search(p):
                add("declared_premise", global_gap)
                if REPORT_ONLY.search(original) and local_gap >= 0.30:
                    add("deferred_action")
            if not (
                ACCORD.search(original[:48]) or re.search("同意|明确|确认|决定|承诺", original)
            ):
                if EXPLICIT_ACTION.search(p) and (
                    global_gap > 0.18 or REPORT_ONLY.search(original) and local_gap > 0.30
                ):
                    cue(
                        "premise",
                        [put(q, "question")] + ([put(act, "anchor")] if act else []),
                        2.3 + local_gap,
                    )
    if not leads:
        return dict(facts), None
    lead = max(leads, key=lambda s: s.weight)
    add("converge", len({lead.key for lead in leads}) / 4)
    add("support_" + lead.key)
    return {k: round(float(v), 5) for k, v in facts.items()}, lead
