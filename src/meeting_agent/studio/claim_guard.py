"""Constrain candidate claims after schema, citation, masking and numeric checks.

The model is optional and receives only the original cited texts in local memory.
Rejected statements are never echoed in the warning or included in action exports.
"""

from dataclasses import replace

from meeting_agent.studio import (
    claim_witness,
    clause_policy,
    exchange_check,
    joint_evidence,
    participant_evidence,
    path_review,
    proposition,
)
from meeting_agent.studio.claim_context import LABELS
from meeting_agent.studio.meaning import (
    REASONS,
    REVIEW_RELATIONS,
    _features,
    clean,
    corrected_later,
    meaning_issue,
)
from meeting_agent.studio.release_policy import choose
from meeting_agent.studio.selective_review import choose as single_threshold
from meeting_agent.studio.semantic_policy import LABELS as SEMANTIC_LABELS
from meeting_agent.studio.semantic_policy import Choice

REASONS = REASONS | LABELS | SEMANTIC_LABELS | exchange_check.REASONS
PARALLEL_NOTE = "两处原话把同一项工作分别交给不同的人或部门。请核对是共同负责还是调整了分工。"
MAX_INFERENCES = 16
# The historical single-answer budget failed. Keep the previous daily
# decisions, including notices. Only explicit strict review adds checks.
RECHECK_SUPPORT = False
REQUIRE_WITNESS = False


def signal(scores):
    if scores[2] >= 0.5:
        return "contradiction"
    if scores[1] >= 0.8:
        return "weak_support"
    return None


class ClaimGuard:
    def __init__(self, model=None):
        self.model = model
        self.calls = 0
        self.skipped = 0
        self.failed = False
        self.uncertain = 0
        self.neutral = 0
        self.cache = {}
        self.advice = None
        self.choice = Choice()

    def review(
        self,
        claim,
        sources,
        *,
        decision=False,
        draft_answer=False,
        strict_evidence=False,
        balanced_evidence=False,
    ):
        self.advice = None
        self.choice = Choice()
        reason = meaning_issue(claim, sources, decision=decision)
        if reason:
            if not decision and (
                (draft_answer and reason in REVIEW_RELATIONS)
                or (reason in {"causal", "attribution"} and (len(sources) > 1 or len(claim) > 180))
            ):
                # A warning on one relation must not hide a separate hard
                # contradiction, even in the very same sentence.
                if strong := meaning_issue(claim, sources, direct=True):
                    return strong
                self.advice = reason
            else:
                return reason
        if draft_answer and not decision and len(sources) == 1:
            if balanced_evidence and not strict_evidence:
                # Preserve the exact single-threshold control at the wire boundary.
                pick = single_threshold(sources[0], claim, exhaustive=True, fixed=True)
                self.choice = replace(pick, mode="balanced")
            else:
                self.choice = choose(sources[0], claim, strict=strict_evidence)
            if self.choice.action == "withhold":
                return self.choice.issue
            if self.choice.action == "remind":
                # Preserve an established warning code on an overlapping
                # relation. A new advisory must not replace the first one.
                if not self.advice or self.choice.check != "semantic":
                    self.advice = self.choice.issue
        if self.model and not any(clean(claim) == clean(v) for v in sources):
            scores = self._score(claim, sources)
            if scores is not None:
                risk = signal(scores)
                if risk == "weak_support":
                    # Neutral does not imply false. Require a second signal
                    # before hiding short paraphrases of closely related text.
                    if len(sources) > 1 or len(sources[0]) > 120 or len(claim) > 100:
                        self.advice = self.advice or "weak_support"
                    else:
                        words = _features(clean(claim))
                        overlap = len(words & _features(clean(sources[0]))) / max(1, len(words))
                        if not overlap or (scores[1] >= 0.95 and overlap < 0.30) or decision:
                            return risk
                        self.advice = self.advice or "weak_support"
                elif risk:
                    return risk
        if self.advice:
            if (
                self.advice == "weak_support"
                and len(sources) == 1
                and len(sources[0]) <= 120
                and len(claim) <= 100
            ):
                self.neutral += 1
            else:
                self.uncertain += 1
        return None

    @property
    def focus(self):
        return self.choice.span

    def route_fields(self, issue):
        # A later correction or a separate hard NLI conflict must not inherit
        # a stale pointer or an unrelated explanation.
        if issue != self.choice.issue or not issue:
            return {}
        fields = self.choice.public()
        if self.focus:
            fields["source_span"] = self.focus
        return fields

    def _score(self, claim, sources):
        key = (claim, tuple(sources))
        if key in self.cache:
            return self.cache[key]
        if self.failed or self.calls >= MAX_INFERENCES:
            self.skipped += 1
            return None
        self.calls += 1
        try:
            scores = self.model.score(sources, claim)
            if scores is not None:
                if (
                    len(scores) != 3
                    or not all(0 <= v <= 1 for v in scores)
                    or abs(sum(scores) - 1) > 0.0001
                ):
                    raise ValueError("invalid probability vector")
                self.cache[key] = scores
                return scores
        except Exception:
            # Never echo a provider exception containing a path or a premise.
            self.failed = True
        self.skipped += 1
        return None

    def summary(self):
        return {
            "local_model": self.model is not None,
            "attempts": self.calls,
            "not_scored": self.skipped,
            "failed": self.failed,
            **({"weak_match": self.neutral} if self.neutral else {}),
            **({"long_uncertain": self.uncertain} if self.uncertain else {}),
        }


