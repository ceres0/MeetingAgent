"""Joint evidence for individual claims. No network calls, model files or text retention.

An independently supported pair of phrases need not be supported as a unit.
Compare the best unrestricted alignment to one constrained to a single
explanation. Keep source offsets so the decision is always inspectable.
"""

import re
from dataclasses import dataclass
from functools import lru_cache

from meeting_agent.studio import evidence_paths as paths
from meeting_agent.studio import exchange_check as near
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio.turn_alignment import GENERIC, Alignment, shingles, surface

# These operators propose tests. None is an instruction to block the claim.
PIVOT = re.compile(
    r"(?P<aim>旨在|目的是|用以|以期|意在|有助于|以便|进而|用于|从而|以(?=提[升高]|确保|强化|推动|减少|解决|降低|满足|支持|保障|促进))"
    r"|(?P<effect>形成|推动|促进|带动|改善|提高|带来|支撑|有利于|实现|说明|表明|体现|提升|增强|引发|驱动|保障|使得|确保|导致|造成|因此|所以)"
    r"|(?P<origin>主要原因是|来源于|依托|取决于|得益于|源于|依靠|来自|基于|归因于|受益于|受(?=.{2,25}影响))"
    r"|(?P<method>通过|利用|凭借|借助|围绕|透过|为让|为了|由于|因为|(?<!原)因(?![素此果应缘]))"
    r"|(?P<same>两者|二者|协同|紧密相关|密切相关|相互|联动)"
)
BREAK = re.compile(r"[;。!?\n]")
SEGMENT = re.compile(r"(?<!\d),|,(?!\d)|[;。!?\n]")
JOINT = re.compile(r"同时|此外|另一方面|分别|各自|另外|其次|其[一二三]|第[一二三]")
SUBJECT = re.compile(
    r"(?P<agent>(?:发言人|成员|参会者)?[a-z甲乙丙丁戊己]|各方|双方|全体|参会者|与会者|大家|他们|会议)"
    r"(?:也|均|都|一致|共同|还|则)?(?:指出|说|提出|确认|介绍|强调|补充|认为|认同|同意|希望|主张|表示|负责|质疑|建议|支持|提到|提及|反对|声称|询问)"
)
GROUP = re.compile(r"各方|双方|全体|参会者|与会者|大家|会议")
HEDGE = re.compile(
    "或许|尚待|可能|推测|仅供|无法判断|不代表|未必|没有说明|没有明确|不确定|并非|未确认|没有表明|未表明"
)
NEGATIVE = re.compile("不是|不能|不可以|不必|并未|不应|无需|不再|未曾|没有|并非|不得|尚未")
CONDITION = re.compile(
    r"如果|在.{1,16}前提下|根据.{1,16}(?:情况|进度)|达到.{1,9}(?:要求|标准)|除非|只要|只有|若(?!干)"
)
GRAMMAR = roles.ACTIVITY


@dataclass(frozen=True)
class Evidence:
    kind: str
    proof: tuple
    strength: float


def words(text):
    return {
        word for _, word in shingles(surface(text)) if word not in GENERIC and not word.isdigit()
    }


def spans(statement):
    """Yield connected arguments, not every Cartesian product of text spans."""
    count = 0
    for unit in BREAK.split(statement)[:16]:
        for m in PIVOT.finditer(unit):
            count += 1
            if count > 22:
                return
            left = unit[: m.start()].strip(" ,")
            right = unit[m.end() :].strip(" ,")
            if m.lastgroup == "method" and "," in right:
                first, second = right.split(",", 1)
                if len(first) < 3:
                    continue
                left, right = first, second
            elif m.lastgroup == "same" and len(right) < 4 and "," in left:
                left, right = left.rsplit(",", 1)
            else:
                parts = left.rsplit(",", 1)
                left = (
                    parts[-2]
                    if len(parts) == 2
                    and parts[-1]
                    in {"以此", "以此来", "借此", "意在", "并借此", "并以此", "来", "进而", "从而"}
                    else parts[-1]
                )
            left = left[-54:]
            right = right.split(",", 1)[0][:52]
            if min(len(left), len(right)) >= 3 and not paths.TELL.search(right):
                yield m.lastgroup, m[0], left, right


def share(a, b):
    return len(a & b) / max(1, len(a))


def compare(sentences, left, right):
    """Coverage lost under a co-location constraint. Endpoints must differ."""
    x, y = left - right, right - left
    if len(x) < 2 or len(y) < 2:
        return None
    best_a = best_b = same = licensed = 0.0
    for features, marked in sentences:
        a, b = share(x, features), share(y, features)
        best_a = max(best_a, a)
        best_b = max(best_b, b)
        joint = min(a, b)
        same = max(same, joint)
        if marked:
            licensed = max(licensed, joint)
    free = min(best_a, best_b)
    return free, free - same, free - licensed


