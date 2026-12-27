"""Goal-driven, bounded investigation of a project. No write or network tools."""

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, field_validator

from meeting_agent.schemas import StrictModel
from meeting_agent.storage import NotFound
from meeting_agent.studio.continuity import _meetings
from meeting_agent.studio.inquiry_sources import ReadingRoom, links
from meeting_agent.studio.inquiry_tasks import (
    check_replies,
    open_tasks,
    read_origins,
    registration_tasks,
    search_records,
    search_titles,
)
from meeting_agent.studio.issues import issue_key
from meeting_agent.studio.minutes import local_minutes

DEFAULT_GOAL = "核对未完成的承诺，整理下次例会要追问的问题"
RECENT = re.compile(r"(?:最近|近|上|过去)\s*([一二两三四五六七八九十\d]{0,3})\s*(?:次|场|期)")
SUBJECT = re.compile(r'[「“《"]([^」”》"\n]{1,160})[」”》"]')
ACTION = re.compile(r"(?<![A-Z0-9_])ACTION-\d{1,12}(?![A-Z0-9_])", re.I)
TOKENS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
NAMES = {
    "timeline": "按日期从两端查找原话",
    "locate_first": "找最早一场的原话",
    "locate_last": "找最近一场的原话",
    "find_registration": "按登记号找原始审批",
    "open_tasks": "查本地未完成任务",
    "read_origins": "回看任务原始分工",
    "search_records": "按登记编号找状态消息",
    "search_titles": "按任务名称查后续会议",
    "check_replies": "核对同段进展与相邻回答",
    "project_issue": "在选定范围查完整工单号",
    "recent_topic": "在近期会议找直接提及",
    "history": "补查较早的会议",
    "follow_link": "追查同段的关联工单",
    "scan_commitments": "从近期发言找承诺线索",
}
MISSING = {
    "documents": "达到原文读取上限，部分候选未核对。",
    "scope": "本次仅检索最近 256 场，请缩小会议范围后重查。",
    "index": "达到文本检索上限，部分记录未查。",
    "steps": "本轮步骤已用完，仍有可查线索。",
}


class Inquiry(StrictModel):
    project_id: str = Field(min_length=1, max_length=128)
    goal: str = Field(default=DEFAULT_GOAL, min_length=1, max_length=360)
    subject: str = Field(default="", max_length=160)
    task_id: str | None = Field(default=None, min_length=1, max_length=128)
    meeting_ids: list[str] = Field(default_factory=list, max_length=24)
    max_steps: int = Field(default=10, ge=1, le=14, strict=True)
    planner: Literal["auto", "local", "model"] = "auto"
    focus: Literal["investigate", "locate", "timeline"] = "investigate"

    @field_validator("goal")
    @classmethod
    def meaningful(cls, v):
        if not v.strip():
            raise ValueError("missing investigation goal")
        return v.strip()

    @field_validator("meeting_ids")
    @classmethod
    def valid_ids(cls, values):
        if any(not 1 <= len(v) <= 128 for v in values) or len(values) != len(set(values)):
            raise ValueError("invalid meeting selection")
        return values


@dataclass(frozen=True)
class Option:
    tool: str
    why: str
    value: int

    def visible(self):
        return {"tool": self.tool, "label": NAMES[self.tool], "reason": self.why}


def interpret(request):
    goal = request.goal
    subject = request.subject.strip()
    issue = list(dict.fromkeys(links(goal)))
    topics = SUBJECT.findall(goal)
    action = ACTION.findall(goal)
    if request.focus in {"locate", "timeline"} and request.task_id:
        return subject, "定位原话时请只选主题，不要同时指定任务。"
    if not subject:
        targets = list(dict.fromkeys(issue or topics or action))
        if len(targets) > 1:
            return "", "请一次核对一个议题或工单，或明确填写要查的主题。"
        if targets:
            subject = targets[0]
        elif re.search(r"(?<!\w)#\d+\b", goal):
            return "", "编号可能属于多个仓库，请写成 组织/仓库#编号。"
        elif not request.task_id and not re.search(
            r"任务|待办|承诺|工作|进度|进展|行动|跟进|分工|未完成|阻塞|负责人|追问|例会|会前|todo|action|follow.?up|task",
            goal,
            re.I,
        ):
            return "", "请在主题框填入会议里的原词，或用引号标出要核对的议题。"
    if request.task_id and subject:
        return subject, "请选择一项任务或填写一个主题，避免查错对象。"
    if request.focus in {"locate", "timeline"} and not subject:
        return subject, "请填写要定位的主题或完整工单号。"
    if re.fullmatch(r"#\d+", subject):
        return subject, "请补全工单所属的组织和仓库。"
    if len(subject) > 160 or (subject and len(subject) < 2):
        return subject, "请用 2 至 160 个字指定要追查的主题。"
    return subject, ""


