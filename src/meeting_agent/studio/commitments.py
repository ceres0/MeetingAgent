"""Evidence constraints shared by informal transcripts and explicit log formats.

An IRC handle is a possible assignee only when the meeting identifies it as such.
An explicit tag is a useful human annotation, not execution authority.
"""

import re

from meeting_agent.studio.records import without_locator

_TAG = re.compile(
    r"^(?:#(?P<command>action|agreed)\b[\s:：]*|"
    r"(?P<label>proposed\s+resolution|action(?:\s+item)?|resolution|resolved|decision)\s*[:：]\s*)"
    r"(?P<body>.+)$",
    re.I,
)
_NICK = re.compile(r"^@?([a-z0-9][a-z0-9_.\-\[\]]{0,64})\s*[:,]?\s+(.+)$", re.I)
_PROTOCOL_NOISE = re.compile(
    r"^(?:#(?:topic|link|startmeeting|endmeeting|help|chair|info|undo|vote)\b|"
    r"(?:meeting started|useful commands:)|<[^>]*-bot>\s*(?:ok|ack)\b)",
    re.I,
)
_RESERVED = frozenset(
    """
i we you he she it they me them us her him that this there these those one then now some maybe
when where who what why how someone somebody anyone everybody something everything
people everyone somebody nobody others okay yes also someone probably which
tbd unassigned unknown unspecified pending 待分派 我 你 他 她 你们 他们 她们 本人 对方
first next chairman chair committee staff meetings meeting system government scribe trackbot meetbot rrsagent
提问 答复 回答 主持人 记者 發言人 提問 答覆 記者 未标注 未知
""".split()
)
_EN_PRONOUN = re.compile(r"^(?:i|we|he|she|they|that|it|you)\b", re.I)
_EN_PREFIX = re.compile(r"^(?:(?:uh|um|just|also|then|now|go ahead and|have to)\s+){1,4}", re.I)
_EN_TASK = re.compile(
    r"^(?:be (?:sitting down|meeting) with|go ahead with|add|address|ask|audit|book|bring|build|call|change|check|circulate|clarify|clean|"
    r"collect|compile|complete|confirm|contact|coordinate|create|design|discuss|distribute|do|"
    r"draft|draw|email|file|find|finish|fix|follow[\s-]+up(?: on| with)?|forward|gather|"
    r"get back(?: to)?|give|handle|implement|include|investigate|invite|let|look (?:at|into)|"
    r"make|merge|open|organize|patch|pick up|ping|plan|post|prepare|present|provide|publish|"
    r"push|put|reach out|read|re\s*-?\s*generate|release|report|request|research|review|"
    r"revise|run|schedule|send|set up|share|sign|sit(?:ting)? down with|start|submit|summarize|"
    r"sync|take|talk (?:to|with)|team up|test|track|try|update|upload|verify|work on|write)\s+(.+)",
    re.I,
)
_CHAIRING = re.compile(
    r"^(?:address (?:a|my|the) question|ask (?:a|one|another|my) question|try and be brief|take this opportunity|do everything|make sure I point|call .{0,35}(?:break|to speak)|give (?:you|him|her|the floor|a little)|take (?:a |the )?(?:break|recess|vote|question|roll)|"
    r"start (?:with|by)|let (?:you|us|me)|ask (?:you|the next)|go (?:back|on)|turn to|"
    r"move (?:on|to)|make (?:it|this) (?:brief|short|quick)|call (?:on|the meeting))\b",
    re.I,
)
_IN_MEETING = re.compile(
    r"^(?:change (?:the |this )?(?:topic|subject)|move (?:to|on to) (?:the )?next|"
    r"(?:give|hand|pass|turn) (?:over |it )?(?:the )?(?:mic(?:rophone)?|floor|word)|"
    r"(?:share|stop sharing) (?:my|the) screen|start (?:the )?(?:meeting|recording)|"
    r"(?:take|give) (?:the )?(?:next |last )?(?:speaker|question)|post (?:it|this|that) (?:here|in chat))\b",
    re.I,
)
_UNCERTAIN = re.compile(
    r"^(?:try (?:to|and|my best|that|this)|see (?:if|whether)|do (?:my best|what I can|a better job)|"
    r"check (?:if|whether) I (?:can|have time)|find (?:some )?time|give it a try)\b|"
    r"\b(?:if I (?:can|have time)|time permitting|where I can|if possible|hopefully|if time allows)\b",
    re.I,
)
_UNCLEAR = re.compile(
    r"^(?:the same|the rest|the others|them|those|that|it|this|things|a look|another look|a closer look|"
    r"(?:a |another |a closer )?look (?:at|into|to) (?:it|that|this|those|them)|"
    r"(?:this|that|those|it|them) (?:as well|later|out|again|today|tomorrow|next week|to (?:my|the) list))\s*[. !,]*$",
    re.I,
)
_VOLUNTEER = re.compile(r"\b(?:i|we)\s*(?:will|'ll|’ll)\s+(.+)", re.I)
_REMOVED = re.compile(r"^Removing item from minutes:\s*#(action|agreed)\b[\s:：]*(\S.+)$", re.I)


