"""Typed alignment between each claim clause and its competing original statements.

The classifier only sees bounded numeric comparisons. Text, actual speaker identifiers,
dates, token identities and transcript order outside the local window stay on device.
Offsets are never computed against normalized or concatenated strings.
"""

import re
from collections import Counter
from dataclasses import dataclass

from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import clause_trace as cues
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import predicate_review, proposition, support_policy
from meeting_agent.studio import support_alignment as align
from meeting_agent.studio.turn_alignment import GENERIC

# Existing predicates, measured on the smallest matching scope.
AXES = (
    ("conditional", support_policy.CONDITION),
    ("tentative", align.HEDGE),
    ("plan", paths.EXPECTED),
    ("actor", roles.SUBJECT),
    ("work", roles.ACTIVITY),
    ("passive", roles.ON_BEHALF),
    ("decision", roles.DECIDE),
    ("duty", paths.DUTY),
    ("goal", cues.CONCEPT),
    ("link", align.RELATION),
    ("result", paths.RELATION),
    ("denied", paths.CONFLICT),
    ("completed", paths.DONE),
    ("attribution", roles.SPEECH),
    ("qualified", cues.QUALIFY),
    ("asking", paths.REPORTED),
)
SPLIT = re.compile(r"[^。!?;\n]+[。!?;]?")
NAMED = re.compile(r"(?:发言人|参会者)[a-z]|提问方|答复方|回答方")
COUNT = re.compile(r"\d+(?:\.\d+)?%?|[一二三四五六七八九十百千万亿零两]{2,}")
MAX_PARTS = 32
MAX_UNITS = 128


def tags(value):
    return frozenset(k for k, p in AXES if p.search(value))


def participants(value):
    return frozenset(roles.ROLE_TYPES.get(w, w) for w in roles.SUBJECT.findall(value))


def features(value):
    return {s for s in paths.grams(value) if s not in GENERIC}


def cover(s, t):
    return len(s & t) / len(s) if s else 0.0


@dataclass(frozen=True)
class Evidence:
    who: str
    turn: int
    sentence: int
    cited: bool
    asking: bool
    full: str
    body: str
    masks: dict
    stems: set
    atoms: frozenset
    scopes: frozenset
    people: frozenset


def records(turns, refs):
    for k, t in enumerate(turns):
        name = roles.norm(t.get("speaker") or "")
        text = roles.norm(t["text"])
        for i, m in enumerate(SPLIT.finditer(text)):
            full = m[0]
            asking = proposition.is_question({"speaker": name, "text": full})
            scopes = tags(full)
            for part in full.split(","):
                body = paths.words(part)
                if not body:
                    continue
                yield Evidence(
                    name,
                    k,
                    i,
                    t["id"] in refs,
                    asking,
                    full,
                    body,
                    align.index(body),
                    features(body),
                    tags(part),
                    scopes,
                    participants(body),
                )


def spans(text):
    names = frozenset()
    for sentence in SPLIT.findall(roles.norm(text)):
        for part in sentence.split(","):
            if not part:
                continue
            mentioned = list(NAMED.finditer(part))
            if mentioned and mentioned[0].start() <= 4:
                names = frozenset(m[0] for m in mentioned)
            body = NAMED.sub("", part)
            body = (
                align.PREFIX.sub("", body, count=1)
                if mentioned and mentioned[0].start() <= 4 and align.PREFIX.match(body)
                else body
            )
            words = paths.words(body)
            if words:
                yield part, words, names
        names = frozenset()


def novelty(body, known):
    # Adjacent missing characters are stronger evidence than a few single edits.
    length = run = total = 0
    for ch in body:
        run = 0 if ch in known else run + 1
        length = max(length, run)
        total += int(run > 0)
    return min(length / 6, 1.0), total / len(body)


def unit_features(row, seq, counts, terms, all_text, elsewhere, previous):
    part, body, names = row
    props = tags(part)
    g = features(body)
    salience = {x: 1 / counts.get(x, 1) for x in g}
    norm = sum(salience[t] for t in sorted(g)) or 1.0
    weight = 0.42 if g else 0.0

    def similarity(p):
        common = g & p.stems
        s = sum(salience[t] for t in sorted(common)) / norm if common else 0.0
        return weight * s + (1 - weight) * align.subsequence(body, p.masks)

    sims = [similarity(p) for p in seq]

    def best(ok):
        return max((v for p, v in zip(seq, sims, strict=True) if ok(p)), default=0.0)

    primary = max((i for i, p in enumerate(seq) if p.cited), key=sims.__getitem__)
    p = seq[primary]
    high = sims[primary]
    speaker = best(lambda u: u.cited and (not names or u.who in names))
    wanted = "asking" in props
    stance = best(lambda u: u.cited and u.asking == wanted and (not names or u.who in names))
    persons = participants(body)
    rolescore = best(lambda u: u.cited and persons <= u.people)
    sub = best(lambda u: not u.cited)
    adjacent = previous and previous.turn == p.turn and previous.sentence == p.sentence
    unknown, ratio = novelty(body, all_text)
    digits = set(COUNT.findall(body))
    signals = dict(
        length=min(1.0, len(body) / 35),
        stated=bool(names),
        multiple=len(names) > 1,
        only_question=p.asking,
        actor_match=bool(persons & p.people),
        role_gap=high - rolescore,
        stance_gap=high - stance,
        speaker_gap=high - speaker,
        support=high,
        best_outside=sub,
        outsider_wins=max(0.0, sub - high),
        secondary=sub * ratio,
        same_speaker=previous is not None and previous.who == p.who,
        turn_change=previous is not None and previous.turn != p.turn,
        sentence_change=previous is not None and not adjacent,
        new_terms=cover(g - terms, elsewhere),
        bigram=cover(g, terms),
        missing=ratio,
        longest=unknown,
        same_sentence=body in paths.words(p.full),
        within=body in p.body,
        modality=bool(props & p.atoms),
        any_number=bool(digits),
        number_conflict=bool(digits - set(COUNT.findall(p.body))),
        names_missing=any(not any(u.who == who and u.cited for u in seq) for who in names),
    )
    for k, _ in AXES:
        signals["has_" + k] = k in props
        signals["new_" + k] = k in props and k not in p.scopes
        signals["lost_" + k] = k not in props and k in p.atoms
        signals["near_" + k] = k not in props and k in p.scopes and k not in p.atoms
    return {k: round(float(v), 5) for k, v in signals.items() if v}, p


def compare(local, refs, statement):
    from itertools import islice

    if not predicate_review.bounded(local, refs, statement):
        return []
    rows, text = support_policy.normalized(local, statement)
    seq = list(islice(records(rows, refs), MAX_UNITS + 1))
    if not seq or len(seq) > MAX_UNITS or not any(p.cited for p in seq):
        return []
    clauses = list(islice(spans(text), MAX_PARTS + 1))
    if not clauses or len(clauses) > MAX_PARTS:
        return []
    counts = Counter(w for p in seq if p.cited for w in p.stems)
    terms = set(counts)
    chars = {c for p in seq if p.cited for c in p.body}
    elsewhere = {w for p in seq if not p.cited for w in p.stems}
    previous = None
    matrix = []
    for clause in clauses:
        features, p = unit_features(clause, seq, counts, terms, chars, elsewhere, previous)
        matrix.append(features)
        previous = p
    return matrix
