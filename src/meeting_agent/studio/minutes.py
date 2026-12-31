"""Offline agent tools: extract attributable statements, answer by excerpt, never execute.

Every presentation item points back to one or more turn IDs. Calendar calculations
are deliberately narrower than keyword detection and keep the original phrase.
"""

import re

from meeting_agent.semantic_dates import derive_due_date
from meeting_agent.studio.commitments import (
    DELIVERY_BY,
    annotated,
    english_commitment,
    is_placeholder,
    plausible_chinese,
    protocol_noise,
    withdrawn_entries,
)
from meeting_agent.studio.constraints import cautious, check_excerpt_numbers
from meeting_agent.studio.dialogue import exchange, scope_mismatch, within_period
from meeting_agent.studio.evidence import EvidenceIndex, excerpt_for_question, terms
from meeting_agent.studio.markers import interpret, review_title
from meeting_agent.studio.multipart import with_parts
from meeting_agent.studio.outcomes import agenda, highlights, lookup
from meeting_agent.studio.overview import overview
from meeting_agent.studio.promises import request_cues, review_cues
from meeting_agent.studio.recording_checks import screen
from meeting_agent.studio.records import filings, source_record
from meeting_agent.studio.spoken_work import ambiguous_label, followup_cues, historical_or_live
from meeting_agent.studio.word_pairs import lookup as word_lookup
from meeting_agent.studio.word_pairs import visible as word_rows

DECISION = re.compile(
    r"(?:最终|正式|一致|本次|我们|大家|今天|会议|会上|现场|小组|团队|现在|通过表决)决定(?!权|性)"
    r"|(?:^|[：:，,。])(?:决定(?:[：:]|采用|保留|取消|先|把|将|由|不再)|敲定|确定采用|拍板|结论[：:])"
    r"|达成一致|一致同意|确认采用|确定采用|确认改为|就按.{1,65}执行|表决通过|全票通过"
    r"|\b(?:we (?:have |just )?(?:decided (?:to|that|not to)|agreed (?:to|that|on))"
    r"|it (?:was|is) (?:agreed|decided) (?:that|to)|(?:motion|proposal|amendment) (?:is |was |has been )?(?:approved|adopted|carried|passed)"
    r"|(?:board|council|committee) (?:voted|agreed|resolved) to)\b",
    re.I,
)
_HYPOTHETICAL = re.compile(
    r"举个例子|举例来说|比如|打个比方|可能|大概|上次|当年|去年|假设|假如|正在考虑|"
    r"\b(?:suppose|hypothetical|example|unsure|previously|whether|maybe|last week|last year|haven't|hadn't|didn't)\b",
    re.I,
)
OPEN = re.compile(
    r"没(?:有)?定|(?:尚未|未能?|没有|仍未|未曾|难以|有待|还没)(?:达成一致|形成决议|作出决定)|尚未|还未|还没|待定|有待|待确认|未确定|没讨论|未讨论|待讨论|待解决|待核实|没有结论|下次再|[?？]$|\b(?:TBD|unresolved|open question|not decided)\b",
    re.I,
)
RISK = re.compile(
    r"风险|隐患|阻塞|卡在|阻碍|瓶颈|可能延期|故障|超标|超时|缺口|依赖于|\b(?:risk|blocked|blocker|delayed|outage)\b",
    re.I,
)
TENTATIVE = re.compile(
    r"提议|建议|可以考虑|或许|不如|能不能|考虑让|暂时考虑|暂定|希望|要不|打算|计划让|看能否|\b(?:suggest|propose|might|could|maybe|tentative)\b",
    re.I,
)
NEGATIVE = re.compile(
    r"不再|暂不|不需要|不用|取消|撤销|放弃|作废|否决|别让|不做|不要|无需|已(?:经)?完成|上次.+负责|没有决定|未决定|\b(?:cancelled|canceled|no longer|not going to|did not|already done)\b",
    re.I,
)
CONDITION = re.compile(
    r"如果|只有|待.{1,32}(?:通过|确认|到位)后|前提是|必须先|等.{1,30}再|通过后|批准后|(?:确认|批准|完成|验收|核准|取得).{1,20}后[，,]|才能|才可|否则|\b(?:only if|if |unless|once |subject to)\b",
    re.I,
)

