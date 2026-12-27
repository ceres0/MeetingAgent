"""Portable outputs. No internal ledgers, raw prompts or unselected private notes."""

import json
import re
from datetime import UTC, date, datetime
from html import escape
from typing import Literal

from pydantic import Field

from meeting_agent.storage import Conflict
from meeting_agent.studio.chapters import outline
from meeting_agent.studio.masking import DisclosureMask, MaskingOptions, for_masking
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.transcript import check_version

HEADINGS = {
    "summary": "会议摘要",
    "decisions": "会议决定",
    "changes": "更正与变更",
    "actions": "待确认行动",
    "risks": "风险",
    "questions": "待确认问题",
    "proposals": "讨论中的建议",
}
STATES = {
    "open": "待开始",
    "in_progress": "进行中",
    "blocked": "阻塞",
    "completed": "已完成",
    "cancelled": "已取消",
}


class Export(MaskingOptions):
    format: Literal["markdown", "text", "vtt", "json", "calendar"]
    ai: bool = False
    job_id: str | None = Field(default=None, max_length=128)
    include_evidence: bool = False
    include_chapters: bool = False
    include_agenda: bool = False
    include_word_pairs: bool = False
    include_memo: bool = False
    redact_contacts: bool = False
    part: int | None = Field(default=None, ge=0, le=9999)


def redact(value):
    value = re.sub(r"(?i)(?<![a-z0-9._%+-])[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", "[邮箱]", value)
    return re.sub(r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d){8}(?!\d)", "[手机号]", value)


def timestamp(value):
    if not 0 <= value <= 3_600_000:
        raise Conflict("invalid time", "incomplete_timing")
    t = round(1000 * value)
    return f"{t // 3600000:02d}:{(t // 60000) % 60:02d}:{(t // 1000) % 60:02d}.{t % 1000:03d}"


def _markdown(value):
    value = escape(str(value or "").replace("\r", " ").replace("\n", " "), quote=False)
    return re.sub(r"([\\\x60*_\[\]#|])", r"\\\1", value)


def _caption(t):
    return (f"{t['speaker']}：" if t["speaker"] else "") + t["text"]


def _page(t, doc):
    source = f"文件 {t['part'] + 1} · " if len(doc["parts"]) > 1 else ""
    if t.get("source_line"):
        return f"{source}第 {t['source_line']} 行"
    if loc := t.get("word"):
        if "paragraph" in loc:
            return f"{source}Word 第 {loc['paragraph']} 段"
        return f"{source}表 {loc['table']} · 第 {loc['row']} 行 · 第 {loc['cell']} 格"
    if not t.get("page"):
        return None
    number = str(t["page"])
    if t.get("last_page") != t["page"]:
        number += f"–{t['last_page']}"
    return f"{source}第 {number} 页"