def _hint(local, cited, statement, participants, existing, earlier, mode):
    """The earlier panel authorized these extra findings as warnings."""
    proposal = joint_evidence.check(local, cited, statement, participants, mode)
    if proposal:
        if mode == "strict":
            return proposal
        code, fields = proposal
        return code, {**fields, "route": {**fields["route"], "action": "remind"}}
    if existing or earlier or not participants:
        return existing
    lead = max(participants, key=lambda hint: hint.confidence)
    return lead.public(mode, False)


def _multi_turn(
    turns,
    positions,
    cited,
    statement,
    *,
    strict,
    balanced,
    earlier,
    permit_release=True,
    baseline=False,
):
    if strict:
        existing = participant_evidence.assess(
            turns, positions, cited, statement, strict=True, earlier=earlier
        )
    else:
        existing = path_review.assess(
            turns, positions, cited, statement, balanced=balanced, earlier=earlier
        )
    if (
        len(turns) < 2
        or not 1 <= len(cited) <= 5
        or len(statement) > 800
        or len({turns[positions[k]].get("part") for k in cited}) != 1
    ):
        return existing
    local = exchange_check.nearby(turns, positions, cited)
    participants = None
    if (strict or not (existing or earlier)) and not (
        existing and existing[1]["route"]["action"] == "withhold"
    ):
        mode = "strict" if strict else "balanced" if balanced else "auto"
        participants = participant_evidence.observed(local, cited, statement)
        existing = _hint(local, cited, statement, participants, existing, earlier, mode)
    if balanced and not strict:
        return existing
    if strict or RECHECK_SUPPORT:
        existing = claim_witness.review(
            local,
            cited,
            statement,
            existing,
            enforce=strict or REQUIRE_WITNESS,
            strict=strict,
            participants=participants,
        )
    if RECHECK_SUPPORT:
        # This switch replays the earlier pair of mutually exclusive
        # controls. Neither arm includes a second selector.
        return existing
    if clause_policy.chained():
        if baseline:
            return existing
        from meeting_agent.studio import chain_review

        return chain_review.review(
            local,
            cited,
            statement,
            existing,
            mode=clause_policy.GUARD,
            strict=strict,
            permit_release=permit_release,
        )
    if clause_policy.routed():
        if baseline:
            return existing
        from meeting_agent.studio import claim_resolution

        return claim_resolution.review(
            local,
            cited,
            statement,
            existing,
            mode=clause_policy.GUARD,
            strict=strict,
            permit_release=permit_release,
        )
    if clause_policy.scoped():
        if baseline:
            return existing
        from meeting_agent.studio import predicate_review

        return predicate_review.review(
            local,
            cited,
            statement,
            existing,
            mode=clause_policy.GUARD,
            strict=strict,
            permit_release=permit_release,
        )
    return clause_policy.decide(
        local, cited, statement, existing, mode=clause_policy.GUARD, strict=strict
    )