def independent(index, notes, a, b, op, free, x, y):
    """An introduced relation between two independent, highly preserved facts.

    A responsive turn, collective explanation, inference explicitly presented
    as a question, or an intervening reference to a reason defeats this test.
    We still allow the separate score to consider the other signals.
    """
    if (
        a.turn == b.turn
        or min(a.longest, b.longest) < 5
        or free < 0.78
        or not {a.turn, b.turn} <= index.cited
        or op
        in (
            "围绕",
            "来自",
            "说明",
            "体现",
            "形成",
            "改善",
            "提升",
            "保障",
            "实现",
            "增强",
            "提高",
            "推动",
            "两者",
            "二者",
            "相互",
        )
    ):
        return False
    # Both sides must be independently recoverable. A quotation or a
    # comparator alone cannot support the predicate of this test.
    phrase_a, phrase_b = words(x), words(y)
    if not phrase_a.isdisjoint(phrase_b) or min(len(phrase_a), len(phrase_b)) < 3:
        return False
    before, after = sorted((a.turn, b.turn))
    same = index.speakers[before] == index.speakers[after]
    if same and (index.speakers[before] != "答复方" or after - before < 2):
        return False
    if any(index.speakers[i] == "提问方" or paths.ASK.search(notes[i]) for i in (a.turn, b.turn)):
        return False
    if index.speakers[before] == "" or index.speakers[after] == "":
        return False
    for i in sorted(set(range(before, after + 1)) | set(index.cited)):
        t = notes[i]
        if (
            paths.RELATION.search(t)
            or PIVOT.search(t)
            or re.search("缘故|用途|考虑到|要让|才会|正是|之下|目的|所致|于是在|响应|对此", t)
        ):
            return False
        t_words = words(t)
        if min(share(phrase_a, t_words), share(phrase_b, t_words)) >= 0.4:
            return False
    if before and re.search("为何|原因|目的|为什么|意图|怎么|如何", notes[before - 1]):
        return False
    return True


