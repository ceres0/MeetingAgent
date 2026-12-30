"""Local warrants for keeping an explicit information gap as a warning.

A question marks the topic, never a positive premise. A later answer is
required for a claim of deferral. An unanswered *cited* question can only
support a statement about missing information in the provided evidence.
"""

import re

from meeting_agent.studio import (
    byline_check,
    claim_sequence,
    meaning,
    participant_evidence,
    predicate_review,
    proposition,
)

GAP = re.compile(
    r"(?:尚未|暂未|未能|没有|未)(?:在(?:相关|本次)?(?:发言|原文|答复|回答|引文)中)?(?:被)?(?:明确|具体|直接)?(?:说明|透露|回应|回答|披露|提及|提供|公布|说明过|给出)(?:过|相关信息)?$"
)
UNRESOLVED = re.compile(
    r"^(?:目前|当前|现阶段|暂时)?(?:尚未|暂未|还未|没有|未能)(?:明确|确定|公布|披露|提供|透露)"
)
DEFERRED = re.compile(
    r"(?:尚未|暂未|还未|无法|不能|不便|暂时不)(?:.{0,6})(?:明确|确定|披露|透露|分享|回答|公布|提供)|(?:目前|暂时|暂|还|尚)?没有(?:任何|更多|相关|具体|明确)?[^,。!?;]{0,12}(?:分享|公布|披露|提供|透露|进展|消息|计划)"
)
COMMITMENT = re.compile(
    r"完成|落实|承诺|采取|决定|证实|批准|确定了|实施|已经|导致|实际|宣布|达成|签署|投产|同意|批准|拒绝"
)
DISPUTE = re.compile(
    r"除非|如果|一旦|更正|撤回|有误|否认|并非|并不|不代表|此前|原计划|改为|说法|传言|传闻|据称|例如|误解|不准确|错误|假设|外界|媒体称|转述|声称|[「」“”\"?？]"
)
STATUS = re.compile(
    r"(?:截至)?(?:目前|当前|现阶段|现在)(?:尚无|无|暂无|没有|尚未|未有|还没有|并无|暂未)"
)
REFERENCE = re.compile(r"^(?:请|敬请)?以.{2,32}为准$")


def point(row):
    return proposition.Support(row["id"], 0, len(row["text"]))


def last_question(local, refs, text):
    if (
        len(refs) != 1
        or local[-1]["id"] != refs[0]
        or not proposition.is_question(local[-1])
        or len(text) > 74
        or text.rstrip().endswith(("?", "？"))
    ):
        return None
    line = proposition.plain(text)
    if not (ending := GAP.search(line)) or claim_sequence.COUNT.search(line):
        return None
    prompt = local[-1]["text"]
    head = line[: ending.start()]
    if not re.search(r"(?:发言|原文|引文|答复|回答)中", ending[0]):
        return None
    # No independent positive assertion or shift of agent is allowed.
    if (
        not head
        or DISPUTE.search(head)
        or COMMITMENT.search(head)
        or re.search(r"[;。!]|但|尽管|可能|负责|表示|表明|据悉|计划|因而|已经|确定", head)
        or head.count(",") > 1
    ):
        return None
    tokens = claim_sequence.features(meaning.compact(head))
    if len(tokens) < 4 or len(
        tokens & claim_sequence.features(meaning.compact(prompt))
    ) < 0.46 * len(tokens):
        return None
    return point(local[-1])