def speech_status(text):
    """Apply the same qualifier before the grammar or the softer cue scorer."""
    task = _EN_PREFIX.sub("", text.strip())
    if _IN_MEETING.match(task):
        return "floor"
    if _UNCERTAIN.search(text) or _UNCERTAIN.search(task):
        return "review"
    m = _EN_TASK.match(task)
    return "review" if m and _UNCLEAR.fullmatch(m[1].strip()) else "ordinary"


def volunteer_status(text):
    m = _VOLUNTEER.search(text)
    return speech_status(m[1]) if m else "ordinary"


def is_floor_announcement(text):
    return volunteer_status(text) == "floor"


def withdrawn_entries(turns):
    """Match explicit bot acknowledgments, never a bare command, to earlier tags.

    Treat them as transcript evidence only. User-approved tasks are immutable.
    """
    active = {}
    removed = {}
    for i, t in enumerate(turns):
        line = t["text"].strip()
        tag = _TAG.match(line)
        if tag and tag["command"] and not protocol_noise(t):
            key = (t.get("part"), tag["command"].lower(), " ".join(tag["body"].split()))
            active.setdefault(key, []).append(t["id"])
            continue
        if (
            i < 1
            or (t.get("speaker") or "").casefold() not in {"opendevmeet", "meetbot"}
            or turns[i - 1]["text"].strip().casefold() != "#undo"
            or turns[i - 1].get("part") != t.get("part")
        ):
            continue
        m = _REMOVED.fullmatch(line)
        if not m:
            continue
        key = (t.get("part"), m[1].lower(), " ".join(m[2].split()))
        if active.get(key):
            ref = active[key].pop()
            removed[ref] = [ref, turns[i - 1]["id"], t["id"]]
    return removed


_CN_WEAK_PREFIX = re.compile(
    r"^(?:现在|帮你介绍|担任本次|主持|问这个|回应一下|补充一(?:点|下)|总结的话|给大家|介绍|说明一下|说|回答|讲|聊|汇报一下|谈一谈|解释一下|分享|欢迎|看看|问一下|举个|请|看一下|看一看|回顾一下|讨论一下)"
)
_CN_GROUP = re.compile(
    r"^(?:我|比如|其实|当然|如果|为|往往|是在|而|一起|这么|那么|么|是|以|及|对于|我们|各位|大家|他们|她们|你们|自己|他|她|您|你|本来|原来|首先|这里|他人|有人|所谓|有些|怎么|什么|哪里|后来|已经)"
)
_CN_BAD_END = re.compile(
    r"(?:接下|以来|几年|来讲|近年|起来|本|系统|角度|其实|然后|关于|我们|大家|可以|主要|就是|好像|包括|这是|是否|所谓|因为|过去)$"
)
_CN_TASK = re.compile(
    r"^(?:把|跟|做|发|写|汇总|整理|准备|制作|设计|更新|核实|联系|反馈|推进|处理|协调|解决|安排|修复|修订|"
    r"验收|测试|检查|核对|收集|提交|发送|负责|同步|跟进|验证|确认|完成|补|排查|复测|落实|交付|改|评估|邀请|"
    r"对接|查|打印|发布|搭建|统计|起草|撰写|审核|预约|采购|复核|导出|编写|沟通|记录|通知|复盘|申报|开发|演示|维护|标注|清理|对齐|回访|完善|申请|优化|开通|试用|转发|上传)"
)
PLACEHOLDER = re.compile(
    r"^(?:(?:发言人|说话人|参会者|speaker|user)[ _-]*\d+|〔成员[A-Z]+〕)$", re.I
)


