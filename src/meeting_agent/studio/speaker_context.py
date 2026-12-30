"""Test the exact question span that prompted the warning.

Only a verifiable attribution or a locally grounded report of the topic
can qualify. Neither adds an answer to the original citations. Decisions,
qualifications, quantities and other hard failures keep the original veto.
"""

import re

from meeting_agent.studio import (
    assertion_paths,
    byline_check,
    claim_sequence,
    predicate_review,
    proposition,
    support_alignment,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)

INTENT = re.compile(
    "是否|谁|如何|怎样|多少|什么|哪些|哪一|能否|请问|请教|有无|是不是|何时|有没有|可能|[?？]"
)
LIMIT = re.compile(
    r"据称|有消息|假设|设想|例如|如果|倘若|据说|但|撤回|取消|待定|承诺|责任人|授权|签署|签订|确认|已完成|同意|拒绝|批准|指派|决定|应当|安排|负责落实|已通过|更正|转述|传言|担心|免责声明|并非|原计划|此前|未能|必须|明确表示|会上决定"
)
REPORT = re.compile(r"(?:就|围绕|针对)?(?:介绍|讨论|谈到|说明|阐述|概述|提及|分享|强调|回应)")
TOPIC = re.compile(
    r"^(?:公司|企业|团队|部门|集团|本行|我们|本公司)(?:负责)?(?:应对|面临|关注|讨论|处理|解决|回应|介绍|说明)"
)
DANGER = re.compile(
    r"[\d%]|不会|不再|无需|已经|尚未|将于|计划于|预计|未来将|预计于|达成|并且|要求.{1,6}(?:负责|开展)|[?？]|导致|因为|因此|最终|从而|为了|旨在|由此|以致"
)
LABEL = re.compile(
    r"^(?:发言人|参会者)[a-z](?:介绍|指出|表示|提出|提到|认为|强调|说明|分享|谈到|称|说)"
)
PREFIX = re.compile(r"(?:发言人|参会者|提问)[a-z]")
DISPUTE = re.compile(
    "没有|并未|不能|不是|并不|无权|暂不|不会|尚未|反对|待确认|否认|恐怕|可能|据传|传闻|如果|撤销|不予|一度|不再"
)
QUESTION = re.compile("^(?:提问|问方|问题|投资者|媒体|记者|提问方|主持人提问)")


def strong(f):
    return (
        f.get("x_support_floor", 0) >= 0.45
        and f.get("x_local_average", 0) >= 0.70
        and not any(
            f.get(v)
            for v in (
                "x_lost_speaker",
                "x_unquoted_identity",
                "x_unknown_label",
                "two_sources",
                "misplaced",
            )
        )
    )


def declaration(row, excerpt, statement):
    """A reporter can state a fact and separately ask a question."""
    if (
        not row.get("speaker")
        or QUESTION.match(row["speaker"])
        or len(excerpt) < 6
        or DANGER.search(statement)
    ):
        return False
    source = roles.norm(row["text"])
    prior = source.find("?")
    if prior < 0:
        return False
    sentence = next(
        (s[0] for s in re.finditer("[^。!?]*。", source[:prior]) if excerpt in s[0]), None
    )
    if (
        not sentence
        or LIMIT.search(sentence)
        or DISPUTE.search(sentence)
        or INTENT.search(sentence)
        or claim_sequence.COUNT.search(sentence)
    ):
        return False
    units = [s.strip(";。") for s in claim_sequence.SPLIT.findall(statement) if excerpt in s]
    if len(units) != 1 or units[0].startswith(excerpt) and len(units[0]) == len(excerpt):
        return False
    # The subject too must be supported before the question begins.
    x = assertion_paths.words(units[0])
    return (
        len(x) >= len(excerpt) + 3
        and support_alignment.subsequence(
            x, support_alignment.index(assertion_paths.words(sentence))
        )
        == 1.0
    )