def inspect(local, refs, claim, *, participant=None):
    if (
        not 2 <= len(local) <= 25
        or not 1 <= len(refs) <= 5
        or not 3 <= len(claim) <= 800
        or len({v.get("part") for v in local}) != 1
        or len(set(refs)) != len(refs)
        or any(len(v["text"]) > 1000 for v in local)
        or sum(len(v["text"]) for v in local) > 7200
    ):
        return {}, None
    # Single-codepoint folds only. Alignment returns offsets in the actual
    # source. Do not display the synthetic clauses as quotations.
    index = Alignment([dict(t, text=t["text"].translate(roles.CHARACTERS)) for t in local], refs)
    if len(index.cited) != len(refs):
        return {}, None
    line = roles.norm(claim)
    notes = [roles.norm(t["text"]) for t in local]
    if any(line.strip(" 。") in notes[j] for j in index.cited):
        return {}, None
    if near.exact_report(index, line) is True:
        return {}, None
    pieces = [s.strip() for s in SEGMENT.split(line)[:30] if len(s.strip()) >= 3]
    if not pieces:
        return {}, None
    signals = {}
    leads = []
    rank = lru_cache(maxsize=112)(index.rank)
    all_ids = set(range(len(local)))
    known = set().union(*(words(notes[i]) for i in index.cited))
    material = words(line)
    if len(material) < 3:
        return {}, None

    def add(k, value=1):
        signals[k] = max(float(value), signals.get(k, 0.0))

    def put(kind, marks, strength):
        if marks:
            leads.append(Evidence(kind, tuple(marks), strength))

    add("novel", 1 - share(material, known))
    add("pieces", min(1, len(pieces) / 8))
    add("citations", len(refs) / 5)
    add("qualified", int(bool(HEDGE.search(line))))
    add("asks", int(bool(paths.TELL.search(line))))
    add("names", min(1, len(SUBJECT.findall(line)) / 3))
    add("actions", min(1, len(GRAMMAR.findall(line)) / 4))
    add("lists", int(bool(JOINT.search(line))))
    # Each phrase votes for a source independently; observe unsupported
    # transitions and how often a different author would improve the fit.
    counts = {}
    previous = None
    switches = 0
    missing = 0
    for s in pieces:
        tokens = words(s)
        if len(tokens) < 2:
            continue
        r = rank(s)
        chosen = r.top(index.cited)
        other = r.top(all_ids - index.cited)
        if near.usable(other, 4) and (not chosen or other.weight > chosen.weight + 1.8):
            add("outside", other.ratio(r.total))
            if not (
                roles.QUOTE.search(notes[other.turn]) or index.speakers[other.turn] == "提问方"
            ) and (not near.usable(chosen) and other.longest >= 6):
                put("credit", [index.mark(other, "voice")], 1.4)
        fraction = share(tokens, known)
        if not chosen or not near.usable(chosen, 3):
            missing += 1
            continue
        j = chosen.turn
        counts[j] = counts.get(j, 0) + 1
        if previous is not None and previous.turn != j:
            switches += 1
        previous = chosen
        add("gap", 1 - fraction)
        if NEGATIVE.search(s) and not NEGATIVE.search(notes[j]):
            add("negative")
        if CONDITION.search(notes[j]) and not CONDITION.search(line):
            add("conditional")
        if roles.QUOTE.search(notes[j]) and not paths.TELL.search(line):
            add("asked")
    add("missing", missing / len(pieces))
    add("many", min(len(counts) / 4, 1))
    add("switches", min(switches / 3, 1))
    add("imbalance", 1 - max(counts.values(), default=0) / max(1, sum(counts.values())))
    role = roles.observed(local, refs, claim) if participant is None else participant
    for cue in role:
        add("participant", cue.confidence / 3)
        add("role_" + cue.kind)
        put("role", cue.proof, 1.25 + cue.confidence / 2)

    for who in list(SUBJECT.finditer(line))[:8]:
        agent = who["agent"]
        if GROUP.fullmatch(agent):
            if len({index.speakers[k] for k in index.cited}) == 1:
                add("single_view")
            else:
                add("shared_view")
            own = set()
        else:
            own = {j for j, s in enumerate(index.speakers) if s == agent or s == "发言人" + agent}
        rest = SUBJECT.split(line[who.end() :], maxsplit=1)[0]
        for phrase in [p for p in SEGMENT.split(rest) if len(p) >= 4][:5]:
            r = rank(phrase)
            best = r.top(all_ids)
            if not near.usable(best):
                continue
            if GROUP.fullmatch(agent):
                add("group_claim")
                # A collective introduction to a list of views does not
                # claim unanimity. It carries no veto evidence by itself.
                if signals.get("single_view") and roles.DECIDE.search(line):
                    put("speaker", [index.mark(best, "voice")], 1.15)
            elif own and best.turn not in own:
                alt = r.top(own)
                margin = (best.weight - (alt.weight if alt else 0)) / max(0.1, r.total)
                if margin > 0.3:
                    add("rival", margin)
                    proof = [index.mark(best, "voice")]
                    if alt:
                        proof.append(index.mark(alt, "voice"))
                    put("speaker", proof, 1.4 + margin)

    pairs = list(spans(line))
    if pairs:
        sentences = []
        for i in sorted(index.cited):
            for x in BREAK.split(notes[i])[:42]:
                if len(x) > 2:
                    sentences.append((words(x), bool(paths.RELATION.search(x) or PIVOT.search(x))))
        add("links", min(len(pairs) / 4, 1))
        for k, op, x, y in pairs:
            a, b = rank(x).top(all_ids), rank(y).top(all_ids)
            named = op not in "。".join(notes[j] for j in index.cited)
            if named:
                add("implied_" + k)
            if not near.usable(a) or not near.usable(b):
                # The added explanation can be absent even if one endpoint
                # is almost completely quoted. Never fabricate the missing span.
                hit, missing_part = (a, y) if near.usable(a) else (b, x)
                if near.usable(hit, 4) and named and len(words(missing_part)) >= 2:
                    distance = 1 - share(words(missing_part), known)
                    add("one_end", distance)
                    if distance >= 0.4:
                        put("unresolved", [index.mark(hit, "anchor")], 1.10 + distance / 3)
                continue
            contrast = compare(sentences, words(x), words(y))
            if not contrast:
                continue
            free, gap, loss = contrast
            if free < 0.27:
                continue
            add("support", free)
            add("gap_joint", gap)
            add("gap_marked", loss)
            add("style_" + k)
            add("original", free - loss)
            if a.turn != b.turn:
                add("between")
            if op not in notes[a.turn] + notes[b.turn]:
                add("inserted", free)
                if gap >= 0.35 or loss >= 0.48:
                    add("novel_connection", loss)
            if (
                named
                and not paths.TELL.search(line)
                and independent(index, notes, a, b, op, free, x, y)
            ):
                cause, effect = (b, a) if k == "origin" else (a, b)
                add("insert_between", 1)
                put("link", [index.mark(cause, "cause"), index.mark(effect, "effect")], 3.0)
            local_loss = 0.0
            if a.turn == b.turn and (a.end <= b.start or b.end <= a.start):
                lo, hi = sorted((a, b), key=lambda match: match.start)
                gap_text = roles.norm(local[lo.turn]["text"][lo.end : hi.start])
                if named and not (PIVOT.search(gap_text) or paths.RELATION.search(gap_text)):
                    add("unconnected", free)
                    if len(gap_text) <= 10 and op in {
                        "因此",
                        "所以",
                        "导致",
                        "从而",
                        "引发",
                        "造成",
                        "旨在",
                        "归因于",
                    }:
                        # A preceding why-question or a reason introduced before
                        # the local endpoints can explicitly license the linkage.
                        pre = roles.norm(local[lo.turn]["text"][max(0, lo.start - 20) : lo.start])
                        previous_text = notes[lo.turn - 1] if lo.turn else ""
                        if (
                            not re.search("因为|之所以|由于|原因|导致|为了|归因|为此|得益", pre)
                            and not re.search(
                                "为何|为什么|原因|何故|怎么导致|有何影响", previous_text
                            )
                            and a.turn in index.cited
                            and not any(
                                i != a.turn
                                and (op in notes[i] or paths.RELATION.search(notes[i]))
                                and share(words(x), words(notes[i])) >= 0.55
                                and share(words(y), words(notes[i])) >= 0.55
                                for i in index.cited
                            )
                        ):
                            add("insert_between", free)
                            if free > 0.8:
                                cause, effect = (b, a) if k == "origin" else (a, b)
                                put(
                                    "link",
                                    [index.mark(cause, "cause"), index.mark(effect, "effect")],
                                    3.0,
                                )
                    if BREAK.search(gap_text):
                        add("reset", free)
                    local_loss = free
            if max(loss, local_loss) > 0.2 and (
                a.turn != b.turn or a.end < b.start or b.end < a.start
            ):
                cause, effect = (b, a) if k == "origin" else (a, b)
                put(
                    "link",
                    [index.mark(cause, "cause"), index.mark(effect, "effect")],
                    1.45 + max(loss, local_loss) + gap / 2,
                )
    if not leads:
        return signals, None
    lead = max(leads, key=lambda proposal: proposal.strength)
    add("witness", min(1, lead.strength / 3))
    add("competing", min(len(leads) / 4, 1))
    return signals, lead