# "等排班后再指定负责人" is a staffing gap, not an execution prerequisite.
_ASSIGNMENT_ONLY = re.compile(
    r"(?:负责人|人选|经办人)?等[^，,。；;!?？]{0,20}再(?:指定|分配|确定|安排)(?:负责人|人选|经办人)?(?=[，,。；;!?？]|$)"
)


def has_condition(text):
    def strip(match):
        return "" if re.search(r"负责人|人选|经办人", match.group()) else match.group()

    return bool(CONDITION.search(_ASSIGNMENT_ONLY.sub(strip, text)))


CHANGE = re.compile(
    r"更正|改由|改为|改到|调整为|替代|推迟到|延期至|纠正|此前.+作废|改成|取消|撤销|\b(?:instead|change(?:d)? to|correction|rescheduled)\b",
    re.I,
)
DATE = re.compile(
    r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)|(?:\d{4}\s*年\s*)?[0-9一二三四五六七八九十]{1,3}\s*月\s*[0-9一二三四五六七八九十]{1,3}\s*[号日]|(?:下下|这|本|下)?周[一二三四五六日天]|今天|明天|后天|月底|下周末|本周末|下周内|\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|tomorrow|today)\b",
    re.I,
)
AMBIGUOUS = re.compile(
    r"大概|大约|左右|可能|争取|预计|尽量|暂定|待定|不一定|尚未|不早于|不晚于.+或|非(?:常)?确定|不确定"
)
NAME = r"[\u3400-\u9fff·]{2,4}?|[A-Za-z][\w.-]{0,38}?"
# Keep scope adverbs with the verb instead of absorbing them into the owner.
_RESPONSIBLE = r"(?:只|仅)?负责"
_DENIES_ROLE = re.compile(r"(?:不|未|没|并非|不必|无需)(?:来|会|将)?负责")
ACTION = re.compile(
    rf"(?:^|[，,。；;！!：:\s])(?:那|好[的啊]?，?|这部分|这件事|接下来|确认)?"
    rf"(?:(?:{DATE.pattern})前?)?(?:改由|交给|由|请)?(?P<name>我|{NAME})"
    rf"(?:将会|将负责|会负责|会在|{_RESPONSIBLE}|来负责|(?<!未)(?<!原)来|会(?=把|发|写|提交|整理|跟进|处理|更新|同步|完成|补|安排|确认|在|联系|准备|做|给|把|跟|明天|下周|本周|这周|周)|"
    rf"(?=\s*(?:今天|明天|后天|(?:这|本|下)?周[一二三四五六日天]).{{0,6}}(?:完成|提交|更新|交付|发送|发给|整理|核对|确认)))"
    rf"\s*(?P<task>.+)"
)
ENGLISH_ACTION = re.compile(
    r"^(?P<name>I|[A-Z][a-zA-Z-]{1,35})\s*(?:will |'ll |’ll |is responsible for )(?P<task>.+)"
)
PASSIVE = re.compile(
    rf"(?:^|[,，。;；])(?P<task>[^，,。！；;]{{2,80}}?)(?:改由|交给|由)(?P<name>我|{NAME}){_RESPONSIBLE}(?=[，,。；;]|$)"
)
_VERB = r"(?:检查|整理|发送|更新|完成|提交|复测|核对|撰写|编写|联系|交付|撰稿|核实|准备|汇总|修复|跟进|监控|编制|排查|设计|起草|制作|复核|演示|分发|打包|核验|审批|通知|同步|安排|确认|测试|维护|发布|写)"
_DIRECT = re.compile(
    rf"(?:(?:确认|确定|决定|改)由|^由)(?P<name>我|{NAME})(?:{_RESPONSIBLE}|来)?(?:在|于)?\s*"
    rf"(?:{DATE.pattern})?(?:之前|前)?\s*(?P<task>{_VERB}.+)"
)
_OBJECT_FIRST = re.compile(
    rf"^(?P<object>[^，,。！？；;：:]{{2,42}}?)(?:由我(?:来)?|我来)(?P<verb>{_VERB})(?=，|,|。|$)"
)
_REQUIREMENT = re.compile(
    rf"^(?P<task>[^，,。！？；;：:]{{2,60}}?)(?:必须|需要|务必|须)在?\s*(?P<due>{DATE.pattern})"
    r"\s*(?:之前|前)?(?:完成|交付|提交)"
)
EXPLICIT = re.compile(
    r"(?:^|[：:，,;；\s])(?:行动项?|待办(?:事项)?|任务|TODO|Action(?: item)?)\s*[：:]\s*([^；;。]+)",
    re.I,
)
ASSIGNEE = re.compile(
    r"(?:负责人|执行人|owner|assignee)\s*[：:为是]\s*([^。；;，,、\s]{1,80})", re.I
)
UNASSIGNED = {
    "待定",
    "未定",
    "未指定",
    "未知",
    "待确认",
    "TBD",
    "待分配",
    "某人",
    "大家",
    "我们",
    "团队",
    "谁",
    "需要",
    "还没",
    "没有",
    "后续",
    "可以",
    "谁来",
    "负责",
}
KINDS = ("decisions", "actions", "risks", "questions", "proposals", "changes")


