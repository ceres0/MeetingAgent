"""Local claim checks. Flag evidence gaps; absence of a flag is not entailment."""

import re
import unicodedata

from meeting_agent.studio.assertion_roles import role_issue
from meeting_agent.studio.relations import changed_list, compare_relation

REVIEW_RELATIONS = frozenset({"causal", "attribution", "speech_act"})
REASONS = {
    "route_direction": "请核对数字前的上下限或比较方向。",
    "route_cutoff": "请核对统计截止日期和报告期间。",
    "route_event_year": "请区分事件年份和业绩所属期间。",
    "route_party": "请核对动作发起方和涉及的另一方。",
    "route_object": "请分开核对并列项目所处的阶段。",
    "route_ratio": "请核对百分比所指的基数。",
    "route_intensity": "请核对影响的程度，避免写成绝对判断。",
    "route_completion": "请区分正在推进与已经完成。",
    "route_temporary": "原话把情况限定在某个阶段，改写可能扩大了持续时间。",
    "qualifier_period": "原话只给了大致时段，改述中的具体时长还需要依据。",
    "qualifier_name": "原话中的名称或型号尚未确定，改述可能省略了暂定说明。",
    "measure_basis": "数字相同，但对应的统计口径可能有变。请核对报表归属、扣除项或现金流类别。",
    "measure_metric": "数字在原话中属于另一项指标。请核对指标名称。",
    "measure_comparison": "相同数值的对比期间或增减方向不一致。请核对同比、环比及升降方向。",
    "qualifier_plan": "原话谈到计划或目标，改述可能把它写成了现有业务或身份。",
    "qualifier_forecast": "请核对时间和把握程度，原话中的预期或可能性在改述中可能丢失。",
    "qualifier_capacity": "原话描述的是能力或潜在效果，改述可能把它写成了实际成果。",
    "qualifier_bound": "请核对数字附近的限定，估计值、上限或下限不一定是实际值。",
    "organization": "原话涉及下属机构或子公司，请核对是否把它的情况写到了上级机构名下。",
    "judgment": "原话提及影响，尚不能确认方向或严重程度。",
    "degree": "引文和改写对程度的限定不同，请核对原意。",
    "addressee": "原话开头是在称呼对方，不能据此将后面的观点归给被称呼的人。",
    "collective": "引文是个别发言，未找到可以代表会议或各方表态的依据。",
    "time_role": "引文描述多久以前发生，改述却把时长写成比计划提前的时间。",
    "question": "最相关的原话是一句提问，尚不能证明这项结论。",
    "polarity": "这项说法与引文的肯定或否定方向可能相反。",
    "state": "原话中的完成状态与这项说法不一致。",
    "modality": "原话保留了建议、疑问或不确定性，尚不能据此确认决定。",
    "condition": "引文带有前提，这项说法可能漏掉了条件。",
    "actor": "该事项在引文中的责任方与这项说法不一致。",
    "revision": "同一事项有不同说法，请核对先后和最新口径。",
    "causal": "引文同时提到多件事，但没有明确说明它们是因果关系。",
    "commitment": "原话只表达意向、请求或考虑，改述可能将其写成确定安排。",
    "scope": "改述扩大了适用范围，或把有限制的说法改成了绝对判断。",
    "speech_act": "引文描述的是已有说明或结果，改述可能改变了请求与回应的方向。",
    "list_binding": "相同的几项内容在引文中属于另一组，请核对标题和清单。",
    "binding": "引文中说明的依赖对象与改述不同，请核对具体关系。",
    "attribution": "这是个人判断，改述可能省略了意见的归属。",
    "publication": "改述中新增了发布或告知的动作，原话未必承诺对外公布。",
    "weak_support": "本地语义模型未找到充分支持，请核对是否补入了原话以外的信息。",
    "contradiction": "本地语义模型提示说法与引文可能矛盾，请核对原话。",
}
# Fold a small set of equivalent forms only for comparison. Never edit the quote.
_FOLD = str.maketrans(
    "會應該過議決經還沒辦無贊對發採責擔驗審與須許適畫確據劃則實點開處顧結論暫夠調試為將東務帶課規項關門雖優補機資檢測國時認請諾隨佈兩當內說運準銷轉進續稱給話們於艙覽別號傳產識動級寬響價來座勢裡觀懲階層問著隊員樣後協現評鏈組供聯個題長統種況線總臺堅讓業這標態勞維險選",
    "会应该过议决经还没办无赞对发采责担验审与须许适画确据划则实点开处顾结论暂够调试为将东务带课规项关门虽优补机资检测国时认请诺随布两当内说运准销转进续称给话们于舱览别号传产识动级宽响价来座势里观惩阶层问着队员样后协现评链组供联个题长统种况线总台坚让业这标态劳维险选",
)
_WORD = re.compile(r"[a-z]+|\d+|[一-鿿]+")
_SENT = re.compile(r"(?:[。！？；\n;!?]+|(?<!\d)\.(?:\s+|$))")
_PROPOSE = re.compile(
    r"建议|提议(?!人)|考虑|考慮|打算|计划|希望|(?<!更多)可能|也许|拟议|疑因|疑似|或因|尚在讨论|是否|能否|有待|待定|未决定|尚未确定|要不要|预计|預計|或许|\b(?:propose[sd]?|proposal|suggest\w*|might|may|could|consider\w*|tentative|pending|if possible)\b"
)
_FINAL = re.compile(
    r"决定|决议|确定|确认|拍板|批准|通过|同意|已经|已(?:完成|实施|发布|同意|批准)|正式|最终|最終|已经?执行|\b(?:decided|approved|agreed|adopted|confirmed|resolved|will|completed)\b"
)
_COND = re.compile(
    r"如果|假如|倘若|只要|除非|一旦|前提(?!交|出|及|供|醒|报|货|取|升|名|请)|待[^,。]{1,16}后(?!续)|之後才|之后才|才能|才可以|方可|须先|若(?!干)|\b(?:if|unless|provided that|subject to|conditional on|only after|pending approval)\b"
)
_HEDGE = re.compile(
    r"(?<!更多)可能|或许|疑因|疑似|或因|恐怕|据说|预计|應該|应该|推测|估计|大概|不一定|看起来|看起來|\b(?:likely|probably|possibly|perhaps|might|may)\b"
)
_STATUS = re.compile(
    r"负责|结束|结束了|完成|交付|上线|提交|终止|发布|支持|通过|采纳|执行|解散|离开|采用|成立|\b(?:will|finished|complete|delivered|closed|approved)\b"
)
_NEG = re.compile(
    r"不予|没有|不得|不要|不可|不能|不再|未能|尚未|并非|並非|不(?!仅|只|但|过|管|论|一定|少|同的|同意见)|未(?!来|來)|無|没(?!有)|无(?!论|关)|\b(?:not|never|cannot|no)\b|n't\b"
)
_SPECIAL = (
    ("无法", "能够"),
    ("没有办法", "有办法"),
    ("反对", "支持"),
    ("否决", "通过"),
    ("拒绝", "同意"),
    ("驳回", "批准"),
    ("不批准", "同意"),
    ("不同意", "批准"),
    ("不能", "可以"),
    ("禁止", "允许"),
    ("rejected", "approved"),
    ("opposed", "supported"),
    ("denied", "approved"),
)
_UNDONE = re.compile(
    r"尚未|还没有|还没|未曾|没有完成|没有通过|未完成|未通过|未交付|未批准|没完成|没有收到|pending\b|not yet\b"
)
_DONE = re.compile(
    r"已经|已(?:经|完成|提交|交付|上线|发布|批准|通过|收到|解决|确认|发送)|完成了|通过了|\b(?:done|completed|delivered|approved|finished)\b"
)
_ACTOR = re.compile(
    r"(?:由|交给|请|指定|改由)?(〔成员[A-Z]+〕|[一-鿿]{1,8}|[a-z][\w-]{0,25})\s*(?:来)?(?:负责|承担|跟进|牵头|接手|is responsible for|will own|owns)\s*(.{2,})",
    re.I,
)


