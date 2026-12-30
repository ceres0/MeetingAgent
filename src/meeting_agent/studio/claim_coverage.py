"""Contrast evidence that remains aligned with the claimed speaker and direction.

The comparison uses only the current in-memory turns. It neither claims that
word overlap proves a statement nor treats an uncited match as evidence.
"""

import math
from collections import defaultdict
from dataclasses import dataclass

from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import predicate_review, support_policy
from meeting_agent.studio import premise_map as scope


@dataclass(frozen=True)
class Trace:
    features: dict
    concern: str
    marks: tuple


def tokens(s):
    return "".join(scope.UNIT.findall(scope.ROLE.sub(" ", s.casefold())))


def runs(x, y):
    """Return the length of a longest common subsequence, ignoring insertions.
    Match positions in a source unit are indexed once and reused by all parts.
    """
    state = 0
    for c in x:
        update = state | y.get(c, 0)
        state = update & ~(update - ((state << 1) | 1))
    return state.bit_count()


def bitmap(s):
    result = {}
    for i, c in enumerate(s):
        result[c] = result.get(c, 0) | (1 << i)
    return result


def profile(local, refs, text):
    if not predicate_review.bounded(local, refs, text) or len(text) > 360:
        return None
    local, claim = support_policy.normalized(local, text)
    line = roles.norm(claim)
    parts = [(s, owners, v) for s, owners in scope.units(line) if len(v := tokens(s)) >= 2]
    units = list(scope.segments(local, refs))
    if not (1 <= len(parts) <= 16 and 1 <= len(units) <= 86):
        return None
    bodies = [tokens(u.text) for u in units]
    cited = [i for i, u in enumerate(units) if u.ref and not u.question]
    if not cited:
        return None
    outside = [i for i, u in enumerate(units) if not u.ref and not u.question]
    questions = [i for i, u in enumerate(units) if u.question]
    indexes = [bitmap(s) for s in bodies]
    came = defaultdict(set)
    for i, s in enumerate(bodies):
        for j in range(len(s) - 1):
            came[s[j : j + 2]].add(i)
    groups = defaultdict(list)
    for i in cited:
        groups[units[i].row].append(i)
    flags = defaultdict(list)
    checks = []
    best = []
    prev = None
    ordered = []

    def note(**values):
        for k, v in values.items():
            flags[k].append(v)

    for segment, owners, chars in parts:
        legal = [i for i in cited if not owners or units[i].author in owners]
        length = len(chars)
        hits = [came.get(chars[j : j + 2], set()) for j in range(length - 1)]
        union = set().union(*hits)
        weights = [1 / math.sqrt(1 + len(x)) for x in hits]
        total = math.fsum(weights)

        def density(pool, hits=hits, weights=weights, total=total):
            score = 0.0
            for index in range(len(hits)):
                if not hits[index].isdisjoint(pool):
                    score += weights[index]
            return score / total

        common = set(legal)
        coverage = density(common)
        global_support = density(set(cited))
        off = density(set(outside))
        mark = set([i for i, w in enumerate(hits) if not w.isdisjoint(common)])
        marked = mark | {i + 1 for i in mark}
        chunk = 0
        longest = 0
        for j in range(length):
            chunk = 0 if j in marked else chunk + 1
            longest = max(longest, chunk)
        seq = [runs(chars, y) / length if i in union else 0.0 for i, y in enumerate(indexes)]
        scores = [0.55 * a + 0.45 * density({i}) if a else 0.0 for i, a in enumerate(seq)]

        def leader(pool, scores=scores):
            if not pool:
                return 0.0, None
            i = max(pool, key=lambda k: scores[k])
            return scores[i], i

        val, index = leader(legal)
        claimed, at = leader(cited)
        distractor, other = leader(outside)
        asked, query = leader(questions)
        joint = min(
            [leader([i for i in legal if units[i].author == name])[0] for name in owners] or [val]
        )
        note(
            answer=val,
            coverage=coverage,
            ordered=seq[index] if index is not None else 0,
            answer_credit=joint,
            question_gain=max(0, asked - val),
            role_gain=max(0, claimed - joint),
            off_topic=max(0, distractor - val),
            excess=max(0, off - coverage),
            lost_without_role=global_support - coverage,
            unsupported_run=longest / length,
            direct=len(marked) / length,
            unmatched=min(longest / 12, 1),
            width=min(length / 48, 1),
            binding=bool(owners),
            unassigned=not legal,
            single=max([density(set(indices) & common) for indices in groups.values()] or [0]),
        )
        if index is not None:
            best.append(index)
        if owners and claimed - joint > 0:
            checks.append((claimed - joint, "voice", at, index))
        if asked > val:
            checks.append((asked - val, "question", query, index))
        if distractor > val:
            checks.append((distractor - val, "outside", other, index))
        if candidate := scope.owner_prefix(segment):
            actor = [i for i, x in enumerate(bodies) if candidate in x]
            active = [i for i in actor if i in common]
            reason = leader(active)[0]
            note(
                has_subject=True,
                anchored=bool(active),
                subject_joint=reason,
                subject_cost=val - reason if actor else 0,
            )
            if actor and val > reason:
                checks.append((val - reason, "subject", index, actor[0]))
        matrix = [scores[i] if i in common else 0 for i in cited]
        ordered.append(matrix)
        # Compare two readings of a pair. Can its parts be grounded in the
        # same sentence, or only independently in different turns?
        active = bool(scope.LINK.search(segment))
        if prev is not None:
            last, first, prior, before = prev
            parts_floor = min(val, last)
            common_ground = max(map(min, zip(matrix, prior, strict=True)))
            same_turn = max(
                [
                    min(
                        max(scores[i] for i in indices if i in common)
                        if not common.isdisjoint(indices)
                        else 0.0,
                        max(prior[j] for j, i in enumerate(cited) if i in indices),
                    )
                    for indices in groups.values()
                ]
            )
            drift = max(0, parts_floor - common_ground)
            note(
                pair=parts_floor,
                joint=common_ground,
                turn_joint=same_turn,
                mismatch=drift,
                other_turn=max(0, parts_floor - same_turn),
                stated=active or before,
                link_drift=drift if active or before else 0,
                overlap=(index == first and index is not None),
            )
            if (active or before) and drift > 0:
                checks.append((drift, "link", first, index))
        prev = val, index, matrix, active

    features = {}
    for k, v in flags.items():
        features["hi_" + k] = max(v)
        features["lo_" + k] = min(v)
        features["avg_" + k] = math.fsum(v) / len(v)
    features.update(
        forward=scope.direction(ordered),
        reverse=scope.direction(ordered[::-1]),
        evidence_breadth=len(set(best)) / len(parts),
        quote_breadth=len(set(units[k].row for k in best)) / len(refs),
        all_parts=min(len(parts) / 12, 1.0),
        length=min(1.0, len(line) / 180),
        multiple=len(refs) > 1,
    )
    _, focus, first, other = max(checks, key=lambda t: t[0], default=(0, "", None, None))
    marks = tuple(
        scope.point(local, units[v]) for v in dict.fromkeys([first, other, *best]) if v is not None
    )[:3]
    return Trace(
        {"match_" + k: round(min(1.0, float(v)), 6) for k, v in features.items() if v > 1e-6},
        focus,
        marks,
    )