def direction(goal):
    """Return an explicit direction only. Ignore an endpoint the user ruled out."""
    terms = re.sub(
        r"(?:不要|别看|不用|忽略|不查|跳过|不必|不是)(?:查看|查找|看|查)?(?:最早|最新|开始|初始|开头|后来|近期|最近|最初)",
        "",
        goal,
    )
    first = bool(
        re.search(
            r"最早|首次|第一次|起点|开端|最初|最先|立项|当初|最开始|刚开始|起源|源头|首提|一开始|最老|头一次|启动时|缘起|初次|提出来|最前|original|first|earliest",
            terms,
            re.I,
        )
    )
    last = bool(
        re.search(
            r"最后|最晚|最新|最近|当前|后来|近期|目前|上回|上一次|从新到旧|倒序|上次|最新|last|latest|most recent",
            terms,
            re.I,
        )
    )
    if first and last:
        return "both"
    return "first" if first else "last" if last else ""


def recent_count(goal):
    match = RECENT.search(goal)
    if not match:
        return None
    # "最近两次出现" counts occurrences, not the last two meetings.
    if re.match(r"\s*(?:提到|提及|出现|聊到|被提起|谈及|讨论到)", goal[match.end() :]):
        return None
    v = match[1] or ("一" if match[0].startswith("上") else "")
    if v.isdecimal():
        return int(v)
    if not v:
        return None
    if v in TOKENS:
        return TOKENS[v]
    if v.count("十") == 1:
        a, b = v.split("十")
        return TOKENS.get(a, 1) * 10 + TOKENS.get(b, 0)
    return 0