def clean(text):
    value = unicodedata.normalize("NFKC", text).casefold().translate(_FOLD).strip()
    value = re.sub(r"不得不(?=[一-鿿]{2})", "必须", value)
    # This self-repair filler precedes a correction, unlike an obligation.
    return re.sub(r"^(?:应该是说|应该说)[, ]*", "", value)


def compact(text):
    return "".join(_WORD.findall(text))


def _features(text):
    result = set()
    for word in _WORD.findall(text):
        if word[0].isascii():
            if len(word) > 2 and word not in {
                "and",
                "are",
                "that",
                "the",
                "for",
                "this",
                "not",
                "with",
                "will",
                "was",
                "has",
                "have",
                "had",
                "been",
                "should",
                "were",
            }:
                result.add(word)
        else:
            result.update(word[i : i + 2] for i in range(len(word) - 1))
    return result


def _overlap(a, b):
    return len(a & b) / max(1, min(len(a), len(b)))


def _actor(value):
    match = _ACTOR.search(value)
    if match:
        return re.split("由|决定|确认|改为|指定|交给|改由", match[1])[-1], _features(match[2])
    return None


def _flipped(a, b):
    """Match the governed words, not an unrelated 'no' anywhere in the citation."""
    for negative, positive in _SPECIAL:
        if negative in a and positive in b and positive not in a and negative not in b:
            return True
    # Two negative paraphrases need semantic interpretation, not a second
    # deletion pass ("have not received" and "not yet received").
    if _NEG.search(b):
        return False
    for m in _NEG.finditer(a):
        if a[m.end() :].startswith(("是没有", "是不", "能不", "得不", "可能不")):
            continue
        if (
            m[0] in {"并非", "並非"}
            and a[m.end() : m.end() + 2]
            and "非" + a[m.end() : m.end() + 2] in b
        ):
            continue
        # Also handle near-identical short statements, e.g. cannot -> can.
        plain = a[: m.start()] + a[m.end() :]
        if compact(plain) == compact(b) or (
            m[0].startswith("不") and a[: m.start()] + a[m.start() + 1 :] == b
        ):
            return True
        tail = re.split("[,。；;:、]", a[m.end() :].strip(), maxsplit=1)[0]
        if m[0] in {"不能", "不可"}:
            tail = a[m.start() + 1 :].strip()
        if m[0].isascii():
            words = re.findall("[a-z]+", tail)
            verb = next(
                (v for v in words if v not in {"been", "be", "yet", "being", "going", "to"}), None
            )
            if verb and len(verb) > 2 and re.search(r"\b" + re.escape(verb) + r"\b", b):
                return True
        elif len(tail) >= 2 and (
            tail[: min(4, len(tail))] in b
            or (len(tail) > 3 and tail[:2] in b and len(_features(tail) & _features(b)) >= 2)
        ):
            return True
    return False