def eligible(flags, kind):
    """Pure coverage gaps and vague speech cues are not independent veto evidence."""
    if kind == "speaker":
        return flags.get("rival", 0) >= 0.45
    if kind == "role":
        return not flags.get("role_voice") or bool(
            flags.get("rival") or flags.get("outside", 0) >= 0.7
        )
    if kind == "link":
        return not flags.get("qualified") and bool(
            flags.get("inserted") or flags.get("unconnected")
        )
    return False


def direct(flags, kind):
    return kind == "link" and flags.get("insert_between", 0) > 0.8 and not flags.get("qualified")


def classify(flags, kind, weights, threshold):
    from meeting_agent.studio.path_review import score

    if direct(flags, kind):
        return True
    return eligible(flags, kind) and score(flags, weights) >= threshold


def check(local, refs, claim, participant, mode):
    from meeting_agent.studio.joint_weights import COEFFICIENTS, THRESHOLD

    # The fit uses windows of at least four turns. Short conversations retain
    # their established attribution warnings and their explicit strict option.
    if len(local) < 4:
        return None
    # If neither a relationship nor an attributable action was claimed,
    # there can be no eligible joint-constraint finding.
    text = roles.norm(claim)
    if not participant and not (PIVOT.search(text) or SUBJECT.search(text)):
        return None
    flags, lead = inspect(local, refs, claim, participant=participant)
    if not lead or not classify(
        {k: round(v, 6) for k, v in flags.items()}, lead.kind, COEFFICIENTS, THRESHOLD
    ):
        return None
    if lead.kind == "role":
        selected = max(participant, key=lambda v: v.confidence)
        return selected.public(mode, True)
    if lead.kind == "link":
        code = "exchange_join"
        why = "两项说法各有相近的原话，请确认原文还说明了两者之间的目的、原因或效果。"
    else:
        code = "exchange_speaker"
        why = "将这项表述限定在所写的发言人后，主要依据落在另一人名下。请核对转述范围。"
    return code, {
        "route": {"mode": mode, "action": "withhold", "check": "joint", "detail": why},
        "review_evidence": list(lead.proof),
    }