def _doc(doc, minutes, tasks, options, navigation):
    def format_text(value):
        return _markdown(redact(value) if options.redact_contacts else value)

    loc = {t["id"]: t for t in doc["turns"]}
    lines = [
        f"# {format_text(doc['title'])}",
        "",
        f"{doc['meeting_date'] or '日期未提供'} · 修订 {doc['revision']} · "
        + (
            "本地摘录"
            if minutes["engine"] == "local"
            else f"模型归纳 / {format_text(minutes['model'])}"
        ),
        "",
        "以下为整理稿，请在发送前核对。",
    ]
    seen = set()
    cited = []
    if navigation:
        lines += ["", "## 分段导航（来源议程或本地估计）", ""]
        for entry in navigation:
            start = loc[entry["first"]]
            when = (
                timestamp(start["start"])[:-4]
                if start["start"] is not None
                else start["clock"] or _page(start, doc)
            )
            label = f"第 {entry['number']} 节"
            if entry.get("title"):
                label += " · " + format_text(entry["title"])
            if when:
                label += " · " + when
            if (
                len(doc["parts"]) > 1
                and not start.get("page")
                and not start.get("source_line")
                and not (start.get("word") and start["start"] is None)
            ):
                label += f" · 文件 {entry['part'] + 1}"
            lines.append(
                f"- {label} 〔{entry['first']}–{entry['last']}〕 {format_text(entry['excerpt'])} 〔{entry['ref']}〕"
            )
            if entry["ref"] not in seen:
                seen.add(entry["ref"])
                cited.append(loc[entry["ref"]])
    for key, label in HEADINGS.items():
        if not minutes[key]:
            continue
        lines += ["", "## " + label, ""]
        for item in minutes[key]:
            text = format_text(item["text"])
            if item.get("decision_marker"):
                text = "〔原文标作决定，语气待核对〕" + text
            if key == "actions":
                text = f"{format_text(item['owner'] or '负责人待定')} · {text} · {format_text(item['due_date'] or item['due_raw'] or '期限待定')}"
                if item.get("from_marker"):
                    text = "〔书面账号待核实〕" + text
                if item.get("condition"):
                    text += " · 前提：" + format_text(item["condition"])
            refs = []
            for tid in item["refs"]:
                t = loc[tid]
                stamp = (
                    timestamp(t["start"])[:-4]
                    if t["start"] is not None
                    else t["clock"] or _page(t, doc)
                )
                refs.append(f"{tid} {stamp}" if stamp else tid)
                if tid not in seen:
                    cited.append(t)
                    seen.add(tid)
            lines.append(f"- {text} 〔{', '.join(refs)}〕")
    if options.include_agenda and minutes.get("agenda"):
        lines += ["", "## 逐项记录", "", "依原文件字段整理。讨论摘要不代表批准，结论可能附有条件。"]
        for topic in minutes["agenda"]:
            prefix = f"文件 {topic['part'] + 1} · " if len(doc["parts"]) > 1 else ""
            lines += [
                "",
                f"### {prefix}议题 {topic['number']} · {format_text(topic['title'])} 〔{topic['ref']}〕",
                "",
            ]
            for name, label in (
                ("outcome", "结论原文"),
                ("pending", "遗留事项"),
                ("notes", "讨论记录"),
            ):
                rows = topic[name]
                if not rows and name in topic["labels"]:
                    lines.append(f"- {label} · 未找到正文")
                for item in rows:
                    refs = item["refs"]
                    lines.append(f"- {label} · {format_text(item['text'])} 〔{', '.join(refs)}〕")
                    for ref in [topic["ref"], *refs]:
                        if ref not in seen:
                            seen.add(ref)
                            cited.append(loc[ref])
    if options.include_word_pairs and doc.get("word_pairs"):
        lines += ["", "## 文档问答", "", "按原表或已选段落整理。答复可能附有条件，不能视为已落实。"]
        for index, pair in enumerate(doc["word_pairs"], 1):
            prompt = loc[pair["prompt_refs"][0]]
            label = "已选段落" if pair.get("section") else "原表同一行"
            lines.extend(["", f"### 问答 {index} · {label} · {_page(prompt, doc)}", ""])
            for key, title in (("prompt_refs", "提问"), ("refs", "答复")):
                if not pair[key]:
                    lines.append(f"- {title} · 未见文字")
                    continue
                for j, ref in enumerate(pair[key]):
                    t = loc[ref]
                    # Only the presentation text is safe in a masked document.
                    # The immutable quote may still include private content.
                    name = title if not j else title + "续"
                    lines.append(f"- {name} · {format_text(t['text'])} 〔{ref} · {_page(t, doc)}〕")
    if tasks:
        lines += ["", "## 已确认任务与当前进度", ""]
        for t in tasks:
            lines.append(
                f"- {format_text(t['owner'])} · {format_text(t['title'])} · {format_text(t['due_date'] or '日期未定')} · {STATES.get(t['status'], '待确认')}"
            )
    if options.include_evidence and cited:
        lines += ["", "## 引用发言", ""]
        for t in cited:
            suffix = "（含人工校正）" if t["edited"] else ""
            position = _page(t, doc) or f"第 {t['part'] + 1} 段"
            lines.append(f"- {t['id']} · {position} · {format_text(_caption(t))}{suffix}")
    if options.include_memo and doc["memo"]:
        lines += ["", "## 个人笔记", "", *[format_text(line) for line in doc["memo"].splitlines()]]
    return "\n".join(lines) + "\n"


