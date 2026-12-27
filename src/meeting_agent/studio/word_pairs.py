"""Explicit question/answer columns. No inferred relationships across table or source boundaries."""

import re
import unicodedata
from collections import defaultdict

from meeting_agent.studio.word_sections import bind_sections

_QUESTION = {"问题", "提问", "问题描述", "问", "问题内容", "question", "questions", "query"}
_ANSWER = {
    "回答",
    "答复",
    "答",
    "回复",
    "解答",
    "回应",
    "answer",
    "answers",
    "response",
    "responses",
    "reply",
}
_EMPTY = re.compile(
    r"(?i)(?:[-—–.。…/\s]*|待答复|待补充|待确认|待回复|待定|暂无(?:回答|回复|答复)?|未答复|未回答|未回复|"
    r"tbd|tbc|n/?a|no (?:answer|response)|not (?:answered|provided)|pending|to be confirmed)[.。]?"
)


def key(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()).strip().removesuffix("?").strip()


def columns(rows, merged):
    """One unambiguous pair of column labels on the first row of a rectangular table."""
    widths = defaultdict(set)
    schemas = []
    for row in rows:
        widths[row.table].add(len(row.cells))
        if row.row != 1 or row.table in merged:
            continue
        names = [key(v).strip(" :").casefold() for v in row.cells]
        prompts = [i for i, v in enumerate(names, 1) if v in _QUESTION]
        replies = [i for i, v in enumerate(names, 1) if v in _ANSWER]
        if len(prompts) == len(replies) == 1:
            schemas.append({"table": row.table, "prompt": prompts[0], "answer": replies[0]})
    return [v for v in schemas if len(widths[v["table"]]) == 1]


def join_turns(turns):
    bits = []
    previous = None
    for t in turns:
        if previous is not None and previous["char_end"] < t["char_start"]:
            bits.append("\n")
        bits.append(t["text"] if t["edited"] else t["quote"])
        previous = t
    return "".join(bits).strip()


def bind(parts, turns):
    schemas = {
        (i, c["table"]): c for i, p in enumerate(parts) for c in p.get("word", {}).get("qa", [])
    }
    sections = bind_sections(parts, turns)
    if sections:
        by_id = {t["id"]: t for t in turns}
        for pair in sections:
            pair["has_text"] = not _EMPTY.fullmatch(join_turns([by_id[i] for i in pair["refs"]]))
    if not schemas:
        return sections
    rows = defaultdict(lambda: defaultdict(list))
    exclude = set()
    for t in turns:
        loc = t.get("word", {})
        value = t["part"], loc.get("table")
        schema = schemas.get(value)
        if not schema:
            continue
        if loc["row"] == 1:
            if t["edited"]:
                exclude.add(value)
            continue
        if loc["cell"] in (schema["prompt"], schema["answer"]):
            rows[*value, loc["row"]][loc["cell"]].append(t)
    pairs = []
    for (part, table, _), cells in rows.items():
        if (part, table) in exclude:
            continue
        schema = schemas[part, table]
        prompts = cells[schema["prompt"]]
        if not prompts or not key(join_turns(prompts)):
            continue
        answers = cells[schema["answer"]]
        pairs.append(
            {
                "prompt_refs": [t["id"] for t in prompts],
                "refs": [t["id"] for t in answers],
                "has_text": not _EMPTY.fullmatch(join_turns(answers)),
            }
        )
    if sections:
        return sorted(pairs + sections, key=lambda v: int(v["prompt_refs"][0][1:]))
    return pairs


def visible(doc):
    if not doc.get("word_pairs"):
        return
    by_id = {t["id"]: t for t in doc["turns"]}
    for pair in doc["word_pairs"]:
        if all(i in by_id for i in pair["prompt_refs"] + pair["refs"]):
            yield pair, [by_id[i] for i in pair["prompt_refs"]], [by_id[i] for i in pair["refs"]]


# Pair only an explicitly requested answer to a quoted question. If the quote
# is missing, lexical neighbours are particularly misleading.
_EXPLICIT = re.compile(
    r'(?i)^(?:(?:请问|请查找|查找|关于|针对|请看|请找)?\s*[“「"](?P<zh>[^”」"]{1,1350})[”」"]'
    r"\s*(?:的|有|怎么|如何|当时怎么)?(?:答复|回答|回复|回应)(?:是(?:什么|怎么说的)?|了?吗|了?么|的)?"
    r"|(?:what (?:was|is) (?:the )?(?:response|reply|answer) to|how (?:did they|do they) (?:respond|reply) to|"
    r'show (?:me )?(?:the )?(?:answer|response) to)\s+[“"](?P<en>[^”"]{1,1350})[”"])\s*[?？.。]?$'
)


def _contains(original, fragment):
    if fragment == original:
        return True
    if sum(c.isalnum() for c in fragment) < 5:
        return False
    pad_left = bool(re.match(r"[a-zA-Z0-9_]", fragment))
    pad_right = bool(re.search(r"[a-zA-Z0-9_]$", fragment))
    pattern = (r"(?<![A-Za-z0-9_])" if pad_left else "") + re.escape(fragment)
    if pad_right:
        pattern += r"(?![A-Za-z0-9_])"
    return bool(re.search(pattern, original))


def lookup(doc, question):
    if not doc.get("word_pairs"):
        return None
    quote = _EXPLICIT.fullmatch(question.strip())
    query = key((quote["zh"] or quote["en"]) if quote else question)
    if not query:
        return None
    matched = []
    for pair, prompt, reply in visible(doc):
        original = key(join_turns(prompt))
        if original == query if not quote else _contains(original, query):
            matched.append((pair, prompt, reply))
    if not matched and not quote:
        return None
    result = {
        "engine": "local",
        "intent": "dialogue",
        "retrieval": "word_row",
        "scanned_turns": len(doc["turns"]),
        "total": 0,
        "items": [],
        "insufficient": True,
    }
    if not matched:
        return {**result, "word_gap": "no_quote"}
    if len(matched) > 1 or not matched[0][0]["has_text"]:
        return {
            **result,
            "word_gap": "repeated" if len(matched) > 1 else "blank",
            "matched_rows": len(matched),
            "related": [
                {"text": join_turns(p)[:160], "refs": [p[0]["id"]]} for _, p, _ in matched[:8]
            ],
        }
    pair, _, replies = matched[0]
    chosen = []
    for reply in replies:
        if len(chosen) >= 5 or (
            chosen and sum(len(t["text"]) for t in chosen) + len(reply["text"]) > 1800
        ):
            break
        chosen.append(reply)
    item = {
        "text": join_turns(chosen),
        "refs": [t["id"] for t in chosen],
        "prompt_ref": pair["prompt_refs"][0],
        "prompt_refs": pair["prompt_refs"][:5],
        **({"word_section": True} if pair.get("section") else {"word_row": True}),
        "partial_row": len(replies) > len(chosen),
    }
    if pair.get("section"):
        result["retrieval"] = "word_section"
    return {**result, "total": 1, "items": [item], "insufficient": False}