def agenda(local, refs, text, position, excerpt):
    """An answered agenda can refer to the subject of a question, not its presupposition."""
    if not 4 <= len(refs) <= 5 or len(excerpt) < 5 or not TOPIC.match(text):
        return False
    if any(v in text for v in ("双方", "每家", "其他", "所有", "各方", "负责落实", "负责实施")):
        return False
    if (
        DANGER.search(re.sub(r"20\d\d年", "", text))
        or PREFIX.search(text)
        or text.count("负责") > 1
    ):
        return False
    # Keep dates only when they can be read back from an actual answer.
    parts = [s for s in re.split("[,;。]", text) if s]
    if (
        not 3 <= len(parts) <= 6
        or excerpt not in parts[0]
        or any(not REPORT.match(p) for p in parts[1:])
    ):
        return False
    if position + 1 >= len(local):
        return False
    prompt, reply = local[position : position + 2]
    if not re.search("何|怎样|什么|哪些|怎么|请介绍", prompt["text"]) or re.search(
        "是否|有无|会不会|愿意|能否|如果|假如", prompt["text"]
    ):
        return False
    answers = proposition.cited_rows(local, refs)
    if not (
        reply in answers
        and len(answers) >= 2
        and byline_check.answer(reply)
        and reply.get("speaker")
        and prompt.get("speaker") != reply["speaker"]
    ):
        return False
    if (
        not roles.norm(reply["text"]).startswith(text[:2])
        or len(reply["text"]) < 35
        or LIMIT.search(reply["text"])
        or DISPUTE.search(reply["text"])
        or not (
            claim_sequence.features(excerpt) & claim_sequence.features(roles.norm(reply["text"]))
        )
    ):
        return False
    if not re.search("将|采取|通过|推进|提升|提高|安排|加大|加强|持续|计划", reply["text"]):
        return False
    if not all(any(v in a["text"] for a in answers) for v in re.findall("20\\d\\d年", text)):
        return False
    # Require multiple real exchanges. A string of questions with one
    # answer cannot establish a multi-topic report.
    pairs = 0
    for i, row in enumerate(local[:-1]):
        if row["id"] in refs and proposition.is_question(row) and local[i + 1] in answers:
            pairs += 1
    if pairs < 2:
        return False
    for part in parts[1:]:
        content = REPORT.sub("", part, count=1)
        if len(content) < 4 or DISPUTE.search(content):
            return False
        # A year is a constraint, never a substitute for a topic. One
        # answer must support the topic with that year still attached.
        words = claim_sequence.features(re.sub(r"20\d\d年", "", content))
        years = set(re.findall(r"20\d\d年", content))
        if not any(
            set(re.findall(r"20\d\d年", a["text"])) >= years
            and len(words & claim_sequence.features(roles.norm(a["text"]))) >= (1 if years else 2)
            for a in answers
        ):
            return False
    return True


def misidentified(row, point, answers, text):
    """If the unquoted match is solely the speaker label, verify the actual body."""
    if len(answers) != 1 or not LABEL.match(text):
        return False
    speaker = roles.norm(answers[0].get("speaker") or "")
    if not speaker or not text.startswith(speaker) or DANGER.search(text):
        return False
    found = roles.norm(row["text"][point["start"] : point["end"]])
    if not found or found not in speaker or len(found) < 2:
        return False
    statement = LABEL.sub("", text, count=1).lstrip(":,")
    original = roles.norm(answers[0]["text"])
    if PREFIX.search(statement) or INTENT.search(statement) or LIMIT.search(original):
        return False
    coverage = support_alignment.subsequence(
        assertion_paths.words(statement), support_alignment.index(assertion_paths.words(original))
    )
    # A matching alias cannot prove a newly introduced organization.
    return (
        coverage >= 0.84
        and len(statement) >= 14
        and statement[:5] in original
        and not DISPUTE.search(original)
    )


def reconsider(local, refs, text, existing):
    if not predicate_review.bounded(local, refs, text):
        return None
    code, fields = existing
    evidence = fields.get("review_evidence", [])
    if (
        fields["route"]["action"] != "withhold"
        or fields["route"]["mode"] != "auto"
        or code not in ("exchange_position", "exchange_credit")
        or len(evidence) != 1
        or len(text) > 235
        or LIMIT.search(text)
        or DISPUTE.search(text)
    ):
        return None
    p = evidence[0]
    place = next((i for i, r in enumerate(local) if r["id"] == p["ref"]), None)
    if place is None:
        return None
    row = local[place]
    claimed = roles.norm(text)
    excerpt = roles.norm(row["text"][p["start"] : p["end"]])
    if not excerpt:
        return None
    if code == "exchange_credit":
        answers = proposition.cited_rows(local, refs)
        if p["cited"] or not misidentified(row, p, answers, claimed):
            return None
        detail = "未引用的片段只重合了发言标签。请核对这位发言人的原话和实际观点。"
    elif p["kind"] != "question" or not p["cited"] or row["id"] not in refs:
        return None
    elif declaration(row, excerpt, claimed):
        detail = "同一段先陈述，再提问。请区分问句前的表述和后面的提问，不代表与会者共同确认。"
    elif agenda(local, refs, claimed, place, excerpt):
        detail = "提问能定位议题，紧接的答复说明了做法。请核对是介绍工作还是正式分派。"
    else:
        return None
    data = predicate_review.extract(local, refs, text)
    if not data or not strong(data.values):
        return None
    return code, {**fields, "route": {**fields["route"], "action": "remind", "detail": detail}}