class Investigation:
    def __init__(self, room, request, subject, planner):
        self.room = room
        self.request = request
        self.subject = subject
        self.direction = direction(request.goal)
        use_auto = request.planner == "auto" and request.focus == "locate" and not self.direction
        self.planner = planner if request.planner == "model" or use_auto else None
        self.only_blocked = bool(
            re.search(
                "只(?:查|看|列出)?(?:被)?阻塞|仅(?:查|看)?阻塞|only blocked", request.goal, re.I
            )
        )
        self.tasks = []
        self.total = 0
        self.mentions = []
        self.references = {}
        self.reference_counts = {}
        self.related = []
        self.clues = []
        self.done = set()
        self.visited = set()
        self.trace = []
        self.model_calls = 0
        self.fallback = False
        self.primary_topic = bool(subject and not request.task_id)
        self.registration = subject.upper() if ACTION.fullmatch(subject) else ""
        self.ambiguous_code = False
        self.explore_links = bool(
            re.search(
                r"关联|相关工单|线索|依赖|上下游|linked|related|追查|排查", request.goal, re.I
            )
        )

    def candidates(self):
        options = []

        def offer(tool, why, value):
            if tool not in self.done:
                options.append(Option(tool, why, value))

        if self.request.focus == "timeline":
            return (
                []
                if self.done
                else [Option("timeline", "只定位首尾两场，不读取任务或跟进其他工单。", 100)]
            )
        if self.request.focus == "locate":
            if self.done:
                return []
            early = self.direction == "first"
            return sorted(
                [
                    Option("locate_first", "按日期正序找首次记录。", 100 if early else 80),
                    Option("locate_last", "按日期倒序找近期进展。", 90),
                ],
                key=lambda x: -x.value,
            )
        if self.registration and "find_registration" not in self.done:
            return [Option("find_registration", "先核对项目内有没有与编号对应的已审批任务。", 100)]
        if self.primary_topic:
            # A canonical ticket has an exact namespace. One batched read
            # avoids spending separate tool slots on recent and older rows.
            if issue_key(self.subject):
                offer("project_issue", "先找最早和最近的直接提及，保留同段的其他工单号。", 100)
            else:
                offer("recent_topic", "先找含完整主题的原话。", 100)
            if not issue_key(self.subject) and not ACTION.fullmatch(self.subject):
                offer("open_tasks", "核对是否已有对应任务。", 75)
            if "recent_topic" in self.done and len(self.room.rows) > 12:
                offer(
                    "history",
                    "近期材料不足，回查更早来源。"
                    if not self.mentions
                    else "查找更早的依据和前后变化。",
                    94,
                )
            if self.explore_links and self.next_link():
                # The frontier is populated only by an observation, never by a model argument.
                options.append(
                    Option("follow_link", "同段出现其他完整工单号，可查其在别场的记录。", 85)
                )
        elif not self.registration:
            offer("open_tasks", "先确认本项目有哪些未完成的本地任务。", 100)
        if self.tasks:
            offer("read_origins", "核对原始任务、改动和登记编号。", 96)
            if "read_origins" in self.done:
                registered = any(w.identity for w in self.tasks)
                if registered:
                    offer("search_records", "登记号可跨会议定位关闭或重开记录。", 99)
                if not registered or (
                    "search_records" in self.done and any(not w.later for w in self.tasks)
                ):
                    offer("search_titles", "缺少可用状态记录，改查任务原名。", 91)
            if any(t["kind"] == "mention" for w in self.tasks for t in w.later):
                offer("check_replies", "出现同名发言，还需要区分提问和回答。", 98)
        elif "open_tasks" in self.done and not self.primary_topic and not self.only_blocked:
            offer("scan_commitments", "没有已确认的任务，回到最近三场找待确认承诺。", 80)
        return sorted(options, key=lambda x: -x.value)

    def other_meetings(self):
        cited = {h["meeting_id"] for h in self.mentions}
        return [m for m in self.room.rows if m["meeting_id"] not in cited]

    def next_link(self):
        if len(self.visited) >= 3:
            return None
        # Search the already scoped text prefilter. This estimate is a routing
        # signal only: a stale match or a substring cannot support an answer.
        if not self.reference_counts and self.references:
            other = self.other_meetings()
            for target in self.references:
                self.reference_counts[target] = self.room.estimate(issue_key(target), other)
        return next(
            (
                k
                for k in sorted(
                    self.references,
                    key=lambda k: (-self.reference_counts[k], -len(self.references[k]), k),
                )
                if k not in self.visited and self.reference_counts[k]
            ),
            None,
        )

    def choose(self, options):
        if self.planner and not self.fallback and len(options) > 1 and self.model_calls < 4:
            self.model_calls += 1
            signals = {
                "任务数": len(self.tasks),
                "登记号数": sum(bool(w.identity) for w in self.tasks),
                "原话数": len(self.mentions),
                "可追查编号数": len(self.references) - len(self.visited),
                "已查工具": [row["tool"] for row in self.trace],
                "剩余步数": self.request.max_steps - len(self.trace),
            }
            try:
                tool = self.planner.choose(
                    self.request.goal,
                    signals,
                    [x.visible() for x in sorted(options, key=lambda item: item.tool)],
                )
                chosen = next(x for x in options if x.tool == tool)
                return chosen, "model"
            except Exception:
                # Fail over to the local bounded policy on model failure or invalid choices.
                self.fallback = True
        return options[0], "local"

    def run(self):
        while options := self.candidates():
            if len(self.trace) >= self.request.max_steps:
                self.room.limits.add("steps")
                break
            selected, by = self.choose(options)
            before = len(self.room.books)
            count = self.execute(selected.tool)
            self.done.add(selected.tool)
            self.trace.append(
                {
                    **selected.visible(),
                    "selected_by": by,
                    "alternatives": [x.tool for x in options if x != selected],
                    "hits": count,
                    "documents": len(self.room.books) - before,
                }
            )
            if "documents" in self.room.limits:
                break

    def execute(self, tool):
        room = self.room
        q = self.request
        if tool == "timeline":
            self.mentions = room.boundaries(self.subject)
            return len(self.mentions)
        if tool in {"locate_first", "locate_last"}:
            earliest = tool == "locate_first"
            subset = [m for m in room.rows if m["meeting_date"]]
            if earliest:
                subset.reverse()
            self.mentions, _ = room.topic(self.subject, subset, discover=False, cap=1)
            if self.mentions and not room.limits:
                self.mentions[0]["edge"] = "earliest" if earliest else "latest"
            return len(self.mentions)
        if tool == "find_registration":
            self.tasks, self.total = registration_tasks(room, q.project_id, self.registration)
            self.ambiguous_code = self.total > 1
            if self.ambiguous_code:
                self.total = 0
            self.primary_topic = not self.tasks
            return len(self.tasks)
        if tool == "open_tasks":
            self.tasks, self.total = open_tasks(
                room, q.project_id, q.task_id, self.subject, self.only_blocked
            )
            return len(self.tasks)
        if tool == "read_origins":
            return read_origins(room, q.project_id, self.tasks)
        if tool == "search_records":
            return search_records(room, self.tasks)
        if tool == "search_titles":
            return search_titles(room, self.tasks)
        if tool == "check_replies":
            return check_replies(room, self.tasks)
        if tool in {"recent_topic", "history", "project_issue"}:
            subset = room.rows
            if tool != "project_issue":
                subset = room.rows[:12] if tool == "recent_topic" else room.rows[12:]
            rows, edges = room.topic(self.subject, subset, discover=self.explore_links)
            self.mentions += rows
            self.reference_counts.clear()
            for target, where in edges.items():
                self.references.setdefault(target, []).extend(where)
            return len(rows)
        if tool == "follow_link":
            target = self.next_link()
            self.visited.add(target)
            via = self.references[target]
            found, _ = room.topic(
                target, self.other_meetings(), discover=False, cap=2, exclude=self.subject
            )
            if found:
                self.related.append({"subject": target, "via": via[0], "evidence": found})
            return len(found)
        if tool == "scan_commitments":
            for m in room.rows[:3]:
                if doc := room.read(m["meeting_id"]):
                    indexed = {t["id"]: t for t in doc["turns"]}
                    for line in local_minutes(doc)["actions"][:3]:
                        self.clues.append(
                            room.quote(m["meeting_id"], indexed[line["refs"][0]], "candidate")
                        )
                        if len(self.clues) == 5:
                            return len(self.clues)
            return len(self.clues)
        raise ValueError("unavailable read tool")

    def result(self):
        tasks = [w.finding(incomplete=bool(self.room.limits)) for w in self.tasks]
        # Preserve first and last dated matches even when response size is bounded.
        ordered = sorted(self.mentions, key=lambda v: v["meeting_date"] or "", reverse=True)
        dated = [v for v in ordered if v["meeting_date"]]
        if len(dated) >= 2:
            if not self.room.limits and dated[0]["meeting_date"] != dated[-1]["meeting_date"]:
                dated[0]["edge"] = "latest"
                dated[-1]["edge"] = "earliest"
            ordered.remove(dated[-1])
            ordered.insert(1, dated[-1])
        questions = [f"{t['owner'] or '负责人待定'} · {t['title']}　{t['question']}" for t in tasks]
        if self.subject and not tasks and self.request.focus == "investigate":
            if not self.mentions:
                questions.append("当前范围没有找到直接提及。是否有其他名称，或需要补充会议？")
            elif issue_key(self.subject):
                questions.append(f"「{self.subject}」有提及记录，实际进展和处理结论是什么？")
            else:
                questions.append(f"「{self.subject}」最近的说法是否改变了原来的决定？")
        if self.clues:
            questions.append("这些发言中的承诺是否仍然有效？请确认负责人和交付时间。")
        for link in self.related:
            questions.append(f"「{link['subject']}」与原工单只是共同提及，还是存在需要跟进的依赖？")
        useful = bool(self.mentions or tasks or self.clues)
        missing = [MISSING[v] for v in sorted(self.room.limits)]
        if self.total > len(tasks):
            missing.append(
                f"本轮先看 {len(tasks)} 项。还有 {self.total - len(tasks)} 项未查，可指定单项继续。"
            )
        rest = sum(
            1
            for key in self.references
            if key not in self.visited and self.reference_counts.get(key, 1) > 0
        )
        if rest:
            missing.append(f"另有 {rest} 个同段工单号未继续追查。")
        if self.ambiguous_code:
            missing.append("存在同号审批，未关联到任务。请在范围设置中选择具体任务。")
        elif (
            self.registration
            and self.primary_topic
            and self.mentions
            and self.request.focus == "investigate"
        ):
            missing.append("没有唯一的未结束审批，仅列出提及此编号的原话。")
        state = "partial" if missing else "ready" if useful else "clarify"
        return {
            "subject": self.subject,
            "focus": self.request.focus,
            "state": state,
            "message": " ".join(missing)
            or (
                "已完成本轮查证，请核对原话。"
                if useful
                else "缺少可核对的记录，请调整范围或提供具体任务。"
            ),
            "trace": self.trace,
            "findings": tasks,
            "evidence": ordered[:8],
            "clues": self.clues,
            "related": self.related,
            "questions": questions,
            "planner": {
                "calls": self.model_calls,
                "fallback": self.fallback,
                "available": self.planner is not None,
            },
            "coverage": {
                "meetings": len(self.room.rows),
                "documents_read": len(self.room.books),
                "text_prefilter": len(self.room.index or {}),
                "prefilter_characters": self.room.probe_chars,
                "speaker_metadata": len(self.room.labels or {}),
                "tasks": self.total,
                "links_tried": len(self.visited),
                "links_left": rest,
                "co_mentions": len(self.references),
                "steps": len(self.trace),
                "filter_passes": self.room.passes,
                "timeline_complete": self.request.focus == "timeline"
                and "timeline" in self.done
                and not self.room.limits,
                "undated": sum(not m["meeting_date"] for m in self.room.rows),
                "max_steps": self.request.max_steps,
                "limits": sorted(self.room.limits),
            },
        }