_CAUSE_ADDED = re.compile(
    r"因为|(?:是|归|主|原)因(?:为|在于)?|由于|由於|归因于|歸因於|源于|源於|导致|導致|造成|致使|因而|从而|因此|因其|以致|\b(?:because|due to|caused by|as a result|therefore)\b"
)
_CAUSE_CUE = re.compile(
    r"因此|以至于|以致|从而|所以|因|缘故|緣故|造成|引起|导致|導致|所以|使得|源于|源於|缘于|緣於|才会|才會|为此|為此|致使|\b(?:since|because|led to|hence|thus|result|caus\w*|due to)\b"
)
_INTENT = re.compile(
    r"(?:有意|计划|规划|建议|倾向|擬議|打算|拟于|考虑|考慮|希望|争取|爭取|可能|预期|預期|预计|預計|或许|也许|有望|拟定|想要|待定|待确认|\b(?:propos\w+|intend\w*|planning|plan to|considering|might|could|may)\b)"
)
_PLEDGE = re.compile(
    r"将(?!来|近|要?考虑|会考虑)|(?:未来|我们|团队|会后|之后|明年|一定)会(?!考虑)|承诺|确保|必须|务必|需承诺|\b(?:will|confirmed|agreed|must|committed)\b"
)
_LIMITED = re.compile(
    r"部分|少数|大部分|多數|多数|有些|有的|一些|个别|個別|特定|某些|\b(?:some|most|several|subset)\b"
)
_ALL = re.compile(
    r"全部|一律|所有|全体|全體|一概|无一例外|无条件|均已|均为|\b(?:everyone|all|every|each)\b"
)
_QUALIFIED = re.compile(
    r"不(?:能|得|可)(?:随意|任意|随便|隨意|隨便|轻易|輕易|直接|擅自|自行|一概|简单|完全|一律|一味)"
)
_ABSOLUTE = re.compile(r"(?:严禁|禁止|不可|不能|不得|绝不|一律不|不允许|不准)")
_REPORT = re.compile(r"报告|報告|说明|說明|函送|檢送|报送|紀錄|记录|决议|回覆|回应")
_ASKED = re.compile(r"函请(?!查照|参阅|审阅|审议|阅悉)|要求|指示|申请|请求|提请|下令|敦促")