def is_placeholder(name):
    return bool(name and (name.casefold() in _RESERVED or PLACEHOLDER.fullmatch(name)))


def protocol_noise(turn):
    return (
        (turn.get("speaker") or "").casefold()
        in {
            "opendevmeet",
            "meetbot",
            "github-bot",
            "rrsagent",
            "trackbot",
        }
        or _PROTOCOL_NOISE.match(turn["text"])
        or (not turn.get("speaker") and turn["text"].lstrip().lower().startswith("<trackbot> "))
    )


def _explicit_actor(raw, body, match, explicit_to):
    if not match or not raw[0].isalpha() or is_placeholder(raw):
        return False
    if raw.lower() in {
        "todo",
        "note",
        "draft",
        "status",
        "team",
        "task",
        "action",
        "due",
        "review",
        "item",
        "owner",
        "need",
        "needs",
        "please",
        "next",
        "go",
        "date",
        "follow",
        "before",
        "all",
        "everyone",
    }:
        return False
    if _EN_TASK.match(raw + " this"):
        return False
    # A clear assignment can be made to somebody who never spoke. A bare
    # first word still needs a matching participant or an explicit @handle.
    return bool(
        re.match(re.escape(raw) + r"\s*[:：]", body, re.I)
        or explicit_to
        and (
            _EN_TASK.match(explicit_to[1])
            or re.match(
                r"^(?:ensure|go through|respond to|organise|prioriti[sz]e|look over|draw up|keep track of|reopen)\s+\S",
                explicit_to[1],
                re.I,
            )
        )
    )


def annotated(turn, roster):
    """Return an explicit event, or None for unmarked speech. Keep exact source references."""
    text = turn["text"].strip()
    match = _TAG.match(text)
    if match:
        label = (match["label"] or match["command"]).lower()
        if label.startswith("proposed"):
            return "proposals", text, None
        if not label.startswith("action"):
            if label == "decision" and re.search(
                r"[?？]$|\b(?:undecided|pending|tentative|not decided)\b", text, re.I
            ):
                return "questions", text, None
            return "decisions", text, None
        body = without_locator(match["body"].strip())
        if re.search(r"[,;；，]\s*(?:owner|assignee|负责人)\s*[：:]", body, re.I):
            return None  # Existing explicit field parser handles this format.
    else:
        body = text
    candidate = _NICK.match(body)
    owner = None
    if candidate:
        raw, tail = candidate.groups()
        name = roster.get(raw.casefold())
        explicit_to = re.match(r"^(?:to|will|shall)\s+(.+)$", tail, re.I)
        if name or body.startswith("@") or _explicit_actor(raw, body, match, explicit_to):
            if not match and not (
                explicit_to
                and _EN_TASK.match(explicit_to[1])
                and speech_status(explicit_to[1]) == "ordinary"
            ):
                return None
            if not match and (
                body.endswith(("?", "？"))
                or re.search(r"\b(?:maybe|might|not|won't|if)\b", tail, re.I)
            ):
                return None
            if re.match(r"^(?:and |& |[+]|/)", tail, re.I):
                return ("actions", body, None) if match else None
            if not is_placeholder(raw):
                owner = name or raw
                body = explicit_to[1] if explicit_to else tail
    if not match and not owner:
        return None
    return "actions", body, owner