def sentences(text: str):
    return [
        m.group().strip()
        for m in re.finditer(r".+?(?:[。！？!?]+|(?<!\d)\.(?=\s|$)|\n|$)", text)
        if m.group().strip()
    ]


def date_fields(text, doc):
    context = re.sub(r"负责人[：:]\s*(?:待定|未知|未定)", "", text)
    tokens = DATE.findall(context)
    raw = " / ".join(tokens)[:100] or None
    due = derive_due_date(raw, doc["meeting_date"], doc["meeting_timezone"])
    if len(tokens) != 1 or AMBIGUOUS.search(context):
        due["due_date"] = None
    if (
        due["due_date"]
        and doc["meeting_date"]
        and due["due_date"] < doc["meeting_date"]
        and not re.match(r"\d{4}", raw)
    ):
        due["due_date"] = None
    return {"due_raw": raw, "due_date": due["due_date"]}


def action_for(text, turn, doc):
    if TENTATIVE.search(text) or NEGATIVE.search(text) or text.endswith(("?", "？")):
        return None
    explicit = EXPLICIT.search(text)
    assigned = ASSIGNEE.search(text)
    direct = _DIRECT.search(text)
    inverted = _OBJECT_FIRST.match(text)
    requirement = _REQUIREMENT.match(text)
    english = ENGLISH_ACTION.search(text)
    personal = direct or PASSIVE.search(text) or ACTION.search(text) or english
    if personal and not explicit and not english and historical_or_live(personal):
        return None
    raw_owner = None
    if explicit:
        title = re.split(r"[,，]\s*(?:负责人|截止|owner|due)", explicit[1], flags=re.I)[0]
        owner = assigned[1] if assigned else None
    elif inverted:
        title = inverted["verb"] + inverted["object"]
        owner = turn.get("speaker")
    elif requirement and not personal:
        title = requirement["task"]
        owner = assigned[1] if assigned else None
    elif english:
        commitment = english_commitment(english["name"], english["task"], turn, doc)
        if not commitment:
            return None
        owner, title = commitment
    elif personal:
        # Check only the assignment, not the task description or another clause.
        assignment = text[personal.start("name") : personal.start("task")]
        if personal.re is PASSIVE:
            assignment = text[personal.start("name") : personal.end()]
        if _DENIES_ROLE.search(assignment):
            return None
        owner = raw_owner = personal["name"]
        title = personal["task"]
        if owner not in {"我", "I"} and (
            owner.startswith(
                (
                    "谁",
                    "这",
                    "上次",
                    "不",
                    "没有",
                    "还没",
                    "如何",
                    "将",
                    "要",
                    "请问",
                    "希望",
                    "需要",
                )
            )
            or owner.endswith(("人", "后", "先", "该", "然", "再", "前", "也", "还", "都"))
            or owner in UNASSIGNED
            or DATE.search(owner)
        ):
            return None
    else:
        return None
    if owner in {"我", "I"}:
        owner = turn.get("speaker")
    if owner in UNASSIGNED or is_placeholder(owner) or ambiguous_label(owner, turn):
        owner = None
    title = re.sub(
        rf"^(?:最晚|在|于)?(?:{DATE.pattern})(?:之前|前|上午|下午|晚上)?[，, ]*",
        "",
        title,
        flags=re.I,
    )
    title = re.split(
        r"[,，;；]\s*(?:(?:最晚|最迟|截止|于|预计|争取|在|明天|后天|今天|[本下这]?周|[0-9])|前提是|如果|负责人|替代|取代)",
        title,
        flags=re.I,
    )[0]
    if english:
        title = DELIVERY_BY.split(title, maxsplit=1)[0]
    title = title.strip("。 .；;：:!！")
    if raw_owner and not plausible_chinese(raw_owner, title, text, doc):
        return None
    if len(title) < 2 or title.startswith(("说", "参加", "讨论一下", "到", "了", "看一下情况")):
        return None
    # A retrospective date after an explicit replacement is not a second deadline.
    scheduling = re.split(r"[,，](?:替代|取代|原定|不再按)", text, maxsplit=1)[0]
    dates = date_fields(requirement["due"] if requirement and not personal else scheduling, doc)
    # A date inside the object of a verb can name the record being handled.
    if dates["due_raw"] and re.search(re.escape(dates["due_raw"]) + r"\s*的", title):
        dates = {"due_raw": None, "due_date": None}
    condition = text if has_condition(text) else None
    return {
        "text": title[:200],
        "refs": [turn["id"]],
        "owner": owner,
        "condition": condition,
        **dates,
    }