def _relation_change(source, claim, left, right, *, direct=False):
    """Only raise a review signal on explicit new relations between shared details."""
    shared = left & right
    if len(shared) < 2 or (_overlap(left, right) < 0.25 and len(shared) < 4):
        return None
    if issue := role_issue(source, claim):
        return issue
    if re.search(
        "将.{0,6}(?:公布|公开|发布|通报|通知)|已(?:经)?(?:公布|公开|通报|通知)", claim
    ) and not re.search(
        "公布|公开|发布|通报|通知|披露|揭露|公告|刊登|说明|列出|对外|发布会", source
    ):
        return "publication"
    if issue := compare_relation(source, claim, direct=direct):
        return issue
    if _QUALIFIED.search(source) and not _QUALIFIED.search(claim) and _ABSOLUTE.search(claim):
        return "scope"
    if (
        _LIMITED.search(source)
        and _ALL.search(claim)
        and not _ALL.search(source)
        and not _LIMITED.search(claim)
    ):
        return "scope"
    if (
        _INTENT.search(source)
        and not _INTENT.search(claim)
        and _PLEDGE.search(claim)
        and not _HEDGE.search(claim)
    ):
        clauses = re.split("[,、]", source)
        if any(
            _PLEDGE.search(s) and not _INTENT.search(s) and (_features(s) & shared) for s in clauses
        ):
            return None
        for piece in clauses:
            match = _INTENT.search(piece)
            if match and (_features(piece[match.end() :]) & shared):
                return "commitment"
    if not direct and _REPORT.search(source) and not _ASKED.search(source) and _ASKED.search(claim):
        return "speech_act"
    return None


def _new_cause(part, sentences):
    """Both sides of an inserted connector must have lexical anchors."""
    if not (cause := _CAUSE_ADDED.search(part)) or _HEDGE.search(
        part[max(0, cause.start() - 5) : cause.end()]
    ):
        return False
    if any(_CAUSE_CUE.search(s) or _CAUSE_ADDED.search(s) for s, _, _ in sentences):
        return False
    terms = set().union(*(words for _, _, words in sentences))
    a, b = part[: cause.start()], part[cause.end() :]
    if not a.strip():
        b, _, a = b.partition(",")
    return bool(_features(a) & terms and _features(b) & terms)


def _same_pending_actions(source, claim):
    """All pending predicates must survive, not just one nearby negation."""
    normalized = re.sub(r"还没有|尚未|没有|还没", "未", source)
    target = re.sub(r"还没有|尚未|没有|还没", "未", claim)
    predicates = re.findall(r"未(?!来)([一-鿿]{0,2})", normalized)
    return bool(predicates) and all(len(v) == 2 and "未" + v in target for v in predicates)


def _weaker_clause_unrelated(parts, claim, shared):
    """A local assertion may precede an unrelated caveat in a later clause."""
    if len(parts) < 2 or len(shared) < 3 or _FINAL.search(claim):
        return False
    first = parts[0]
    if _PROPOSE.search(first) or _COND.search(first) or _HEDGE.search(first):
        return False
    # The first clause must cover both ends of the statement and almost all
    # its words. A second clause qualifying the same event still matters.
    if "," in claim or len(claim) < 7 or _NEG.search(first) or _NEG.search(claim):
        return False
    terms = _features(claim)
    if (
        claim[:3] not in first
        or claim[-2:] not in first
        or len(terms & _features(first)) < 0.75 * len(terms)
    ):
        return False
    return not any(_PROPOSE.search(p) and len(terms & _features(p)) > 1 for p in parts[1:])


