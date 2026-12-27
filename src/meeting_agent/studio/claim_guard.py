"""Constrain candidate claims after schema, citation, masking and numeric checks.

The model is optional and receives only the original cited texts in local memory.
Rejected statements are never echoed in the warning or included in action exports.
"""

from meeting_agent.studio.meaning import REASONS, clean, corrected_later, meaning_issue

MAX_INFERENCES = 16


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
        self.cache = {}

    def review(self, claim, sources, *, decision=False):
        if reason := meaning_issue(claim, sources, decision=decision):
            if reason == "causal" and (len(sources) > 1 or len(claim) > 180):
                # An implicit link may be explained across turns. Keep the
                # caution visible without treating it as a hard contradiction.
                self.uncertain += 1
            else:
                return reason
        if not self.model or any(clean(claim) == clean(v) for v in sources):
            return None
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
                risk = signal(scores)
                # Neutral on a long or stitched premise is a weak indication
                # of missing context. Record a caution, not a contradiction.
                if risk == "weak_support" and (
                    len(sources) > 1 or len(sources[0]) > 120 or len(claim) > 100
                ):
                    self.uncertain += 1
                    risk = None
                self.cache[key] = risk
                return self.cache[key]
        except Exception:
            # A provider exception may include a path, model input or tokenizer text.
            self.failed = True
        self.skipped += 1
        return None

    def summary(self):
        return {
            "local_model": self.model is not None,
            "attempts": self.calls,
            "not_scored": self.skipped,
            "failed": self.failed,
            **({"long_uncertain": self.uncertain} if self.uncertain else {}),
        }


def check_result(tool, result, turns, verifier=None):
    catalog = {v["id"]: v for v in turns}
    positions = {v["id"]: i for i, v in enumerate(turns)}
    guard = ClaimGuard(verifier)

    def review(statement, row, decision=False):
        cited = row["refs"]
        later = corrected_later(statement, turns, max(positions[key] for key in cited))
        if later:
            # Add a local review link, never a fabricated model citation.
            row["later_ref"] = later
            return "revision"
        return guard.review(statement, [catalog[r]["text"] for r in cited], decision=decision)

    withheld = []
    if tool == "verify":
        for line in result["lines"]:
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
                        }
                    )
                else:
                    keep.append(row)
            result[kind] = keep
        if tool == "ask":
            result.update(total=len(result["items"]), insufficient=not result["items"])
    if withheld:
        result["withheld"] = withheld
    result["claim_checks"] = guard.summary()