def excerpt(text, limit=180):
    return text if len(text) <= limit else text[: limit - 1] + "…"


# Separate the lifecycle from the grammar. Only a named action or a unique
# immediately preceding commitment by the same speaker can be amended.
_RETRACT = re.compile(
    r"取消|撤销|不再(?:做|执行|安排)|不用再|不用做|无需(?:再|执行)|不需要再|作废|撤回|cancel(?:led|ed)?\b",
    re.I,
)
_RESCHEDULE = re.compile(
    r"改到|改至|推迟|延期|调整到|调整至|变更为|改为|延到|提前到|reschedul", re.I
)
_SAME_DATE = re.compile(r"(?:时间|日期|交期|期限|截止日)(?:不变|照旧|保持原样)")
_THIS_TASK = re.compile(r"^(?:这(?:一)?项(?:工作|任务|行动|待办)?|这件事|刚才那项|上述任务)")
_HISTORY = re.compile(
    r"以前|之前.{1,8}负责|曾经|原来由|已(?:经)?(?:验收|交接|交付|执行完|结束)|负责的(?:工作|模块|部分|项目)"
)
_TENTATIVE_COMMITMENT = re.compile(
    r"尚未确认|没有确认|还没确认|可能由|暂时由|假设|假如|拟由|不确定|能否"
)
_EXTRA_CLAUSE = re.compile(
    rf"[,，;；、]\s*(?=(?:另外|同时|然后|并)?(?:请|由)?(?:我|{NAME})(?:将负责|{_RESPONSIBLE}|来|会在))"
)


def split_promises(sentence):
    if TENTATIVE.search(sentence) or sentence.endswith(("?", "？")) or EXPLICIT.search(sentence):
        return [sentence]
    # A prefix such as "如果通过，林航负责…" belongs to that action.
    cuts = [m for m in _EXTRA_CLAUSE.finditer(sentence) if ACTION.search(sentence[: m.start()])]
    if not cuts:
        return [sentence]
    clauses, pos = [], 0
    for split in cuts:
        clauses.append(sentence[pos : split.start()])
        pos = split.end()
    clauses.append(sentence[pos:])
    return [re.sub(r"^(?:另外|同时|然后|并)(?=.{1,6}负责)", "", c) for c in clauses]


