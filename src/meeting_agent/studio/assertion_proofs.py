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


# Distinguish an answer that independently states an effect from an
# ambiguous match in an adjacent question. Require a directional predicate
# inside the quoted clause, not merely the presence of its two arguments.
RESULT = re.compile("促进|推动|加强|强化|带动|提升|提高|增强|改善|降低|减少|削减")
DOWN = {"降低", "减少", "削减"}
LIMIT = re.compile(
    "可能|据说|尚|不(?!断)|未(?!来)|否|如有|假设|若|希望|目标|预计|打算|因为|或许|反而|但|却|其实|之后|例外|只要|不得|仅|[?;]"
)
CHANGES = re.compile(
    "新设|取得|接手|转让|负责|希望|确认|承诺|改变|完成|拟|批准|发布|已经|因而|导致|通过|旨在|最终|必须|结果"
)
CUT = re.compile("[,;。!?]")
ABSTRACT_NOUN = re.compile("领域|行业|方面|有关|相关|的")


def shorter(label):
    return ABSTRACT_NOUN.sub("", label)


def stated_effect(items, text, proof):
    if (
        len(proof) != 2
        or not any(not p["cited"] and p["kind"] == "cause" for p in proof)
        or not any(p["cited"] and p["kind"] == "effect" for p in proof)
        or not items
        or any(proposition.is_question(t) for t in items)
    ):
        return None
    claim = proposition.plain(text)
    if LIMIT.search(claim) or re.search(r"[a-z0-9%]", claim):
        return None
    pieces = [s for s in CUT.split(claim) if s]
    if not pieces:
        return None
    first, *rest = pieces
    verbs = list(RESULT.finditer(first))
    if len(verbs) != 1:
        return None
    verb = verbs[0]
    lhs, rhs = first[: verb.start()], first[verb.end() :].removeprefix("了")
    subject, object_ = shorter(lhs), rhs.replace("的", "")
    if (
        not 4 <= len(subject) <= 24
        or not 4 <= len(object_) <= 24
        or any(roles.SUBJECT.search(shorter(s)) for s in (subject, object_))
        or CHANGES.search(first)
    ):
        return None
    end = next(p for p in proof if p["kind"] == "effect")
    source = next((v for v in items if v["id"] == end["ref"]), None)
    if source is None:
        return None
    # Context is not part of this loop. The full predicate and both
    # endpoints must be recoverable from this one cited sentence.
    for m in proposition.SEGMENT.finditer(source["text"]):
        if not m.start() <= end["start"] < end["end"] <= m.end():
            continue
        sentence = roles.norm(m[0])
        if len(sentence) > 180 or LIMIT.search(sentence) or proposition.SUSPEND.search(sentence):
            continue
        head = sentence.split(",")[0]
        if not shorter(head).startswith(subject) or roles.SUBJECT.search(shorter(head)):
            continue
        if not (EFFECT.search(head) or RESULT.search(head)):
            continue
        phrase = proposition.plain(source["text"][end["start"] : end["end"]])
        if len(phrase) < 3 or phrase not in object_:
            continue
        tail = roles.norm(source["text"][m.start() : end["end"]]).split(",")[-1]
        predicate = RESULT.match(re.sub("^(?:同时|也|还|进一步|并|从而|有力|有效)+", "", tail))
        if not predicate or (predicate[0] in DOWN) != (verb[0] in DOWN):
            continue
        if (
            roles.SUBJECT.search(shorter(tail))
            or not tail.replace("的", "").endswith(object_)
            or re.search("但是|可能|项目|改为|转为|[和及与]", tail)
        ):
            continue
        if any((v[0] in DOWN) != (verb[0] in DOWN) for v in RESULT.finditer(sentence)):
            continue
        # Suppress the override when other clauses introduce a fresh
        # allegation, actor, attribution or an unsupported action.
        pool = [roles.norm(v["text"]) for v in items]
        all_words = set("".join(pool))
        if any(
            CHANGES.search(seg)
            or len([x for x in seg if x not in all_words]) > 2
            or roles.SPEECH.search(seg)
            or RESULT.search(seg)
            or not any(seg[i : i + 4] in v for v in pool for i in range(len(seg) - 3))
            or any(word not in " ".join(pool) for word in roles.SUBJECT.findall(seg))
            for seg in rest
        ):
            continue
        return proposition.Support(source["id"], m.start(), m.end())
    return None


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
    proof = fields.get("review_evidence", [])
    return (
        proposition.corroborate(existing, quoted, text)
        or reason(quoted, text, proof)
        or stated_effect(quoted, text, proof)
    )
