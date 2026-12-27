"""Optional conservative checks for linked, visible source evidence."""

import re
import unicodedata

from meeting_agent.studio.evidence import answer_runs, terms
from meeting_agent.studio.literals import (
    LIMIT,
    locations,
    requirements,
)
from meeting_agent.studio.literals import (
    absent as absent,
)
from meeting_agent.studio.literals import (
    literal_requirements as literal_requirements,
)


def _joint_passage(doc, visible, overlap, threshold):
    """Allow complementary statements, never fill a gap with unseen text."""
    if len(visible) < 2:
        return []
    rows = doc["turns"]
    lookup = {ref: words for ref, words in zip((v["id"] for v in visible), overlap, strict=True)}
    best = []
    size = 0
    for run in answer_runs(rows):
        for i, start in enumerate(run):
            if rows[start]["id"] not in lookup or not rows[start].get("speaker"):
                continue
            union = set()
            refs = []
            for j in run[i : i + 4]:
                t = rows[j]
                if (
                    t["id"] not in lookup
                    or re.search(r"[?？]", t["text"])
                    or (refs and t.get("topic"))
                ):
                    break
                refs.append(t["id"])
                union.update(lookup[t["id"]])
                if len(refs) > 1 and len(union) >= threshold and len(union) > size:
                    best = list(refs)
                    size = len(union)
    return best


def _background_only(question, missing, texts):
    """A long preamble can name publications the response does not repeat.

    Only release an excerpt when a specific phrase is shared, the missing
    terms are confined to the preamble, and the actual request has support.
    """
    if not missing or len(question) < 40:
        return False
    question = unicodedata.normalize("NFKC", question)
    parts = re.split(
        r"(?<=[。！？])\s*(?=请|对此|那么|能否|您|如何)|(?=请问)", question, maxsplit=1
    )
    if len(parts) != 2 or len(parts[0]) < 12:
        return False
    intro, request = parts
    if any(v not in intro or v in request for v in missing) or re.search(
        r"是否属实|准确吗|对吗|真的|核实|确认|多少|几[%％]", request
    ):
        return False
    words = set(terms(request))
    if len(words) < 5:
        return False
    for text in texts:
        if len(set(terms(text)) & words) < max(4, len(words) * 0.2):
            continue
        if any(
            s[i : i + 9] in text
            for s in re.findall(r"[一-鿿]{9,}", question)
            for i in range(len(s) - 8)
        ):
            return True
    return False


def check_excerpt_numbers(question, result):
    """Alert on numbers missing from the text the user can read and copy.

    Only inspect visible excerpts. Do not turn a partial search into a negative
    claim about a whole meeting, or treat a visible number as verified.
    """
    if result.get("insufficient") or not result.get("items"):
        return result
    targets = [v for v in requirements(question) if any(c.isdecimal() for c in v)]
    if not targets:
        return result
    missing = absent(targets[:LIMIT], [v["text"] for v in result["items"]])
    if not missing and len(targets) <= LIMIT:
        return result
    return {
        **result,
        "unseen_numbers": missing,
        "unchecked_numbers": max(0, len(targets) - LIMIT),
    }


_VERIFY_AMOUNT = re.compile(
    r"(?:是否|能否|是不是|可否|有没有|有沒有|究竟|属实|屬實|准确|準確|核实|核實|确认|確認|"
    r"对吗|對嗎|真的|还是|還是|[吗嗎]|(?<![什甚怎那这這多])(?:么|麼)(?=[?!。]|$)|到底|何时|哪天|多少|几[日月时点人家个名]|是否正确|"
    r"\b(?:is|was|are|were|does|did|will|confirm|correct|true|how many|how much|when|which date)\b)",
    re.I,
)


def _paired_context(question, result, missing, visible):
    """Distinguish locating an actual reply from verifying a figure in its prompt.

    Never reopen generic excerpts, another question, a task or a pre-existing
    literal conflict. All unconfirmed terms stay visible and travel with copies.
    """
    if (
        result.get("intent") != "dialogue"
        or not result.get("items")
        or not visible
        or not result["items"][0].get("prompt_ref")
    ):
        return False
    normalized = unicodedata.normalize("NFKC", question)
    pieces = [
        s.strip()
        for s in re.split(r"(?<=[。!?;])|,(?!\d{3}(?:\D|$))|(?=请问|請問)", normalized)
        if s.strip()
    ]
    old = requirements(question, quantities=False)
    extra = [v for v in missing if v not in old]
    # Only the clause with the added quantity matters for this exception.
    # A separate publication title may itself contain the word "whether".
    if not extra or any(_VERIFY_AMOUNT.search(s) and any(v in s for v in extra) for s in pieces):
        return False
    if re.search(
        r"属实|屬實|核实|核實|确认|確認|准确|準確|是真的吗|对吗|對嗎|对不对|對不對|数字正确|數字正確|哪[一個个]*(?:数字|數字)|\b(?:verify|correct|confirm|true)\b",
        normalized,
        re.I,
    ):
        return False
    if len(old) > LIMIT or len(absent(old, [v["text"] for v in visible])) > 1:
        return False
    return True


def cautious(doc, question, result):
    """Inspect only evidence that the user can open, never hidden retrieval results."""
    if result["intent"] in {"clarify", "different_meeting", "prompt_source"}:
        return result
    shown = (result["items"] or result.get("related") or [])[:5]
    if not shown:
        return {**result, "cautious": True}
    refs = list(dict.fromkeys(ref for item in shown for ref in item["refs"]))[:5]
    catalog = {t["id"]: t for t in doc["turns"]}
    visible = [catalog[ref] for ref in refs]
    literals = requirements(question)
    # A question shown as a diagnostic clue is not evidence for itself.
    question_only = result["insufficient"] and result["intent"] == "dialogue"
    checks = locations(literals[:LIMIT], [] if question_only else visible)
    missing = [item["term"] for item in checks if not item["locations"]]
    keys = set(terms(question))
    overlap = [set(terms(t["text"])) & keys for t in visible]
    thin = bool(
        result["intent"] == "excerpts"
        and keys
        and re.search("[一-鿿]", question)
        and max(map(len, overlap), default=0) < 0.2 * len(keys)
    )
    joined = []
    background = bool(
        not result["insufficient"]
        and len(missing) > 1
        and _paired_context(question, result, missing, visible)
    )
    if result["intent"] == "excerpts" and not result["insufficient"] and len(keys) >= 20:
        if thin and not missing:
            joined = _joint_passage(doc, visible, overlap, 0.28 * len(keys))
        if len(missing) > 1 and not thin:
            background = _background_only(question, missing, [t["text"] for t in visible])
    response = {
        **result,
        "cautious": True,
        "unmatched": missing,
        "low_coverage": thin,
        "checked_refs": [] if question_only else refs,
        "literal_checks": checks,
        "unchecked_count": max(0, len(literals) - LIMIT),
        "joint_refs": joined,
        "background_unverified": background,
    }
    if not result["insufficient"] and (
        len(literals) > LIMIT
        or (len(missing) > 1 and not background)
        or (
            thin
            and not joined
            and not ((result.get("focused_lead") or result.get("partial_excerpt")) and not missing)
        )
    ):
        return {
            **response,
            "intent": "evidence_gap",
            "items": [],
            "total": 0,
            "insufficient": True,
            "related": shown,
        }
    return response