class Commitments:
    """A turn-ordered set of active suggestions. Never changes an approved task."""

    def __init__(self, doc):
        self.doc = doc
        self.active = {}
        self.previous = None
        self.unresolved = []

    @staticmethod
    def _key(action):
        return (action["text"], action["owner"], action["due_raw"], action["condition"])

    def _match(self, text, turn):
        # Bound work on long transcripts and avoid matching by an owner alone.
        from itertools import islice

        if _THIS_TASK.search(text):
            if (
                not self.previous
                or turn["speaker"] != self.previous["speaker"]
                or not turn["speaker"]
            ):
                return []
            return [a for a in self.active.values() if self.previous["id"] in a["refs"]]
        return [
            self.active[k]
            for k in islice(reversed(self.active), 256)
            if len(k[0]) >= 2 and k[0] in text
        ]

    def process(self, sentence, turn):
        if _HISTORY.search(sentence) or _TENTATIVE_COMMITMENT.search(sentence):
            return False
        if TENTATIVE.search(sentence) or sentence.endswith(("?", "？")):
            return False
        found = False
        for text in split_promises(sentence):
            new = action_for(text, turn, self.doc)
            retract = _RETRACT.search(text)
            if retract or CHANGE.search(text) or _THIS_TASK.search(text):
                matches = self._match(text, turn)
                if len(matches) > 1:
                    self.unresolved.append(
                        {
                            "text": "多项行动都可能受影响，请核对：" + excerpt(text),
                            "refs": [turn["id"]],
                        }
                    )
                    continue
                if matches:
                    old = matches[0]
                    if retract and not has_condition(text):
                        del self.active[self._key(old)]
                        continue
                    if not new and (_RESCHEDULE.search(text) or _THIS_TASK.search(text)):
                        dates = date_fields(text, self.doc)
                        if dates["due_raw"] or has_condition(text):
                            new = {**old}
                            if dates["due_raw"]:
                                new.update(dates)
                            if has_condition(text):
                                new["condition"] = text
                    if new:
                        if len(old["refs"]) >= 5 and turn["id"] not in old["refs"]:
                            self.unresolved.append(
                                {
                                    "text": "连续变更过多，请核对最新说法：" + excerpt(text),
                                    "refs": [turn["id"]],
                                }
                            )
                            del self.active[self._key(old)]
                            continue
                        new["refs"] = list(dict.fromkeys([*old["refs"], turn["id"]]))
                        if _SAME_DATE.search(text) and not new["due_raw"]:
                            new.update(due_raw=old["due_raw"], due_date=old["due_date"])
                        new["condition"] = new["condition"] or old["condition"]
                        del self.active[self._key(old)]
            if new:
                # A prerequisite in the shared prefix applies conservatively to
                # every action unless speakers explicitly resolve it later.
                if text != sentence and has_condition(sentence):
                    new["condition"] = sentence
                self.active.setdefault(self._key(new), new)
                found = True
        return found

    def finish_turn(self, turn):
        self.previous = turn


