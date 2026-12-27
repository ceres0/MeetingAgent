"""List markers in plain written minutes. A handle is a hint, never an identity assertion."""

import re

from meeting_agent.studio.commitments import _EN_TASK, is_placeholder

_LIST = re.compile(r"^(?:[-+*]|\d{1,4}[.)])\s+")
_LINE = re.compile(r"^(AI|TO[ -]?DO|Action(?: item)?|Decision|Resolution)\b(.*)$", re.I)
_NAME = r"@[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}"
_MENTIONS = re.compile(r"(?<![\w.+-])" + _NAME)
_ASSIGNED = re.compile(
    r"^\s*(?:[([]\s*)?(" + _NAME + r")(?:[])]\s*)?\s*(?:[:：]\s*|(?:to|will|shall)\s+)(.+)$", re.I
)
_UNSAFE = re.compile(
    r"[?？]|\b(?:pending|tbd|tentative|maybe|perhaps|suggest(?:ed)?|proposal|proposed|"
    r"undecided|not yet|may|might|should|could|needs? to be decided|consider|if possible|"
    r"can we|if we|waiting for|to be confirmed|not decided)\b",
    re.I,
)
_FINISHED = re.compile(
    r"^(?:\[(?:x|done|closed)\]|~~|(?:done|closed|cancelled|canceled|completed|withdrawn)[:.! -])|(?:~~|\[(?:done|closed|completed|cancelled)\]|✅)\s*$",
    re.I,
)
_ASSIGNEE_FIELD = re.compile(r"[,;；，]\s*(?:owner|assignee|负责人)\s*[:：]", re.I)


def header(raw):
    value = raw.strip()
    bullet = _LIST.match(value)
    if bullet:
        value = value[bullet.end() :].strip()
    styled = value.startswith("**")
    if styled:
        value = value.replace("**", "")
    label = _LINE.fullmatch(value)
    if not label:
        return None
    tag, rest = label[1].lower(), label[2].strip()
    body = rest.lstrip(":：").strip()
    start = bool(re.match(r"^[([]?\s*@[a-zA-Z0-9]", body))
    if tag == "ai":
        if not start or (not bullet and not styled and rest.startswith((":", "："))):
            return None
    elif not rest.startswith((":", "：")) and not start:
        return None
    if not (bullet or styled) and tag in {"action", "action item", "decision", "resolution"}:
        return None  # Existing plain log protocol, including filing receipts.
    return tag, body


def layout_marker(raw):
    return header(raw) is not None


def interpret(turn, doc):
    parts = doc.get("parts", [])
    part = turn.get("part", 0)
    if (
        not parts
        or part >= len(parts)
        or parts[part].get("format") != "text"
        or turn.get("speaker")
    ):
        return None
    content = turn["text"]
    marked = header(content)
    if not marked:
        return None
    tag, body = marked
    if _ASSIGNEE_FIELD.search(body):
        return None
    unlabelled = _MENTIONS.sub("", body)
    if not body or len(re.sub(r"[\W_]", "", unlabelled)) < 4:
        return ("ignore", "", None)
    if _FINISHED.search(content) or _FINISHED.search(body):
        return ("changes", content, None)
    if tag in {"decision", "resolution"}:
        if _UNSAFE.search(body):
            return ("questions", content, None)
        return ("decisions", body, None)
    if _UNSAFE.search(body):
        return ("written_check", body, "written_uncertain")
    if len(_MENTIONS.findall(body)) > 1:
        return ("written_check", body, "written_multiple")
    matched = _ASSIGNED.fullmatch(body)
    if matched:
        owner = matched[1][1:]
        task = matched[2].strip()
        if _EN_TASK.match(task) and not is_placeholder(owner):
            return ("actions", task, owner)
    return ("written_check", body, "written_owner")
