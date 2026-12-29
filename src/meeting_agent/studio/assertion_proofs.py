"""Narrow, source-location proofs for ambiguous joins and short direct answers."""

import re
from difflib import SequenceMatcher

from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition

# A reference to an *unquoted* question can disambiguate a topic. It can
# never contribute part of an answer or authorize a new obligation.
TOPIC = re.compile(
    r"(.{2,21}?)(?:是由|由|是)?(?:哪一?个|谁|哪家|哪位|哪个部门)(?:负责|承担|处理|联系|执行|办理|做)?[?？]"
)
REPORT = re.compile(r"^(?:指出|表示|说明|说|回复|回答|答复|提到)[:, ]*")
UNCLEAR = re.compile(
    "如有|是否|如果|能否|还需|尚待|尚未|可能|似乎|也许|或者|分别|并非|能不能|但|除了|假设|也可以|预计|不确定|更正|建议|希望|只有|不代表|[;?]"
)
# One-to-one traditional variants in labels and answers. Do not fold
# participant names or use offsets after this normalization.
TERMS = str.maketrans(
    "衛傳達詢聯絡擔處負責關組織署辦備務識產業機構", "卫传达询联络担处负责关组织署办备务识产业机构"
)
OWNER = re.compile(r"(?:是由|是)([a-z0-9一-鿿]{2,14})")
RELATION = re.compile(r"因为|由于|主要因|主要系|因(?!素|果)|源于|归因于|是因")
JOIN = re.compile(r"(?:的)?(?:主要是|主因是|主要系|(?:主要)?(?:原因是|因为|由于|源于|归因于|是因))")
EFFECT = re.compile(r"增长|增加|下降|缩减|提升|减少|扩张|下滑|改善|亏损|波动|变化|回落")
ADDED = re.compile(
    "会|将|应|已|不|从而|导致|旨在|为此|但|因|促进|否则|改为|使|及|相关|通过|主要|负责|必须|承诺|[0-9a-z%]"
)


def reply(local, refs, text):
    if len(refs) != 1:
        return None
    index = next((i for i, t in enumerate(local) if t["id"] == refs[0]), None)
    if not index:
        return None
    answer = local[index]
    question = local[index - 1]
    if not (
        proposition.is_question(question)
        and not proposition.is_question(answer)
        and question.get("part") == answer.get("part")
        and question.get("speaker") != answer.get("speaker")
    ):
        return None
    q = roles.norm(question["text"]).strip().translate(TERMS)
    a = proposition.plain(answer["text"]).translate(TERMS)
    name = proposition.plain(answer.get("speaker") or "")
    raw = proposition.plain(text)
    match = TOPIC.fullmatch(q)
    if not (
        name
        and match
        and OWNER.fullmatch(a)
        and raw.startswith(name)
        and not UNCLEAR.search(a + match[1])
        and re.fullmatch("[a-z0-9一-鿿]+", match[1])
    ):
        return None
    claim = raw[len(name) :]
    lead = REPORT.match(claim)
    if not lead or claim[lead.end() :].translate(TERMS) != match[1] + a:
        return None
    # Decline ambiguous or competing answers from adjacent participants.
    if any(t["id"] != refs[0] and OWNER.fullmatch(proposition.plain(t["text"])) for t in local):
        return None
    return proposition.Support(answer["id"], 0, len(answer["text"]))


def reason(cited, text, proof):
    """Certify both operands and the direction of a compressed explanation.

    'Change X was primarily Y' can be reported as 'change X because of Y'.
    Treat extra authorship, another relation or missing modality as material.
    """
    if (
        len(cited) != 1
        or len(proof) != 2
        or not all(t["cited"] for t in proof)
        or {t["kind"] for t in proof} != {"cause", "effect"}
    ):
        return None
    source = cited[0]
    if proposition.is_question(source) or {p["ref"] for p in proof} != {source["id"]}:
        return None
    effect, cause = sorted(proof, key=lambda p: p["start"])
    if effect["kind"] != "effect" or cause["start"] <= effect["end"]:
        return None

    def f(v):
        return proposition.plain(v).strip(" ,")

    left = f(source["text"][effect["start"] : effect["end"]])
    right = f(source["text"][cause["start"] : cause["end"]])
    middle = f(source["text"][effect["end"] : cause["start"]])
    if not (min(len(left), len(right)) >= 4 and EFFECT.search(left) and JOIN.fullmatch(middle)):
        return None
    line = f(text)
    if (
        f(source["text"][: effect["start"]]).strip("。 ")
        or UNCLEAR.search(left + right)
        or not line.startswith(left)
    ):
        return None
    join = RELATION.match(line, len(left))
    if not join or not line.startswith(right, join.end()):
        return None
    # Remaining material must be an ordered compression, with no new
    # connective, number, authority, qualifier or polarity change.
    tail = line[join.end() + len(right) :]
    baseline = proposition.plain(source["text"][cause["end"] :])
    if tail and (tail[0] not in ",。;" or baseline[:1] not in (",", "。", ";")):
        return None
    if tail:
        if not baseline or len(tail) > 240 or len(baseline) > 400:
            return None
        if re.search(
            "但并非|但不|不是|不代表|否认|仅限|假设|更正|可能|尚未|预计|将|无法|若|条件|除外|错误|举例|反例|不能|尚需",
            baseline + tail,
        ):
            return None
        if not set(re.findall("[一-鿿a-z0-9]", tail)) <= set(baseline):
            return None
        m = SequenceMatcher(a=tail, b=baseline, autojunk=False)
        if sum(s.size for s in m.get_matching_blocks()) < 0.80 * len(tail):
            return None
        for op, i, j, p, q in m.get_opcodes():
            if op == "equal":
                continue
            if (
                len(tail[i:j].strip(" ,。;、")) > 2
                or ADDED.search(tail[i:j])
                or (i < len(tail) and re.search("不|未|否", baseline[p:q]))
            ):
                return None
    return proposition.Support(source["id"], effect["start"], cause["end"])


def corroborate(existing, local, refs, text):
    if not existing:
        return None
    code, fields = existing
    if fields["route"]["action"] != "withhold":
        return None
    if code == "exchange_speaker":
        return reply(local, refs, text)
    if code != "exchange_join":
        return None
    quoted = proposition.cited_rows(local, refs)
    return proposition.corroborate(existing, quoted, text) or reason(
        quoted, text, fields.get("review_evidence", [])
    )