def _ical(value):
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("\r", "")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def _fold(value):
    chunks = [""]
    length = 0
    for char in value:
        count = len(char.encode("utf-8"))
        if length + count > 75:
            chunks.append(" ")
            length = 1
        chunks[-1] += char
        length += count
    return "\r\n".join(chunks)


def calendar(tasks):
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Meeting Agent//Meeting Studio//ZH",
        "CALSCALE:GREGORIAN",
    ]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    count = 0
    for task in tasks:
        if task["status"] in {"completed", "cancelled"}:
            continue
        try:
            day = date.fromisoformat(task.get("due_date") or "")
        except ValueError:
            continue
        count += 1
        lines += [
            "BEGIN:VEVENT",
            f"UID:{task['task_id']}@meeting-agent.local",
            f"DTSTAMP:{stamp}",
            f"SEQUENCE:{task['version']}",
            f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
            "SUMMARY:" + _ical(f"到期 · {task['title']}"),
            "DESCRIPTION:"
            + _ical(f"{task['owner']} · {STATES[task['status']]} · {task['meeting_title']}"),
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    if not count:
        raise Conflict("no calendar dates", "no_calendar_dates")
    return "\r\n".join(_fold(line) for line in [*lines, "END:VCALENDAR"]) + "\r\n", count


def _private_copy(doc, minutes, tasks, options, navigation):
    # Work on presentation fields only. Do not rewrite the source or re-run
    # task extraction on pseudonyms. Keep the original timestamps and IDs.
    owners = [t["owner"] for t in tasks if t.get("owner")]
    if minutes:
        owners.extend(a["owner"] for a in minutes["actions"] if a.get("owner"))
    roster = [*for_masking(doc), *({"text": "", "speaker": name} for name in owners)]
    guard = DisclosureMask(
        roster, doc["title"], doc["memo"] if options.include_memo else "", options.private_terms
    )
    title = "会议遮盖副本"

    sanitized = list(guard.rows(doc["turns"]))
    displayed = {r["id"]: r["text"] for r in sanitized}

    def masked(row, keys):
        related = [
            *row.get("refs", ()),
            row.get("ref"),
            row.get("first"),
            row.get("last"),
            row.get("id"),
        ]
        crosses = any(ref in guard.crossing_refs for ref in related)
        may_clip = any(ref in guard.link_refs or ref in guard.account_refs for ref in related)
        result = {**row}
        for field in keys:
            if not row.get(field):
                continue
            value = guard.text(row[field])
            # A shortened sentence can start *inside* a parameter or host,
            # even when the original URL fits in a single source turn.
            if crosses or may_clip and not any(value in displayed.get(ref, "") for ref in related):
                value = "〔含敏感片段，请在本机核对〕"
            result[field] = value
        return result

    views = [
        {**masked(row, ("topic",)), **safe}
        for row, safe in zip(doc["turns"], sanitized, strict=True)
    ]
    view = {
        **doc,
        "turns": views,
        "title": title,
        "memo": guard.text(doc["memo"]) if options.include_memo else "",
    }
    safe_tasks = [
        {
            **masked(t, ("title",)),
            "owner": guard.labels.get(t.get("owner"), "待确认"),
            "meeting_title": title,
        }
        for t in tasks
    ]
    safe_minutes = None
    if minutes:
        safe_minutes = {**minutes}
        if minutes.get("agenda"):
            safe_minutes["agenda"] = [
                {
                    **masked(topic, ("title",)),
                    **{
                        k: [masked(row, ("text",)) for row in topic[k]]
                        for k in ("outcome", "pending", "notes")
                    },
                }
                for topic in minutes["agenda"]
            ]
        for kind in HEADINGS:
            entries = []
            for item in minutes[kind]:
                safe = masked(item, ("text", "condition", "due_raw"))
                if item.get("owner"):
                    safe["owner"] = guard.labels.get(item["owner"])
                entries.append(safe)
            safe_minutes[kind] = entries
    sections = [masked(c, ("title", "excerpt")) for c in navigation]
    return view, safe_minutes, safe_tasks, sections


def export_document(doc, ai, tasks, options):
    check_version(doc, options)
    minutes = None
    navigation = []
    if options.format == "markdown":
        if options.ai and not ai:
            raise Conflict("no current minutes", "stale_document")
        minutes = ai if options.ai else local_minutes(doc)
        if options.include_chapters:
            navigation = outline(doc["turns"])
    if options.mask_sensitive:
        doc, minutes, tasks, navigation = _private_copy(doc, minutes, tasks, options, navigation)
    turns = [t for t in doc["turns"] if options.part is None or t["part"] == options.part]
    if not turns:
        raise Conflict("invalid range", "invalid_part")
    kind = options.format
    count = len(turns)
    if kind == "calendar":
        # Redact before line folding so long names cannot split a contact in half.
        if options.redact_contacts:
            tasks = [
                {**task, **{key: redact(task[key]) for key in ("owner", "title", "meeting_title")}}
                for task in tasks
            ]
        content, count = calendar(tasks)
        extension, mime = "ics", "text/calendar"
    elif kind == "markdown":
        content = _doc(doc, minutes, tasks, options, navigation)
        extension, mime = "md", "text/markdown"
    elif kind == "json":
        data = {k: doc[k] for k in ("title", "meeting_date", "meeting_timezone")}
        data["turns"] = [
            {
                "text": t["text"],
                "speaker": t["speaker"],
                "timestamp_start": t["start"],
                "timestamp_end": t["end"],
                **({"topic": t["topic"]} if t.get("topic") else {}),
            }
            for t in turns
        ]
        content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        extension, mime = "json", "application/json"
    elif kind == "vtt":
        if (
            len({t["part"] for t in turns}) != 1
            or any(
                t["start"] is None
                or t["end"] is None
                or t["end"] > 3600000
                or round(t["end"] * 1000) <= round(t["start"] * 1000)
                for t in turns
            )
            or any(t["start"] < prev["start"] for prev, t in zip(turns, turns[1:], strict=False))
        ):
            raise Conflict("complete timed captions required", "incomplete_timing")
        lines = ["WEBVTT", ""]
        for i, t in enumerate(turns, 1):
            lines.extend(
                [
                    str(i),
                    f"{timestamp(t['start'])} --> {timestamp(t['end'])}",
                    escape(" ".join(_caption(t).splitlines()), quote=False),
                    "",
                ]
            )
        content = "\n".join(lines) + "\n"
        extension, mime = "vtt", "text/vtt"
    else:
        lines = []
        prior = None
        for t in turns:
            if prior != t["part"] and len(doc["parts"]) > 1:
                lines.append(f"【第 {t['part'] + 1} 段】")
            prior = t["part"]
            stamp = timestamp(t["start"]) if t["start"] is not None else t["clock"] or _page(t, doc)
            if t.get("word") and t["start"] is not None:
                stamp += " · " + _page(t, doc)
            lines.append((f"[{stamp}] " if stamp else "") + _caption(t))
        content = "\n".join(lines) + "\n"
        extension, mime = "txt", "text/plain"
    if options.redact_contacts and kind != "calendar":
        content = redact(content)
    return {"content": content, "extension": extension, "mime": mime, "count": count}
