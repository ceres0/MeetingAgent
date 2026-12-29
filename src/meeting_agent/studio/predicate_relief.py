"""Independent checks required before reconsidering a legacy evidence warning.

A low score cannot excuse a missing condition or a newly asserted action.
No generated replacement, expanded citation, or new source enters the draft.
"""

import re

from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import clause_trace as cues
from meeting_agent.studio import meaning, proposition
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import support_policy as prior

BLOCK = re.compile(
    "如有|如未来|如后续|若(?!干)|如果|除非|一旦|假如|仅当|前提|方可|才可|才能|尚待|取决于|待.{1,18}后|视情况|应当|尚需|待审批|以.{1,24}为准|更正|取消|撤回|不代表|不构成|未经|不得|有条件"
)
ACTION = re.compile(
    r"确认|决定|决定了|明确|批准|同意|计划|愿意|承诺|将会|已(?:经|完成|经由|取得|实现|经确认|落实|开工|启动)|正在|完成|签订|签署|交付|公布|否决|任命|授权|落实|通过了|实施|接受"
)
QUOTES = re.compile("各方|双方|共同|一致同意|统一意见|投票|全体|均认为|汇报人|达成一致")
FENCE = re.compile(
    "可能|建议|希望|假设|如果|考虑|拟|或许|预计|估计|预期|大概|也许|如有|或将|力争|计划|暂时|不一定|只有|须|前提|之前"
)
NOT = re.compile(
    "尚未|从未|并未|不可|不会|不予|不再|未能|暂不|无(?!论)|没有|不能|不应|不需|并非|未(?!来)"
)


def recipient_supported(parts, clause):
    # If the relation has an explicit beneficiary or object, proximity
    # to *some* shared verb is insufficient. Require an object anchor in
    # the very same evidence clause as the verb, not another turn.
    found = re.search(
        r"(?:为|给|向|面向|针对)([一-鿿a-z0-9]{2,22}?)(提供|带来|创造|改善|落实|交付|申请|建设|打造|建立|开发|制定|争取|安排)",
        clause,
    )
    if not found:
        return True
    target, verb = found.groups()
    obj = clause[found.end() :].strip()
    for part in parts:
        before, match, after = part.partition(verb)
        if not match or target not in before:
            continue
        if len(paths.words(obj)) < 2 or obj in after:
            return True
        links = set(paths.grams(obj))
        if links and len(links & set(paths.grams(after))) >= 0.67 * len(links):
            return True
    return False


def compatible(source, text):
    # Compare a shared action in the best local clauses. A projection
    # that deletes a boundary on *that* action is never affirmative.
    clauses = [s for s in paths.SEGMENT.findall(source) if s]
    for s in paths.SEGMENT.findall(text):
        pairs = set(paths.grams(s))
        if not pairs:
            continue
        if not recipient_supported(clauses, s):
            return False
        winner = max(clauses, key=lambda x: len(pairs.intersection(paths.grams(x))), default="")
        if (
            NOT.search(winner)
            and not NOT.search(s)
            and (len(pairs & set(paths.grams(winner))) >= 2 or ACTION.search(s))
        ):
            return False
        # Retain the force of projections. "May expand" and "will
        # expand" share almost every token. Test the words immediately
        # governed by the original hedge, even without a completion verb.
        intended = bool(re.match("^(?:意图|旨在|希望|力争|以便|争取|期望)", s)) and not (
            ACTION.search(s) or re.search("确实|已经|必然|肯定|将会|落实了|实现了", s)
        )
        if not meaning._HEDGE.search(s) and not intended:
            for qualifier in meaning._HEDGE.finditer(winner):
                governed = winner[qualifier.end() :]
                overlap = pairs.intersection(paths.grams(governed))
                if overlap and (
                    len(overlap) >= 2 or governed.startswith(("将", "会", "能", "有望"))
                ):
                    return False
        for action in ACTION.findall(s):
            if action not in winner:
                return False
            # A qualifier in a *later* parenthetical expansion of an
            # acronym cannot reach back over a completed predicate.
            # Keep conditions, exceptions and parenthetical denials.
            before = winner.find(action)
            gloss = re.sub(
                r"(?<=[a-z])\([一-鿿]{2,12}计划[一-鿿]{0,12}(?:系统|平台|软件|技术)\)",
                lambda m, start=before: m[0].replace("计划", "") if m.start() > start else m[0],
                winner,
            )
            if before >= 0 and FENCE.search(gloss) and not FENCE.search(s):
                return False
    return True


def permits(code, local, refs, statement, f):
    if code not in ("modality", "exchange_join", "exchange_condition"):
        return False
    if len(statement) > 225 or f.get("x_outside", 0) > 0.10 or f.get("x_asks", 0) > 0.1:
        return False
    if any(
        f.get(k)
        for k in (
            "x_unknown_label",
            "x_lost_speaker",
            "x_unquoted_identity",
            "two_sources",
            "misplaced",
            "x_assumed_action",
            "x_inferred",
            "novel_duty",
            "x_exclusive_terms",
        )
    ):
        return False
    raw = roles.norm(statement)
    if QUOTES.search(raw) or paths.DUTY.search(raw) or cues.TITLE.search(raw):
        return False
    quoted = [t for t in local if t["id"] in refs and not proposition.is_question(t)]
    source = "。".join(roles.norm(t["text"]) for t in quoted)
    if not source or not compatible(source, raw):
        return False
    if f.get("x_local_average", 0) < 0.55 or f.get("x_support_floor", 0) < 0.35:
        return False
    if code == "exchange_condition":
        return (
            bool(f.get("x_reported"))
            and len(quoted) == 1
            and not ACTION.search(raw)
            and bool(meaning._HEDGE.search(raw))
            and not prior.CUSTOMER.search(raw)
        )
    if BLOCK.search(source) or BLOCK.search(raw):
        return False
    if code == "exchange_join":
        if f.get("p_added_goal") or f.get("x_cross_target") or f.get("x_inferred"):
            return False
        return f.get("x_subsequence", 0) >= 0.70
    if len(quoted) > 1 and f.get("x_subsequence", 0) < 0.62:
        return False
    if f.get("x_cross_target") and (
        not (paths.RELATION.search(source) or cues.CONCEPT.search(source))
        or f.get("x_source_switch")
    ):
        return False
    return True