def investigate(store, workspace, request, planner=None, *, strategy=Investigation):
    """Use one read transaction. Restrict by user scope *before* generating the menu."""
    with store._connection() as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        project = store._product_project(db, workspace, request.project_id)
        meetings = _meetings(db, workspace, request.project_id)
        requested = set(request.meeting_ids)
        if requested:
            if requested - {v["meeting_id"] for v in meetings}:
                raise NotFound()
            meetings = [v for v in meetings if v["meeting_id"] in requested]
        subject, note = interpret(request)
        recent = recent_count(request.goal)
        if (
            recent == 1
            and (request.focus == "locate" or subject)
            and re.search(
                r"(?:最近(?:一|1)|上(?:一|1)?)次(?!的?(?:会议|周会|例会|评审会|讨论会|项目会))",
                request.goal,
            )
            and not re.search(
                r"(?:只查|仅查|范围.{0,3})(?:最近|上)(?:一|1)?次(?:的)?[^，。？、]{0,8}会",
                request.goal,
            )
        ):
            recent = None
        if recent is not None:
            if recent < 1 or recent > 24:
                note = "请明确最近 1 至 24 场，或直接勾选会议。"
            else:
                meetings = meetings[:recent]
        if not meetings:
            note = "没有可查阅的会议，请先导入或选择其他会议。"
        if request.focus == "locate" and not note:
            if direction(request.goal) == "both":
                note = "目标同时涉及首尾两次记录。请改为跨会查证，或只选择一个时间方向。"
            elif request.goal == DEFAULT_GOAL or (
                not direction(request.goal)
                and (not planner or request.planner == "local")
                and not re.search(
                    "时间|进展|现状|当前|结果|尾部|末尾|倒着|更新|后续|现在", request.goal
                )
            ):
                note = "请在调查目标中写明要找最早依据还是最近进展。"
        if request.focus in {"locate", "timeline"} and not any(m["meeting_date"] for m in meetings):
            note = "此范围还没有注明日期的会议，无法确定先后。"
        if request.planner == "model" and not planner:
            note = "本机未启用模型规划。可选择本地策略。"
        room = ReadingRoom(store, db, workspace, meetings)
        agent = strategy(room, request, subject, planner)
        if not note:
            agent.run()
        result = agent.result()
        if note:
            result.update(state="clarify", message=note, questions=[])
        return {
            **result,
            "project": project["name"],
            "project_id": request.project_id,
            "goal": request.goal,
            "read_only": True,
            "scope": "selected" if requested else "recent" if recent else "project",
        }