_BY_DATE = (
    r"(?:today|tonight|tomorrow|noon|midnight|EOD|EOW|COB|the end of|end of|"
    r"next (?:week|month|sprint|meeting)|(?:this |next )?(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|\d{1,4})\b"
)
DELIVERY_BY = re.compile(r"\s+by\s+(?=" + _BY_DATE + ")", re.I)


def english_commitment(owner, task, turn, doc):
    if owner not in {"I", "We"} and is_placeholder(owner):
        return None
    clean = re.sub(r"\{(?:disfmarker|vocalsound|pause)\}", " ", task, flags=re.I)
    clean = " ".join(clean.split()).strip(" .,")
    if speech_status(clean) != "ordinary":
        return None
    clean = _EN_PREFIX.sub("", clean)
    if not clean or _CHAIRING.match(clean) or _EN_PRONOUN.match(clean):
        return None
    if re.search(
        r"\b(?:not|never|maybe|might|probably|perhaps|won't|would|going to)\b", clean, re.I
    ):
        return None
    verb = _EN_TASK.match(clean)
    if not verb:
        return None
    target = verb[1].strip(" .,!")
    if target.casefold() in {
        "it",
        "one",
        "something",
        "them",
        "that",
        "this",
        "time",
        "some",
        "it now",
    }:
        return None
    if owner == "We":
        # An inclusive pronoun never becomes a real person's name.
        if not (
            DELIVERY_BY.search(" " + clean)
            or re.search(
                r"\b(?:go ahead with|before |deadline|tomorrow|next (?:week|month))", clean, re.I
            )
        ):
            return None
        owner = None
    elif owner == "I":
        owner = turn.get("speaker")
    elif owner not in doc.get("speakers", {}):
        # Avoid assigning promises to e.g. "Government" or "Software".
        if not (
            DELIVERY_BY.search(" " + clean)
            or re.search(r"\b(?:before |tomorrow|next (?:week|month))", clean, re.I)
        ):
            return None
    return owner, clean


def plausible_chinese(owner, title, sentence, doc):
    if _CN_WEAK_PREFIX.search(title) or title.startswith(
        ("的", "了", "自", "之后", "时候", "，", ",")
    ):
        return False
    if owner == "我":
        if title.startswith("把") and not re.search(
            r"交到|发给|传给|完成|更新|整理|同步|交付|修好|做完|改好|发出|补齐|上传|提交|落实|给到|处理|核对|汇总|发送",
            title,
        ):
            return False
        return not title.startswith(("一下", "一下子", "给大家", "向大家", "谢谢", "感谢"))
    if owner in doc.get("speakers", {}):
        return True
    if _CN_GROUP.match(owner) or _CN_BAD_END.search(owner):
        return False
    if title.startswith("任") and "负责任" in sentence:
        return False
    if "负责" in sentence or re.search(r"(?:交给|确定由|确认由|改由)", sentence):
        return True
    if re.search(
        r"(?:社会|大会|机会|理会|协会|学会|体会|都会|委员会|年会|总会)", sentence[: len(owner) + 2]
    ):
        return False
    # The generic 来 in e.g. 近年来, 对企业来讲 and 看起来 is not a delegation.
    # Bare 来 needs both a plausible name and a specific work predicate.
    if not _CN_TASK.match(title):
        return False
    if re.search(
        r"(?:以来|接下来|起来|本来|近年|几年来|将来|原来|从来|来讲|来说|来看|带来|出来|用来|未来)",
        sentence[: len(owner) + 5],
    ):
        return False
    return bool(
        re.search(r"(?:由|请|交给)", sentence)
        or re.fullmatch(r"[小老阿][\u3400-\u9fff]{1,2}", owner)
        or re.search(re.escape(owner) + r"(?:会|将|明天|后天|今天|[本下这]?周)", sentence)
    )