def _compare(source, claim, *, decision=False, direct=False):
    # 'approved' can occur verbatim inside 'not approved'. Only trust a complete sentence.
    if compact(source) == compact(claim):
        if decision and _PROPOSE.search(source) and not _FINAL.search(source):
            return "modality"
        return None
    # In a compound sentence other clauses may contain the same modal or a
    # second negation. Count changes locally at the shared predicate.
    src_parts = [s.strip() for s in re.split("[,；;]", source) if s.strip()]
    claim_parts = [s.strip() for s in re.split("[,；;]", claim) if s.strip()]
    if len(src_parts) == len(claim_parts) > 1:
        delta = [(a, b) for a, b in zip(src_parts, claim_parts, strict=True) if a != b]
        if delta and len(delta) < len(src_parts):
            for a, b in delta:
                if reason := _compare(a, b, decision=decision, direct=direct):
                    return reason
    left = _features(source)
    right = _features(claim)
    shared = left & right
    if change := _relation_change(source, claim, left, right, direct=direct):
        return change
    actors = _actor(source), _actor(claim)
    if all(actors):
        (a, first), (b, second) = actors
        if (
            a
            and b
            and a not in b
            and b not in a
            and a not in claim
            and b not in source
            and first & second
            and _overlap(first, second) >= 0.6
        ):
            return "actor"
    if not shared:
        return None
    if not re.search(r"暂缓|暂停|推迟|延期|搁置|延后|defer|postpone", claim):
        pause = re.search(r"暂缓|暂停|推迟|延期|搁置|延后|defer(?:red)? |postpone(?:d)? ", source)
        if (
            pause
            and compact(source[pause.end() :])
            and compact(source[pause.end() :]) in compact(claim)
        ):
            return "state"

    # A conditional can move from "如果遇到 X" to "遇到 X 时".
    # Preserve every premise, including product codes, not just the word 时.
    premises = re.findall(r"(?:如果|假如|倘若)(?:是)?([^,。]{3,45}?)(?:的话)?[,。]", source)
    preserved = bool(premises) and all(compact(v) + "时" in compact(claim) for v in premises)
    missing_condition = not preserved and _COND.search(source) and not _COND.search(claim)
    if missing_condition and _DONE.search(claim):
        if len(shared) >= 2 or (_overlap(left, right) >= 1 / 3 and len(right) <= 3):
            return "condition"
    # Permission to start a review is not its outcome. Require anchors
    # on both sides of the gate, even if the reformulation is very short.
    if missing_condition and _FINAL.search(claim) and not _HEDGE.search(claim):
        for piece in src_parts:
            ends = re.split(r"才能|才可以|方可", piece, maxsplit=1)
            if len(ends) == 2 and all(_features(x) & shared for x in ends):
                return "condition"
    if _overlap(left, right) < 0.38 and len(shared) < 4:
        return None
    # Short paraphrases may replace much of the original vocabulary. Check
    # the relation rather than requiring a near-literal predicate match.
    if len(shared) >= 3 and _overlap(left, right) >= 0.3:
        if missing_condition and _STATUS.search(claim):
            return "condition"
        if (
            _HEDGE.search(source)
            and not _HEDGE.search(claim)
            and not ("应该" in source and re.search(r"(?:^|,)应(?!用|对|急|该|收|聘|答|有)", claim))
            and ((_NEG.search(source) and _NEG.search(claim)) or _STATUS.search(claim))
            and not _PROPOSE.search(claim)
        ):
            return "modality"
    if len(src_parts) > 1 and len(claim_parts) == 1 and not preserved:
        related = sorted(src_parts, key=lambda s: len(right & _features(s)), reverse=True)
        primary = related[0]
        # A negation, condition or promise in a different clause is not a
        # qualifier on an independent, literal substatement.
        if compact(primary) == compact(claim) and not _COND.search(source) and not decision:
            return None
        if compact(primary) != compact(claim) and len(right & _features(primary)) >= 2:
            result = _compare(primary, claim, decision=decision, direct=direct)
            if result in {"actor", "polarity", "state"}:
                return result
    if missing_condition and (
        compact(claim) in compact(source) or _overlap(left, right) >= 0.6 or _FINAL.search(claim)
    ):
        return "condition"
    if (
        bool(_UNDONE.search(source)) != bool(_UNDONE.search(claim))
        and not _same_pending_actions(source, claim)
        and (_DONE.search(claim) or _DONE.search(source))
        and len(shared) >= 2
    ):
        return "state"
    if (bool(_NEG.search(source)) != bool(_NEG.search(claim))) or any(
        x in source or x in claim for x, _ in _SPECIAL
    ):
        if _flipped(source, claim) or _flipped(claim, source):
            return "polarity"
    if (
        _PROPOSE.search(source)
        and len(_PROPOSE.findall(source)) > len(_PROPOSE.findall(claim))
        and (decision or not _weaker_clause_unrelated(src_parts, claim, shared))
        and (
            decision
            or _FINAL.search(claim)
            or compact(claim) in compact(source)
            or (_overlap(left, right) >= 0.8 and re.search("可能|预计|也许|或许", source))
        )
    ):
        return "modality"
    return None