def local_minutes(doc):
    groups = {key: [] for key in KINDS}
    agenda_records = agenda(doc["turns"])
    topics = []
    promised = set()
    written = []
    marked_ids = set()
    commitments = Commitments(doc)
    records = filings(doc["turns"])
    roster = {name.casefold(): name for name in doc.get("speakers", {})}
    withdrawn = withdrawn_entries(doc["turns"])
    paired_questions = {
        ref for pair, _, _ in word_rows(doc) if pair["has_text"] for ref in pair["prompt_refs"]
    }
    for turn in doc["turns"]:
        if turn.get("decision_line"):
            # Honor the printed category without declaring a proposal or
            # conditional resolution an unconditional commitment.
            marked_ids.add(turn["id"])
            raw = turn["text"]
            pending = bool(
                TENTATIVE.search(raw)
                or has_condition(raw)
                or OPEN.search(raw)
                or re.search(
                    r"尚需|待核|俟|未定|再議|再议|暫緩|暂缓|建議|尚待|擬議|不予|延期|撤回", raw
                )
            )
            groups["questions" if pending else "decisions"].append(
                {
                    "text": excerpt(raw, 500),
                    "refs": [turn["id"]],
                    "decision_marker": True,
                }
            )
            commitments.finish_turn(turn)
            continue
        if turn["id"] in paired_questions:
            # A quoted question in an explicit Q&A record is not a pending request.
            marked_ids.add(turn["id"])
            commitments.finish_turn(turn)
            continue
        if turn["id"] in withdrawn:
            groups["changes"].append(
                {
                    "text": "会议记录已撤回这条标记，已确认任务需另行核对。",
                    "refs": withdrawn[turn["id"]],
                }
            )
            commitments.finish_turn(turn)
            continue
        if protocol_noise(turn) or records.get(turn["id"], {}).get("state") == "retried":
            commitments.finish_turn(turn)
            continue
        note = interpret(turn, doc)
        if note:
            marked_ids.add(turn["id"])
            if note[0] in {"written_check", "ignore"}:
                if note[0] == "written_check":
                    written.append(
                        {
                            "ref": turn["id"],
                            "kind": note[2],
                            "text": excerpt(review_title(note[1]), 200),
                        }
                    )
                commitments.finish_turn(turn)
                continue
        tag = note or annotated(turn, roster)
        if tag:
            kind, text, owner = tag
            if kind == "actions":
                promised.add(turn["id"])
                action = {
                    "text": text[:200],
                    "owner": owner,
                    "refs": [turn["id"]],
                    "condition": text if has_condition(text) else None,
                    **date_fields(text, doc),
                }
                if note:
                    action["from_marker"] = True
                key = commitments._key(action)
                existing = commitments.active.get(key)
                if existing and len(existing["refs"]) < 5:
                    existing["refs"].append(turn["id"])
                else:
                    commitments.active.setdefault(key, action)
            else:
                entry = {"text": excerpt(text, 500), "refs": [turn["id"]]}
                if note and kind == "questions":
                    entry["decision_marker"] = True
                groups[kind].append(entry)
            commitments.finish_turn(turn)
            continue
        for text in sentences(turn["text"]):
            entry = {"text": excerpt(text, 500), "refs": [turn["id"]]}
            suggestion = TENTATIVE.search(text)
            undecided = OPEN.search(text)
            negative = NEGATIVE.search(text)
            change = CHANGE.search(text)
            if (change or _RETRACT.search(text)) and not (suggestion or undecided):
                groups["changes"].append(entry)
            if RISK.search(text):
                groups["risks"].append(entry)
            if undecided:
                groups["questions"].append(entry)
            if suggestion:
                groups["proposals"].append(entry)
            if (
                DECISION.search(text)
                and not re.fullmatch(r"[\s_*#]*(?:会议)?(?:结论|决定)\s*[:：][\s_*#]*", text)
                and not (
                    suggestion or undecided or has_condition(text) or _HYPOTHETICAL.search(text)
                )
                and (not negative or change)
            ):
                groups["decisions"].append(entry)
            action = commitments.process(text, turn)
            if action:
                promised.add(turn["id"])
            if len(text) >= 8 and not (suggestion or undecided or action or negative):
                topics.append(entry)
        commitments.finish_turn(turn)
    raw_actions = list(commitments.active.values())
    groups["actions"], recording_checks = screen(doc, raw_actions)
    for action in groups["actions"]:
        if record := source_record(action["refs"], records):
            action["source_record"] = record
    groups["questions"].extend(commitments.unresolved)
    # Avoid presenting an explicitly cancelled commitment as still active.
    summary = highlights(agenda_records)
    if not summary and sum(len(t["text"]) for t in doc["turns"]) >= 680:
        # Earlier versions of promises are history. An overview must not
        # accidentally turn them into fresh instructions.
        historical = {ref for a in groups["actions"] for ref in a["refs"][:-1]}
        active = {a["refs"][-1] for a in groups["actions"]}
        summary = overview(doc["turns"], excluded=(promised - active) | historical)
    if not summary and doc["turns"] and groups["decisions"]:
        first = doc["turns"][0]
        if (
            10 <= len(first["text"]) < 180
            and first["id"] not in promised
            and re.search(r"讨论|议题|关注|重点|评审|同步|议程", first["text"])
            and not re.search(r"感谢|欢迎|大家好|请问", first["text"])
        ):
            summary = [{"text": first["text"], "refs": [first["id"]]}]
    if not summary:
        summary = groups["decisions"][:2] or topics[:2] or groups["questions"][:1]
    if not summary and doc["turns"]:
        first = next((t for t in doc["turns"] if t["id"] not in withdrawn), doc["turns"][0])
        summary = [{"text": excerpt(first["text"]), "refs": [first["id"]]}]
    review = [v for v in review_cues(doc["turns"], raw_actions) if v["ref"] not in marked_ids]
    requests = request_cues(
        doc["turns"], raw_actions, review, set(records) | set(withdrawn) | marked_ids
    )
    additional, extra = followup_cues(
        doc["turns"],
        set(records)
        | set(withdrawn)
        | marked_ids
        | promised
        | {v["ref"] for v in [*review, *requests, *recording_checks]},
    )
    return {
        "engine": "local",
        **({"followup_cues": additional} if additional else {}),
        **({"followup_extra": extra} if extra else {}),
        "summary": summary,
        **({"agenda": agenda_records} if agenda_records else {}),
        "review_cues": review,
        **({"written_checks": written} if written else {}),
        **({"recording_checks": recording_checks} if recording_checks else {}),
        **({"request_cues": requests} if requests else {}),
        **groups,
        "scanned_turns": len(doc["turns"]),
        "content_revision": doc["content_revision"],
    }