def check_result(
    tool, result, turns, verifier=None, *, strict_evidence=False, balanced_evidence=False
):
    catalog = {v["id"]: v for v in turns}
    positions = {v["id"]: i for i, v in enumerate(turns)}
    guard = ClaimGuard(verifier)

    extra = {}

    def review(statement, row, decision=False):
        extra.clear()
        cited = row["refs"]
        later = corrected_later(statement, turns, max(positions[key] for key in cited))
        if later:
            # Add a local review link, never a fabricated model citation.
            row["later_ref"] = later
            return "revision"
        risk = guard.review(
            statement,
            [catalog[r]["text"] for r in cited],
            decision=decision,
            draft_answer=tool == "ask",
            strict_evidence=strict_evidence,
            balanced_evidence=balanced_evidence,
        )
        certified = None
        if (
            risk == "modality"
            and tool == "ask"
            and clause_policy.uses_alignment()
            and len(cited) == 1
            and len(turns) >= 4
            and not strict_evidence
            and not balanced_evidence
            and not verifier
            and not RECHECK_SUPPORT
        ):
            from meeting_agent.studio import support_scope

            # Exact attribution plus the full opinion. Keep the old check for
            # intentions, requests, additional claims, and changed quantities.
            proof = support_scope.view(statement, catalog[cited[0]])
            if proof:
                risk = None
                certified = clause_policy.warning(
                    "modality",
                    "这句话保留了发言人的否定意见。请核对个人意见与会议决定的区别。",
                    proof,
                )
        if (
            risk == "condition"
            and tool == "ask"
            and len(cited) == 1
            and len(turns) >= 4
            and not strict_evidence
            and not balanced_evidence
            and not verifier
            and clause_policy.GUARD != "off"
            and not RECHECK_SUPPORT
        ):
            source = catalog[cited[0]]
            proof = proposition.independent_status(statement, [source])
            if proof:
                # Only the original conditional warning is eligible. Run
                # the independent prefix through all mandatory claim checks.
                prefix = source["text"][proof.start : proof.end]
                if not guard.review(statement, [prefix], draft_answer=True):
                    risk = None
                    certified = clause_policy.warning(
                        "condition",
                        "本句能在前半段独立核对。后面的假设只适用于另一件事，请对照两处范围。",
                        proof,
                    )
        if (
            tool == "ask"
            and not decision
            and (
                (risk == "modality" and clause_policy.scoped())
                or (risk in ("modality", "condition", "polarity") and clause_policy.routed())
                or (
                    risk in ("modality", "condition", "polarity", "question", "commitment", "actor")
                    and clause_policy.chained()
                )
            )
            and not strict_evidence
            and not balanced_evidence
            and not verifier
            and not RECHECK_SUPPORT
        ):
            from meeting_agent.studio import predicate_review

            # The ordinary path short-circuits on modality. Do not bypass
            # independent attribution, correction or single-citation checks.
            if (
                len(cited) != 1
                or choose(catalog[cited[0]]["text"], statement, strict=False).action != "withhold"
            ):
                secondary = _multi_turn(
                    turns,
                    positions,
                    cited,
                    statement,
                    strict=False,
                    balanced=False,
                    earlier=None,
                    baseline=True,
                )
                local = exchange_check.nearby(turns, positions, cited)
                if clause_policy.chained():
                    from meeting_agent.studio import chain_review

                    approved = chain_review.revisit(local, cited, statement, risk, secondary)
                elif clause_policy.routed():
                    from meeting_agent.studio import claim_resolution

                    approved = claim_resolution.revisit(local, cited, statement, risk, secondary)
                else:
                    approved = predicate_review.modality(local, cited, statement, secondary)
                if approved:
                    guard.advice, fields = approved
                    extra.update(fields)
                    return None
        if risk == "revision" and tool == "ask" and not strict_evidence and not decision:
            shared = participant_evidence.parallel(turns, positions, cited, statement)
            if shared:
                # Show both declarations, but never reclassify a correction as safe.
                extra["review_evidence"] = shared
                extra["route"] = {
                    "mode": "balanced" if balanced_evidence else "auto",
                    "action": "withhold",
                    "check": "participant",
                    "detail": PARALLEL_NOTE,
                }
        if risk or tool != "ask" or decision:
            return risk
        finding = _multi_turn(
            turns,
            positions,
            cited,
            statement,
            strict=strict_evidence,
            balanced=balanced_evidence,
            earlier=guard.advice,
            permit_release=not verifier,
        )
        finding = finding or certified
        if finding:
            code, fields = finding
            extra.update(fields)
            if fields["route"]["action"] == "withhold":
                return code
            guard.advice = code
        return None

    withheld = []
    advisories = []
    if tool == "verify":
        for position, line in enumerate(result["lines"], 1):
            claim = line["text"] if line["kind"] == "aligned" else line.get("suggestion")
            if not claim:
                continue
            if risk := review(claim, line):
                aligned = line["kind"] == "aligned"
                if aligned:
                    line["kind"] = "review"
                line["suggestion"] = ""
                line["reason"] = ("" if aligned else "已撤下修订建议。") + REASONS[risk]
                line["semantic_issue"] = risk
            elif guard.advice:
                advisories.append(
                    {
                        "section": "lines",
                        "position": position,
                        "refs": line["refs"],
                        "issue": guard.advice,
                        "reason": REASONS[guard.advice],
                    }
                )
    else:
        sections = ("items",) if tool == "ask" else ("summary", "decisions", "actions")
        for kind in sections:
            keep = []
            for row in result[kind]:
                statement = row["text"]
                if kind == "actions":
                    # The wire schema keeps these outside the title. Restoring
                    # the fields avoids flagging a correctly retained condition.
                    if row.get("owner"):
                        statement = row["owner"] + "负责" + statement
                    if row.get("condition"):
                        statement = row["condition"] + "，" + statement
                risk = review(statement, row, decision=kind == "decisions")
                if risk:
                    withheld.append(
                        {
                            "section": kind,
                            "issue": risk,
                            "refs": row["refs"]
                            + ([row["later_ref"]] if "later_ref" in row else []),
                            "reason": REASONS[risk],
                            **(extra or guard.route_fields(risk)),
                        }
                    )
                else:
                    if guard.advice:
                        advisories.append(
                            {
                                "section": kind,
                                "position": len(keep) + 1,
                                "refs": row["refs"],
                                "issue": guard.advice,
                                "reason": REASONS[guard.advice],
                                **(extra or guard.route_fields(guard.advice)),
                            }
                        )
                    keep.append(row)
            result[kind] = keep
        if tool == "ask":
            result.update(total=len(result["items"]), insufficient=not result["items"])
            result["strict_evidence"] = strict_evidence
            result["balanced_evidence"] = balanced_evidence
    if advisories:
        result["claim_advice"] = advisories
    if withheld:
        result["withheld"] = withheld
    result["claim_checks"] = guard.summary()
    result["claim_protocol"] = (
        "routing-17"
        if clause_policy.chained()
        else "routing-16"
        if clause_policy.routed()
        else "routing-15"
        if clause_policy.scoped()
        else "routing-14"
        if clause_policy.uses_alignment()
        else "routing-13"
    )
