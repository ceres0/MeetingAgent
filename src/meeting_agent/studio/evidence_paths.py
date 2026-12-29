"""Compare the provenance of the individual propositions in a cited answer.

The graph lives only for the current claim. Nodes are grounded in exact
offsets, and no character content or participant ID is used as a model feature.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import exchange_check as checks
from meeting_agent.studio.turn_alignment import GENERIC, folded, shingles, surface

MORE = str.maketrans(
    "剛較邊灣並討證難塊醫幾簽聽碼談張參書舉錄滿災習馬頭極稅繼獎慮濟約紙譯軟盃強氣興療臨環賣亞輸記紹絡壓積貼絕謂藥獨緯駐紅礎領雙擇庫陣曉養監遊獻讀載夢啟歡訓輕禮憑轉趕貫頻寬違補筆繪曆穩採賺餘舊捲滅熱態審歷葉話節盡沖鄉爾樓顯債勢韓圍億燈組夾軍榮視彈欄齊獲鈕濃賴註貢",
    "刚较边湾并讨证难块医几签听码谈张参书举录满灾习马头极税继奖虑济约纸译软杯强气兴疗临环卖亚输记绍络压积贴绝谓药独纬驻红础领双择库阵晓养监游献读载梦启欢训轻礼凭转赶贯频宽违补笔绘历稳采赚余旧卷灭热态审历叶话节尽冲乡尔楼显债势韩围亿灯组夹军荣视弹栏齐获钮浓赖注贡",
)

# Also capture relations expressed without an explicit "because". They are
# candidates, not evidence of a mistake. Separate question and answer frames.
LINK = re.compile(
    r"主要(?:系|受|是由于)|受益于|得益于|归因于|取决于|源自|源于|因为|由于|依赖于|因(?![此素果为应缘])|"
    r"使得|导致|(?<!制)造成|从而|带动|促使|有助于|有利于|以便|因而|进而|促进|因此|所以|以(?=确[保定]|避免|解决|提[升高]|加强|实现|应对|扩大|降低)|推动|有赖|引发|带来|驱动|才能|则由|以致|基于|保证|确保|建立在|支撑|显示出|表明"
)
BACKWARD = re.compile("主要|得益|受益|归因|取决|源|因为|由于|依赖|因$|有赖|基于|建立在")
DIRECT = re.compile(
    r"得益|受益|源|致|因|促使|造成|进而|因此|所以|引发|从而|取决|才|驱动|主要|基于|则由|建立在|确保"
)
RELATION = re.compile(
    r"因[素果]|导致|造成|所致|随着|原因|驱动|影响|得益|引发|取决|受益|从而|带动|有利|推[动進进]|通过|为了|助于|借助|依据|使得|带来|提升|提高|依靠|依托|促进|用于|采用|希望|有助|促使|以便|因为|由于|所以|因此|以[提减降确应]|如[果若]|才[能会]|之所以|受.{1,15}影响"
)
INTENT = re.compile(
    r"希望|考虑|打算|设想|可能|预计|愿意|假如|有望|若(?!干)|如果|计划|要求|拟|必须|建议"
)
ASK = re.compile(r"[?？]|请问|提问方|想请教|会不会|有没有|你们会|如何|是否|还有哪些|可以吗")
TELL = re.compile(r"询问|提问|想知道|关注|质疑|讨论|有没有|能否|请问|是否|[?？]")
AGREE = re.compile(r"同意|赞同|认可|支持|批准|确认|一致认为|决定")
CUT = re.compile(r"[,。;!?\n:]")
BOUNDARY = re.compile(r"[。;!?\n]")
CONTENT = re.compile(r"[一-鿿a-z0-9]")
ROLE = re.compile(
    r"(?:(?:^|[ ,!;:。])(?:发言人|成员|参会者)?[a-z甲乙丙丁戊己]|各方|双方|参会者|他们|会议)(?:也|均|已|都|一致|明确|共同|进一步|将|还|则)?(?:称|是|由|确认|同意|认可|赞同|负责|支持|承诺|决定|认为|指出|强调|表示|建议|提出|说明|提到|提及)"
)
# Every explanation can be checked without access to any score.
WHY = {
    "outsider": ("exchange_credit", "这一分句的对应内容主要出现在未引用的发言中，请确认出处。"),
    "misplaced": ("exchange_speaker", "一段话有多项说法，其中一项更像来自另一位发言人。"),
    "proposal": ("exchange_position", "这个细节只出现在提问中，没有找到回应方确认它的依据。"),
    "comparison": (
        "measure_comparison",
        "原话对比两项指标，改述可能将高低差异写成了同一指标随时间变化。",
    ),
    "position": ("exchange_position", "提到此事不代表已经表态，请确认说话人与态度是否相符。"),
    "apart": ("exchange_join", "原因与结果分别对应不同的发言，原文没有明确把两者连起来。"),
    "bridge": ("exchange_join", "两处内容之间的联系缺少直接依据，请核对是否加入了推断。"),
    "premise": ("exchange_condition", "请核对原话中的前提是否在这项结论中保留。"),
}


@dataclass(frozen=True)
class Hint:
    name: str
    evidence: tuple
    certainty: float

    def public(self, mode, action):
        code, detail = WHY[self.name]
        return code, {
            "route": {"action": action, "mode": mode, "check": "exchange", "detail": detail},
            "review_evidence": list(self.evidence),
        }


def strength(match):
    return match.weight if match else 0.0


def fraction(a, b):
    return len(a & b) / max(1, len(a))


def information(phrase):
    return {x for _, x in shingles(surface(phrase)) if x not in GENERIC}


HEDGE = re.compile(r"(?:可能|或许|也许|大概|未必|并非|未能证明)(?:会|是)?$")


def relation_parts(text):
    for n, m in enumerate(LINK.finditer(text)):
        if n >= 15:
            break
        before = BOUNDARY.split(text[: m.start()])[-1].strip(" ,")
        after = BOUNDARY.split(text[m.end() :], maxsplit=1)[0].strip(" ,")
        if not after or (m[0] == "因" and before.endswith(("原", "基", "归", "主", "成"))):
            continue
        backwards = bool(BACKWARD.search(m[0]))
        if backwards and len(before) < 4 and "," in after:
            x, y = after.split(",", 1)
            backwards = False
        elif before:
            x, y = before.split(",")[-1], after.split(",")[0]
            if "," in before and HEDGE.fullmatch(x):
                x = before.rsplit(",", 1)[0].split(",")[-1] + "," + x
            elif not backwards and len(x) < 3 and "," in before:
                x = before.rsplit(",", 1)[0].split(",")[-1]
        else:
            continue
        if min(len(x), len(y)) < 3 or TELL.search(y):
            continue
        yield m[0], x[-50:], y[:46], backwards


def relation_supported(index, lhs, rhs):
    """A claimed edge needs a *shared* local explanation. A connection
    elsewhere in a paragraph must not automatically license this one."""
    for i in sorted(index.cited):
        first = lhs.top({i})
        last = rhs.top({i})
        if (
            not checks.usable(first)
            or not checks.usable(last)
            or first.ratio(lhs.total) < 0.42
            or last.ratio(rhs.total) < 0.42
        ):
            continue
        line = index.turns[i]["text"]
        left, right = sorted((first, last), key=lambda m: m.start)
        if left.end > right.start:
            return True
        between = folded(line[left.end : right.start])
        window = folded(line[max(0, left.start - 10) : min(len(line), right.end + 10)])
        if BOUNDARY.search(between):
            connecting = BOUNDARY.split(between)[-1]
            if re.search(r"^(?:这|亦|且|并|因此|可见|故|为此|从而|其|所以|原因)", connecting):
                return True
            continue
        if RELATION.search(window):
            return True
    return False


CAUSE_RE = re.compile(
    r"导致|造成|得益|受益|归因|因为|由于|因此|所以|从而|促进|相应|使得|带动|提升|提高|有助|有利|随着|缘故|为了|致使|使之|以致|原因|所致|影响|驱动|随之|协助|通过|取决|以便|带来|才[能会]"
)
NEW_CAUSE = re.compile(
    r"导致|促使|造成|源于|归因|得益于|从而|因此|使得|取决于|建立在|受益于|由于|因而|引发|^因$|基于|主要受|主要系|则由"
)
EXAMPLE = re.compile(r"举例|例如|比如|譬如|假设|可能性|是否考虑|有没有考虑|能否考虑|有无计划")
FIRM = re.compile(r"采取|通过|推进|利用|实施|确定|已|采用|提出|明确|包括|运用|执行|认同|完成")
SIDE = re.compile(
    r"(?:[、,，及与和]|以及|同时|再|另|并|还|联合)(?:采用|通过|推进|利用|实施|考虑|运用|进行|加强)?"
)
CONTEXT_ONLY = re.compile(r"对[于於]|关于|围绕|讨论|谈及|提到|涉及")
# If removing the speaker leaves only an unsupported stance, an attribution
# can be wrong even when it does not contain a reusable nominal expression.
VIEW = re.compile(
    r"提议|同意|认可|支持|赞同|强调|表示|批评|反对|否认|确认|决定|要求|承诺|认为|质疑|主张|负责|指出"
)


def attribution(index, claim, sentences, questions, rank, add):
    names = checks.aliases(index)
    if not names:
        return
    pattern = re.compile(
        r"(?<![a-z0-9])("
        + "|".join(map(re.escape, sorted(names, key=lambda s: (-len(s), s))))
        + r")(?:方|则|也|都|已|表示|明确)?("
        + VIEW.pattern
        + r")"
    )
    for n, match in enumerate(pattern.finditer(claim)):
        if n >= 10:
            break
        if match.start() and claim[match.start() - 1] in "由与给向让请和及、对为":
            continue
        who = names[match[1]]
        all_spoken = {j for j, s in enumerate(index.speakers) if who == s}
        chosen = all_spoken & index.cited
        verb = match[2]
        if not chosen:
            if any(who in sentences[j] for j in index.cited):
                continue
            item = rank(claim[match.end() : match.end() + 32]).top(all_spoken)
            ref = item.turn if item else min(all_spoken)
            mark = {
                "ref": index.turns[ref]["id"],
                "start": 0,
                "end": min(40, len(index.turns[ref]["text"])),
                "kind": "context",
                "cited": False,
            }
            if mark["end"]:
                add("unquoted", 1.0, [mark], "position")
            continue
        part = CUT.split(claim[match.end() : match.end() + 64], 1)[0]
        if not part or TELL.search(part) or verb in ("质疑",):
            continue
        supporting = rank(part).top(chosen)
        if chosen <= questions and not any(verb in sentences[j] for j in chosen):
            i = min(chosen)
            mark = {
                "ref": index.turns[i]["id"],
                "start": 0,
                "end": min(48, len(index.turns[i]["text"])),
                "kind": "question",
                "cited": True,
            }
            if mark["end"]:
                add("only_questions", 1.0, [mark], "proposal")
        if len(part) > 5 and not supporting:
            involved = other = None
            best = rank(part).top(set(range(len(sentences))) - all_spoken)
            if best and best.longest >= 3 and best.turn not in questions:
                other = index.mark(best, "voice")
            broad = rank(claim[match.end() : match.end() + 65]).top(chosen)
            if broad:
                involved = index.mark(broad, "anchor")
            if not involved:
                k = min(chosen)
                if len(index.turns[k]["text"]) > 0:
                    involved = {
                        "ref": index.turns[k]["id"],
                        "start": 0,
                        "end": min(46, len(index.turns[k]["text"])),
                        "kind": "anchor",
                        "cited": True,
                    }
            if involved:
                add(
                    "opinion",
                    0.9 if other else 0.55,
                    [other, involved] if other else [involved],
                    "misplaced" if other else "position",
                )


def member_links(index, claim, questions, sentences, rank, add):
    """Test items inside co-ordinated phrases separately, not just each sentence."""
    cited = index.cited
    support = cited - questions
    for part in SIDE.split(claim)[:45]:
        if len(part) < 4 or TELL.search(part) or CONTEXT_ONLY.search(part):
            continue
        r = rank(part)
        answer = r.top(support)
        q = r.top(questions)
        other = r.top(index.context - questions)
        if (
            q
            and q.longest >= 4
            and q.weight > strength(answer) * 2
            and EXAMPLE.search(sentences[q.turn])
            and FIRM.search(claim)
            and not TELL.search(claim)
        ):
            add("option", min(1.0, q.covered / 4), [index.mark(q, "question")], "proposal")
        if not checks.usable(other, 4) or other.ratio(r.total) < 0.72:
            continue
        cited_best = r.top(cited)
        if strength(cited_best) > other.weight * 0.2:
            continue
        if len(information(part)) < 3 or other.longest < len(surface(part).text) * 0.5:
            continue
        if not FIRM.search(claim) and not LINK.search(claim) and not VIEW.search(claim):
            continue
        marks = [index.mark(other, "context")]
        if cited_best:
            marks.append(index.mark(cited_best))
        add("component", min(1.0, other.covered / 5), marks, "outsider")


def key_anchor(r, index):
    base = r.top(index.cited)
    extra = r.top(index.context)
    if base and (not extra or base.weight >= extra.weight * 0.6 or checks.usable(base)):
        return base
    return extra


def adjacent_link(index, left, right, reverse):
    """Check direction, not just presence of a connective in a nearby turn."""
    if not left or not right or abs(left.turn - right.turn) != 1:
        return False
    if {left.turn, right.turn} - index.cited:
        return False
    earlier, later = sorted((left, right), key=lambda m: m.turn)
    first = folded(index.turns[earlier.turn]["text"][earlier.end :]).rstrip("。.;! \n")
    before = folded(index.turns[later.turn]["text"][: later.start]).strip()
    if BOUNDARY.search(first) or BOUNDARY.search(before):
        return False
    later_effect = bool(
        re.match(
            r"^(?:对[,! ]*)?(?:正?因此|所以|因而|从而|这使得|于是|为此|故而|这就导致|受此影响)",
            before,
        )
    )
    later_cause = bool(
        re.match(r"^(?:这)?(?:主要|那)?(?:是?因为|原因(?:是|在于)|由于|得益于|源于)", before)
    )
    direction = (left.turn < right.turn) != reverse
    return later_effect if direction else later_cause


def endorsed_option(index, claim, questions, utterances, add):
    """Contrast the actual option with the affirmative part of the reply.
    A claim can contain words from both the question and the answer."""
    if TELL.search(claim) or not FIRM.search(claim):
        return
    replies = [utterances[j] for j in sorted(index.cited - questions)]
    if not replies or any(
        checks.ENDORSE.search(t[:12]) or re.match(r"^是[的啊,。]", t) for t in replies
    ):
        return
    for j in sorted(questions):
        s = utterances[j]
        for m in list(EXAMPLE.finditer(s))[:4]:
            body = s[m.end() : m.end() + 54].strip("了 :、,")
            for prop in re.split("[,。;?!、]", body)[:4]:
                if not 4 <= len(prop) <= 22 or prop not in claim or any(prop in r for r in replies):
                    continue
                guess = index.rank(prop).top({j})
                if checks.usable(guess, 4):
                    add("option", 1.0, [index.mark(guess, "question")], "proposal")


def local_cause(index, claim, sentences, questions, rank, add):
    # Re-locate each causal pair after removing interrogative sources.
    # A match to a question can anchor a topic but cannot prove causation.
    confirmed = index.cited - questions
    if any(claim in sentences[i] for i in confirmed):
        return
    for word, x, y, reverse in relation_parts(claim):
        if not NEW_CAUSE.search(word) or TELL.search(x) or HEDGE.search(x):
            continue
        first, last = rank(x), rank(y)
        left, right = key_anchor(first, index), key_anchor(last, index)
        if adjacent_link(index, left, right, reverse):
            continue
        if (
            left
            and right
            and left.turn == right.turn
            and min(left.end, right.end) > max(left.start, right.start)
        ):
            continue
        if any(
            n and n.turn in questions and n.longest >= 5 and not checks.usable(r.top(confirmed))
            for r, n in [(first, left), (last, right)]
        ):
            continue
        strong = {v.turn for v in [left, right] if v and v.turn in confirmed}
        if not strong:
            strong = {
                i
                for i in confirmed
                if any(sh in index.windows[i].text for sh in information(x) | information(y))
            }
        extra = max(
            (first.top(confirmed), last.top(confirmed), rank(claim).top(confirmed)), key=strength
        )
        if not extra or not strong:
            continue
        if not any(CAUSE_RE.search(sentences[i]) for i in confirmed):
            if not (word == "因" and (INTENT.search(x) or INTENT.search(y))):
                a, b = (right, left) if reverse else (left, right)
                proof = [
                    index.mark(e, k) for e, k in [(a, "cause"), (b, "effect")] if checks.usable(e)
                ]
                if not proof:
                    proof = [index.mark(extra)]
                add("added", 1.0 if len(proof) == 2 else 0.9, proof, "bridge")
        if not (left and right) or left.turn == right.turn:
            continue
        if not {left.turn, right.turn} <= confirmed or min(left.longest, right.longest) < 3:
            continue
        if min(left.ratio(first.total), right.ratio(last.total)) < 0.6:
            continue
        if relation_supported(index, first, last):
            continue
        a, b = (right, left) if reverse else (left, right)
        proof = [index.mark(a, "cause"), index.mark(b, "effect")]
        # Causal explanations can cross adjacent turns, e.g. a short follow-up
        # preceded by an explicit "why". Ask whether either side points back.
        lo, hi = sorted(strong)
        if hi == lo + 1 and re.match(
            "因[为此]|所以|其原因|这|故|因此|于是|当时|对[,!。]", sentences[hi]
        ):
            continue
        if hi - lo > 1 and any(
            re.search("为什|什[么麼]原因|原因|导致|为何", sentences[i])
            for i in range(lo + 1, hi + 1)
        ):
            continue
        add("unlinked", 1.0, proof, "apart")


# A smaller quantity than another item is not a fall over time. The
# comparison class has to belong to another metric, not last year's value.
RATIO = re.compile(r"增速|增长率|增幅|毛利率|净利率|利用率|占比|合格率|转化率|完成率")
DIRECTION = re.compile(r"放缓|走低|减慢|下降|下滑|回落|降低|加快|加速|上升|上扬|提高|攀升")
HISTORY = re.compile(r"以前|同期|同年|上[期年季月]|之前|从前|往年|环比|同比|去年|以往|过去")
EDGE = re.compile(
    r"[,，。;]\s*(因此|故而|进而|因而|从而|所以|由此导致|这就导致|这使得|故|继而|其结果是)\s*[,，]?"
)
RECIPROCAL = re.compile(
    "原因|为什么|因[此而为]|所以|导致|有利于|引发|得益于|随之|造成|这是|取决|所致|源于|有助于|故而|因此|受.{1,22}影响"
)


def comparison(index, claim, utterances, add):
    if not RATIO.search(claim) or not DIRECTION.search(claim):
        return
    for unit in CUT.split(claim)[:32]:
        trend = re.search(
            r"(?P<metric>"
            + RATIO.pattern
            + r")(?:有所|出现|继续|持续|同比|环比|明显|开始|逐渐|已|仍|略|较快){0,3}(?P<change>"
            + DIRECTION.pattern
            + r")",
            unit,
        )
        if not trend or TELL.search(unit):
            continue
        metric = trend["metric"]
        left = unit[: trend.start()]
        if len(left) < 2:
            continue
        needle = left[-2:] + metric
        for j in sorted(index.cited):
            phrase = utterances[j]
            at = phrase.find(needle)
            if at < 0:
                continue
            clause = CUT.split(phrase[at : at + 48])[0]
            target = re.match(
                re.escape(needle) + r"(?:明显|显著|略|远)?(?:高于|低于|超过|不及|小于|大于)(.+)",
                clause,
            )
            if not target or not RATIO.search(target[1]) or HISTORY.search(target[1]):
                continue
            if any(
                re.search(
                    re.escape(needle) + r".{0,6}(?:" + DIRECTION.pattern + r")", utterances[i]
                )
                for i in index.cited
            ):
                continue
            anchor = index.rank(needle).top({j})
            if anchor:
                add("metric", 1.0, [index.mark(anchor, "contrast")], "comparison")
            return


def separated_copies(index, claim, utterances, add):
    """Look for two intact expressions bound by a new linking word. Preserve
    evidence of a causal follow-up, even when it is in the preceding question."""
    for n, m in enumerate(EDGE.finditer(claim)):
        if n == 8:
            break
        a = BOUNDARY.split(claim[: m.start()])[-1].strip()
        b = BOUNDARY.split(claim[m.end() :], 1)[0].strip()
        if min(len(a), len(b)) < 6 or len(a) + len(b) > 420:
            continue
        # Full-sentence overlap is required. A list of two nominal topics
        # alone is not enough to make the relation certain.
        left = {i for i in index.cited if a in utterances[i]}
        right = {i for i in index.cited if b in utterances[i]}
        if len(left) != 1 or len(right) != 1 or left == right:
            continue
        i = next(iter(left))
        j = next(iter(right))
        if RECIPROCAL.search(a) or RECIPROCAL.search(b) or TELL.search(a + b):
            continue
        if j == i + 1 and re.match(r"因|故|对|那|这|是的|没错|所以|有关系", b):
            continue
        if j > i and any(RECIPROCAL.search(t) for t in utterances[i + 1 : j]):
            continue
        # The normalized sentence may differ in width from the original.
        # Reject only after locating both exact cited passages by word runs.
        x = index.rank(a).top(left)
        y = index.rank(b).top(right)
        if x and y:
            add("pair", 1.0, [index.mark(x, "cause"), index.mark(y, "effect")], "apart")


def features(index, claim, lead, *, exhaustive=False):
    """All features are local, language-level measurements, independent of speaker labels."""
    rank_cache = {}

    def rank(value):
        if value not in rank_cache:
            rank_cache[value] = index.rank(value)
        return rank_cache[value]

    f = {}
    hints = []

    def add(name, amount, marks, kind):
        if amount <= 0 or not marks:
            return
        f[name] = max(f.get(name, 0.0), min(1.0, amount))
        hints.append(Hint(kind, tuple(marks), amount))

    if lead:
        f["weak_" + lead.code] = 1.0
    utterances = [folded(t["text"]) for t in index.turns]
    claims = [v.strip() for v in CUT.split(claim) if len(v.strip()) >= 3][:36]
    questions = {
        i
        for i, t in enumerate(utterances)
        if ASK.search(t) and (t.rstrip().endswith("?") or len(t) < 80)
    }
    cited = index.cited
    supported = cited - questions
    # Full coverage of an unchanged span beats any phrase-level hypothesis.
    if claim.strip() in {utterances[i].strip() for i in cited}:
        return {"verbatim": 1.0}, []
    phrase = information(claim)
    available = {k for k in phrase if cited.intersection(index.occurrences.get(k, ()))}
    other = {k for k in phrase - available if k in index.occurrences}
    f["new"] = 1.0 - fraction(phrase, available | other)
    f["elsewhere"] = min(1.0, len(other) / 5)
    f["portion"] = fraction(phrase, other)
    f["mixed"] = float(len(cited) > 1)
    f["actor"] = float(bool(ROLE.search(claim)))
    f["connect"] = float(bool(LINK.search(claim)))
    f["conditional"] = float(bool(INTENT.search(claim)))
    f["chunks"] = min(len(claims) / 7.0, 1.0)
    f["retells"] = float(bool(TELL.search(claim)))
    f["new_actor"] = f["new"] * f["actor"]
    f["new_link"] = f["new"] * f["connect"]
    signs = set(claim)
    covered = set().union(*(set(utterances[i]) for i in cited))
    f["unseen"] = min(1.0, len({x for x in signs - covered if CONTENT.fullmatch(x)}) / 12)
    for j, q in enumerate(claims):
        r = rank(q)
        best = r.top(cited)
        outside = r.top(index.context)
        novel = information(q)
        unique = (novel - available) & other
        if unique and checks.usable(outside):
            support = [index.mark(outside, "context")]
            if best:
                support.append(index.mark(best))
            edge = (strength(outside) - strength(best)) / max(1, r.total)
            if outside.turn not in questions and (len(unique) >= 2 or edge > 0.7):
                add("missing", edge * min(len(unique) / 3, 1), support, "outsider")
                if len(unique) >= 2 and outside.longest >= 4 and outside.ratio(r.total) >= 0.58:
                    add("extract", min(1.0, len(unique) / 4), support, "outsider")
        if j and len(novel) >= 3 and not best:
            f["floating"] = 1.0
        top = r.top(questions)
        grounded = r.top(supported)
        if (
            checks.usable(top, 4)
            and not TELL.search(q)
            and not TELL.search(claim[max(0, claim.find(q) - 7) : claim.find(q)])
        ):
            edge = (strength(top) - strength(grounded)) / max(r.total, 1)
            if edge > 0.5:
                close = any(checks.ENDORSE.search(utterances[i][:15]) for i in supported)
                if not close:
                    add(
                        "question",
                        edge * min(1, top.covered / 5),
                        [index.mark(top, "question")],
                        "proposal",
                    )
        if best and best.longest >= 4:
            orig = utterances[best.turn]
            if (
                checks.CONDITION.search(orig)
                and not checks.CONDITION.search(claim)
                and not INTENT.search(q)
            ):
                local = folded(
                    index.turns[best.turn]["text"][max(0, best.start - 22) : best.end + 20]
                )
                if checks.CONDITION.search(local):
                    add("drop", 0.75, [index.mark(best, "condition")], "premise")
    if exhaustive or any(alias in claim for alias in checks.aliases(index)) or AGREE.search(claim):
        for n, (who, piece) in enumerate(checks.introductions(index, claim)):
            if n >= 12:
                break
            same = {i for i, x in enumerate(index.speakers) if x == who}
            others = set(range(len(index.turns))) - same
            if not same & cited:
                f["no_speaker"] = 1.0
            for q in CUT.split(piece)[:12]:
                if len(q) < 3 or TELL.search(q):
                    continue
                r = rank(q)
                target = r.top(same)
                candidate = r.top(others)
                if (
                    not checks.usable(candidate)
                    or candidate.turn in questions
                    or who in utterances[candidate.turn]
                ):
                    continue
                margin = (strength(candidate) - strength(target)) / max(r.total, 1)
                proof = [index.mark(candidate, "voice")]
                if target:
                    proof.append(index.mark(target, "contrast"))
                if margin > 0.4 and candidate.covered >= 2:
                    add("competing", margin * min(1.0, candidate.covered / 5), proof, "misplaced")
        if AGREE.search(claim) and not any(AGREE.search(utterances[i]) for i in cited):
            r = rank(claim).top(cited)
            if r:
                add("unconfirmed", 0.65, [index.mark(r)], "position")
    if exhaustive or f["connect"]:
        for word, x, y, reverse in relation_parts(claim):
            left, right = rank(x), rank(y)
            a = key_anchor(left, index)
            b = key_anchor(right, index)
            if not a and not b:
                continue
            has = bool(DIRECT.search(word))
            if not checks.usable(a) or not checks.usable(b):
                supported_end = a if checks.usable(a, 4) else b if checks.usable(b, 4) else None
                if supported_end and has:
                    add("one_side", 0.64, [index.mark(supported_end)], "bridge")
                continue
            if a.turn == b.turn and min(a.end, b.end) > max(a.start, b.start):
                continue
            if adjacent_link(index, a, b, reverse) or relation_supported(index, left, right):
                f["licensed"] = 1.0
                continue
            a_first, b_last = (b, a) if reverse else (a, b)
            proof = [index.mark(a_first, "cause"), index.mark(b_last, "effect")]
            q = min(a.ratio(left.total), b.ratio(right.total))
            if q < 0.43:
                continue
            if HEDGE.search(x):
                add("possible", 0.4, proof, "bridge")
                continue
            if a.turn != b.turn:
                add("different", q, proof, "apart")
            else:
                add("together", q * 0.72, proof, "bridge")
            if has:
                add("edge", q, proof, "apart" if a.turn != b.turn else "bridge")
                if a.turn != b.turn:
                    add("cross", q, proof, "apart")
    if exhaustive or VIEW.search(claim):
        attribution(index, claim, utterances, questions, rank, add)
    if exhaustive or index.context or questions:
        member_links(index, claim, questions, utterances, rank, add)
        endorsed_option(index, claim, questions, utterances, add)
    if exhaustive or f["connect"]:
        local_cause(index, claim, utterances, questions, rank, add)
    if exhaustive or RATIO.search(claim):
        comparison(index, claim, utterances, add)
    if exhaustive or EDGE.search(claim):
        separated_copies(index, claim, utterances, add)
    return f, hints