_INTENTS = (
    ("changes", re.compile(r"改动|调整|更正|变化|变更|取消|改了|changed|cancel", re.I)),
    ("risks", re.compile(r"风险|阻塞|隐患|卡住|卡点|问题点|risk|block", re.I)),
    (
        "questions",
        re.compile(
            r"待定|遗留|待确认|没定|未决|待解决|还没|开放问题|unresolved|open questions", re.I
        ),
    ),
    (
        "actions",
        re.compile(
            r"谁|负责|待办|任务|行动|跟进|截止|哪天|什么时候|分工|交付|下一步|需要做|要做|who|due|tasks?|actions?|deadline",
            re.I,
        ),
    ),
    ("decisions", re.compile(r"决定|决策|确定|结论|最终|定了|decision|decided", re.I)),
    ("proposals", re.compile(r"建议|提议|提案|suggest", re.I)),
    ("summary", re.compile(r"概括|总结|纪要|摘要|要点|讲了什么|重点|summary|summarize", re.I)),
)
_FILLER = re.compile(
    r"请问|能否|可以|帮我|帮忙|列一下|列出|关于|是什么|什么|哪些|有啥|这次|这场|本次|本场|这个|那个|会议|目前|还有|有哪些|有什么|相关|一下|总结一下|情况|是否|怎么|为什么|怎么样|的|了|吗|呢|是|有|在|做|要|由|让|来|和|跟|请|把|找|看|说|给|[?？。，！、；：:]"
)


def rank(question, turns, limit=6):
    """Rank a bounded set of evidence turns without assuming entailment."""
    return EvidenceIndex(turns).search(question, limit)


def with_corrections(doc, question, response):
    """Keep subsequent date revisions visible above the initial spoken answer."""
    if (
        response["intent"] != "dialogue"
        or not response["items"]
        or not re.search(r"几号|日期|哪天|什么时候|何时|截止|\bwhen\b|\bdate\b", question, re.I)
    ):
        return response
    topic = {
        t
        for t in terms(question)
        if t not in {"时间", "日期", "截止", "时候", "哪天", "几号", "何时", "date", "deadline"}
    }
    if not topic:
        return response
    indexes = {t["id"]: i for i, t in enumerate(doc["turns"])}
    first = response["items"][0]
    start = indexes[first["prompt_ref"]]
    for t in reversed(doc["turns"][start + 1 :]):
        body = t["text"]
        if t.get("part") != doc["turns"][start].get("part"):
            continue
        if (
            not (CHANGE.search(body) and DATE.search(body))
            or TENTATIVE.search(body)
            or OPEN.search(body)
        ):
            continue
        if len(set(terms(body)) & topic) < min(2, len(topic)):
            continue
        response["items"] = [item for item in response["items"] if t["id"] not in item["refs"]]
        response["items"].insert(
            0,
            {
                "text": excerpt_for_question(t, question),
                "refs": [t["id"]],
                "prompt_ref": first["prompt_ref"],
                **({"prompt_refs": first["prompt_refs"]} if first.get("prompt_refs") else {}),
                "later_change": True,
            },
        )
        response["items"] = response["items"][:8]
        response["total"] = len(response["items"])
        break
    return response


def answer(doc, question, minutes, *, reranker=None, strict=False):
    result = _answer(
        doc, question, minutes, reranker=reranker, allow_order=not strict and reranker is None
    )
    query = within_period(doc, question)
    result = with_parts(doc, query, result, strict=strict)
    if result.get("question_parts") or result.get("insufficient"):
        result.pop("other_times", None)
    return cautious(doc, query, result) if strict else check_excerpt_numbers(query, result)