def original_negative(local, refs, text):
    """Allow only a complete status, optionally followed by a literal source pointer."""
    if len(refs) != 1 or not 12 <= len(text) <= 160:
        return None
    rows = proposition.cited_rows(local, refs)
    if not rows or not byline_check.answer(rows[0]):
        return None
    item = rows[0]
    full = participant_evidence.norm(item["text"])
    line = proposition.plain(text)
    if (
        DISPUTE.search(full + line)
        or proposition.SUSPEND.search(full)
        or re.search("若|如有|如未|有可能|应当|或许|除去|倘|条件|不排除|为例", full)
        or re.search(r"[\d;。]", line)
    ):
        return None
    # Keep all negation and qualifiers, including inside the object. Merely
    # sharing the words around a negative is insufficient.
    marker = STATUS.search(line)
    if not marker or marker.start() > 8:
        return None
    prefix = line[: marker.start()]
    if prefix and not re.fullmatch(
        r"(?:该|此|本)?(?:项目|事项|产品|业务|进展|工作|计划|合作|交易|安排)", prefix
    ):
        return None
    parts = line[marker.start() :].split(",")
    if (
        len(parts) > 2
        or len(parts[0]) < 10
        or len(parts) == 2
        and not REFERENCE.fullmatch(parts[1])
    ):
        return None
    clean = proposition.GREETING.sub("", full)
    if len(parts) == 2:
        clean = clean.replace("。" + parts[1], "," + parts[1])
    before, found, after = clean.partition(",".join(parts))
    if not found or not re.fullmatch(
        r"(?:[。!.,\s]*(?:谢谢|感谢)(?:您|大家|各位)?(?:对(?:本)?公司)?(?:的)?(?:关注|支持|关心|聆听)?)*[。!.,\s]*",
        after,
    ):
        return None
    topic = before.rstrip(", ")
    if topic != prefix and not (
        prefix
        and topic.endswith(prefix)
        and len(topic) <= 50
        and re.fullmatch(
            r"(?:对于|针对|关于)(?:您|各位)?(?:所)?(?:提及|提到|关注|问及|咨询|关心)的[^,;。!?]{2,38}",
            topic,
        )
        and not re.search(
            r"不|无|没有|否|除|取消|仅|限定|未|暂停|尚|但|可能|拟|待|若|如|将|据|或者|以及|其他|和",
            topic,
        )
    ):
        return None
    return point(item)


def deferred(local, refs, text, existing):
    """The uncertain clause itself must carry the phrase in the old question alert."""
    code, fields = existing
    if code != "exchange_position" or fields["route"]["action"] != "withhold":
        return None
    if not fields.get("review_evidence") or len(fields["review_evidence"]) != 1:
        return None
    q = fields["review_evidence"][0]
    positions = {t["id"]: k for k, t in enumerate(local)}
    i = positions.get(q["ref"])
    if i is None or q.get("cited") or q.get("kind") != "question" or i + 1 >= len(local):
        return None
    row, reply = local[i], local[i + 1]
    if (
        reply["id"] not in refs
        or not byline_check.answer(reply)
        or not proposition.is_question(row)
        or not reply.get("speaker")
        or row.get("speaker") == reply["speaker"]
    ):
        return None
    if len({t.get("speaker") for t in local if t["id"] in refs}) != 1:
        return None
    excerpt = meaning.compact(row["text"][q["start"] : q["end"]])
    if len(excerpt) < 4:
        return None
    statement = participant_evidence.norm(text)
    segments = [v.rstrip(";。") for v in claim_sequence.SPLIT.findall(statement)]
    relevant = [s for s in segments if excerpt in meaning.compact(s)]
    if (
        len(relevant) != 1
        or not UNRESOLVED.match(relevant[0])
        or len(relevant[0]) > 52
        or "," in relevant[0]
        or DISPUTE.search(relevant[0])
        or COMMITMENT.search(relevant[0])
        or claim_sequence.COUNT.search(relevant[0])
    ):
        return None
    answer = participant_evidence.norm(reply["text"])
    if len(claim_sequence.features(excerpt) & claim_sequence.features(answer)) < 2:
        return None
    if not DEFERRED.search(answer) or re.search(
        "更正|撤回|有误|澄清|已明确|正式宣布|已经确定|条件是|如果|并非|不代表", answer
    ):
        return None
    return code, {
        **fields,
        "route": {
            **fields["route"],
            "action": "remind",
            "detail": "改述保留了未明确的范围，紧邻答复也有保留。请确认答复与问题指向同一事项。",
        },
        "review_evidence": [q, point(reply).public()],
    }


def revisit(local, refs, text, issue, secondary):
    from meeting_agent.studio.clause_policy import warning

    if not predicate_review.bounded(local, refs, text):
        return None
    held = secondary and secondary[1]["route"]["action"] == "withhold"
    if issue == "polarity" and not held and (proof := original_negative(local, refs, text)):
        return warning(issue, "原话保留了完整否定和当前时点。请核对否定范围和原文中的限定。", proof)
    if (
        issue == "question"
        and (not held or secondary[0] == "exchange_position")
        and (proof := last_question(local, refs, text))
    ):
        return warning(
            issue, "引用只能定位到问题。请核对完整答复，不能据此推断已发生或未发生。", proof
        )
    return None