def _sentences(text):
    """Keep the original question boundary even when punctuation normalizes."""
    pos = 0
    text = clean(text)
    for m in _SENT.finditer(text):
        if piece := text[pos : m.start()].strip():
            yield piece, "?" in m[0]
        pos = m.end()
    if piece := text[pos:].strip():
        yield piece, False


_DESCRIBES_QUESTION = re.compile(
    r"提问|询问|问到|问及|问的是|问起|想知道|待确认|待核实|有待|尚未确定|有人问|\b(?:asks?|asked|whether|question(?:ed|ing|s)?)\b"
)


def meaning_issue(claim, sources, *, decision=False, direct=False):
    """Compare each assertion with a relevant, declarative premise if available."""
    sentences = [(s, q, _features(s)) for text in sources for s, q in _sentences(text)]
    review_cause = False
    for part, question in _sentences(claim):
        tokens = _features(part)
        if not sentences or not tokens:
            continue
        if not question and changed_list(sentences, part):
            return "list_binding"
        if not direct and not question and _new_cause(part, sentences):
            review_cause = True
        ranked = sorted(
            ((len(tokens & terms), i, s, asking) for i, (s, asking, terms) in enumerate(sentences)),
            reverse=True,
        )
        best = ranked[0][0]
        if not best:
            continue
        peers = [(s, asking) for count, _, s, asking in ranked if count >= max(1, best * 0.8)]
        if decision or not (question or _DESCRIBES_QUESTION.search(part)):
            declarative = [s for s, asking in peers if not asking]
            if not declarative:
                # In long, multi-speaker summaries a single shared topic word
                # can rank a question ahead of a paraphrased answer. Require
                # high overlap for that path or leave it to other checks.
                if (
                    all(asking for _, asking, _ in sentences)
                    or any(compact(part) and compact(part) in compact(s) for s, _ in peers)
                    or (best >= 2 and best / len(tokens) >= 0.65)
                ):
                    return "question"
                declarative = [s for count, _, s, asking in ranked if not asking and count >= 2]
                if not declarative:
                    continue
            options = declarative
        else:
            options = [s for s, _ in peers]
        compared = [_compare(s, part, decision=decision, direct=direct) for s in options[:6]]
        if compared[0]:
            return compared[0]
        if "commitment" in compared[1:] and not any(
            _DONE.search(candidate) or "实现" in candidate for candidate in options
        ):
            return "commitment"
        if any(x in {"polarity", "state", "actor"} for x in compared[1:]):
            return "revision"
    return "causal" if review_cause else None


_REVISION = re.compile(
    r"(?:更正|纠正|修正|撤回|改为|取消此前|前面说错|最终决定|以此为准|更改|改成|correction|instead|retract|supersede)",
    re.I,
)


def corrected_later(claim, turns, after):
    """Short local look-ahead. Only an explicit correction can add review context."""
    tokens = _features(clean(claim))
    if len(tokens) < 2:
        return None
    for t in turns[after + 1 : after + 13]:
        text = clean(t["text"])
        if not _REVISION.search(text) or len(tokens & _features(text)) < 2:
            continue
        issue = meaning_issue(claim, [text])
        if issue in {"actor", "state", "polarity"}:
            return t["id"]
    return None