def _answer(doc, question, minutes, *, reranker=None, allow_order=False):
    question = question.strip()
    if mismatch := scope_mismatch(doc, question):
        return {
            "engine": "local",
            "intent": "different_meeting",
            "period": mismatch,
            "items": [],
            "total": 0,
            "insufficient": True,
            "scanned_turns": 0,
        }
    question = within_period(doc, question)
    if response := word_lookup(doc, question):
        return response
    if response := lookup(question, minutes):
        return response
    if response := exchange(doc["turns"], question, allow_order=allow_order):
        return with_corrections(doc, question, response)
    # A deictic question with several possible targets must not return one
    # unqualified date. Offer the concrete subjects as follow-up choices.
    if re.search(
        r"(?:那|这|哪)(?:一)?(?:份|个|项|件)(?:材料|文件|东西|任务|工作|报告|文档|事项)", question
    ):
        candidates = minutes["actions"]
        if len(candidates) > 1 and not any(a["text"] in question for a in candidates):
            return {
                "engine": "local",
                "intent": "clarify",
                "items": [{"text": a["text"], "refs": a["refs"]} for a in candidates[:6]],
                "total": len(candidates),
                "insufficient": False,
                "scanned_turns": len(doc["turns"]),
            }
    intent = next((kind for kind, regex in _INTENTS if regex.search(question)), None)
    residual = question
    for _, regex in _INTENTS:
        residual = regex.sub(" ", residual)
    residual = _FILLER.sub(" ", residual)
    residual = " ".join(
        t
        for t in residual.split()
        if len(t) > 1
        and t.lower()
        not in {
            "what",
            "does",
            "are",
            "the",
            "when",
            "for",
            "is",
            "was",
            "and",
            "any",
            "will",
            "items",
            "to",
            "do",
        }
    )
    # Strip function words only for compact Chinese intent queries. Chinese
    # bigrams across "最终哪天" otherwise outnumber the actual subject.
    targeted = bool(intent and residual and len(question) <= 24 and re.search(r"[一-鿿]", question))
    query = residual if targeted else question
    relevant, related = [], []
    focused_lead = False
    timed = []
    if residual or not intent:
        index = EvidenceIndex(doc["turns"])
        candidates, enough, focused_lead = index.lookup(
            query, 16, reranker, allow_lead=not intent or len(question) > 26, use_clock=allow_order
        )
        timed = index.other_times
        if enough:
            relevant = candidates
        else:
            related = [
                {"text": excerpt_for_question(t, question, 120), "refs": [t["id"]]}
                for t in candidates[:2]
            ]
    # Topic questions containing a generic "summarize" must search the full
    # meeting. A short list of preselected summary lines is not an index.
    if (
        residual
        and intent
        and (
            len(question) > 26
            or (intent == "summary" and list(terms(residual)))
            or (re.search(r"[a-zA-Z]{3}", question) and len(list(terms(residual))) >= 2)
        )
    ):
        intent = None
    # A drafting deadline and a release date can share the same noun. Require
    # the event words too, and surface later explicit corrections first.
    if relevant and re.search(r"哪天|什么时候|日期|几号|何时|截止|\bwhen\b", question, re.I):
        topics = [word for word in residual.split() if len(word) > 1]
        dated = [
            t
            for t in relevant
            if DATE.search(t["text"])
            and all(
                word.casefold() in (str(t["speaker"] or "") + t["text"]).casefold()
                for word in topics
            )
        ]
        if dated:
            changes = [t for t in dated if CHANGE.search(t["text"])]
            timed = []
            relevant = changes[::-1] or dated
            intent = "changes" if changes else intent
    ids = {item["id"] for item in relevant}
    items = []
    explicit_tasks = [a for a in minutes["actions"] if a["text"] in question]
    if intent == "actions" and explicit_tasks:
        ids = {ref for a in explicit_tasks for ref in a["refs"]}
    if intent:
        choices = explicit_tasks if intent == "actions" and explicit_tasks else minutes[intent]
        for item in choices:
            if residual and not ids.intersection(item["refs"]):
                continue
            if intent == "actions":
                date = item["due_date"] or item["due_raw"] or "日期未定"
                title = f"{item['owner'] or '负责人待定'} · {item['text']} · {date}"
                if item.get("condition"):
                    title += "（有前置条件）"
                items.append({"text": title, "refs": item["refs"]})
            else:
                items.append(item)

    def excerpts(matches):
        return [{"text": excerpt_for_question(t, question), "refs": [t["id"]]} for t in matches[:8]]

    if not items and (residual or not intent):
        items = excerpts(relevant)
        intent = "excerpts"
    return {
        "engine": "local",
        "intent": intent,
        "retrieval": getattr(reranker, "engine", "local_e5") if reranker is not None else "lexical",
        "related": related if not items else [],
        **({"other_times": excerpts(timed)} if timed and intent == "excerpts" else {}),
        **({"focused_lead": True} if focused_lead and intent == "excerpts" else {}),
        "items": items[:8],
        "total": len(items),
        "insufficient": not items,
        "scanned_turns": len(doc["turns"]),
    }
