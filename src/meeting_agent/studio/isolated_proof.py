"""Find a self-contained witness for a separate statement of a rejected answer.

No number is inferred, converted or repaired. Even with several original
references one complete speaking turn must pass the independent checks.
The function cannot pick new citations or edit the candidate in place.
"""

import re

from meeting_agent.studio import (
    assertion_paths as paths,
)
from meeting_agent.studio import (
    byline_check,
    claim_chain,
    claim_resolution,
    claim_sequence,
    exchange_check,
    predicate_review,
    proposition,
    separate_evidence,
    support_alignment,
    support_policy,
)
from meeting_agent.studio import (
    participant_evidence as roles,
)
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values

RISK = re.compile(
    r"视为|各方|并非|获批|获准|批准|必须|决定|协议|指示|已确认|负责人|转交|分配|参与方|承诺|合同|委托|共同|否认|同意|提问|能否|承认|回绝|问题|表示过|如果|若|除非|待定|条件是|[?？]"
)
BOUND = re.compile(
    r"(?:不超过|至少|不低于|高于|超过?|低于|不足|至多|不多于|接近|近|约|大概|将近)(?=\d)|(?<=\d)(?:余|多|以上|以下)"
)
VOICES = re.compile(r"^(?:发言人|参会者|提问)[a-z]")
LOCAL_QUALIFIER = re.compile(
    r"(?:未能|尚未|暂未|从未|没有|不得|并非|未曾|不能|不再|不包括|不会|可能|据称|预计|计划|暂定|假如|原计划|拟于|有望|力争|如果|并未|尚无|未获|仍需|仅限|不含)"
)
SIGNAL = re.compile(r"原因|主要因|主要是由于|由于|意图|为的是|得益于|源于|希望借此|功在|为了|促使")
NUMERIC = re.compile(r"\d+(?:[.]\d+)?")
RELATION = re.compile(r"所以|因此|导致|目的|据此|缘于|致使|使得|旨在|以便|从而|由此|阻碍|一旦|假如")
UNDERSTOOD = re.compile(
    r"^(?:目前|当前|另外|主要|公司|企业|集团|本次|今年|同期|该|上述|这|其中|其他|但是|而且|相对|根据|本公司|与|对于|有关|总共|仅|因此|将在|\d+[年月])+$"
)


def body(line, who):
    match = separate_evidence.SIGN.match(line) or re.match(
        r"^(?:发言人|参会者)[a-z](?:透露|提及|解释)", line
    )
    if match:
        if not line.startswith(who) or len(who) < 2:
            return None
        line = line[match.end() :].lstrip(",:")
    if (
        not line
        or VOICES.search(line)
        or claim_sequence.NAMED.search(line)
        or proposition.CONTINUES.search(line)
        or separate_evidence.CARRY.search(line)
    ):
        return None
    return line


def strength(line, source):
    a, b = paths.words(line), paths.words(source)
    return claim_sequence.cover(
        claim_sequence.features(a), claim_sequence.features(b)
    ), support_alignment.subsequence(a, support_alignment.index(b))


def supported(unit, evidence):
    # The shared predicate cannot be carried over to a parallel object
    # if only another clause (possibly another actor) supports that object.
    listing = [k for k in re.split(r"(?:以及|同时|和|与|及|、)", unit) if len(k) >= 4]
    for v in evidence:
        x, y = strength(unit, v)
        if (
            x < 0.42
            or y < 0.70
            or (SIGNAL.search(unit) and not SIGNAL.search(v))
            or set(LOCAL_QUALIFIER.findall(unit)) != set(LOCAL_QUALIFIER.findall(v))
        ):
            continue
        if len(listing) < 2 or all(strength(p, v)[0] >= 0.38 for p in listing):
            return True
    return False


def self_contained(line, quotation):
    line, quotation = roles.norm(line), roles.norm(quotation)
    # The opening entity or action must be present; two views of the
    # *whole* line cannot compensate for one unsupported clause.
    phrase = paths.words(line)
    if len(phrase) < 12 or len(phrase) > 192 or UNDERSTOOD.fullmatch(phrase[:5]):
        return False
    if phrase[:4] not in paths.words(quotation):
        return False
    coverage, ordered = strength(line, quotation)
    if coverage < 0.73 or ordered < 0.86:
        return False
    # No borrowing an exact value from a second occurrence to remove a bound.
    for m in NUMERIC.finditer(line):
        qualifiers = tuple(BOUND.findall(line[max(0, m.start() - 4) : m.end() + 3]))
        matches = {
            tuple(BOUND.findall(quotation[max(0, k.start() - 4) : k.end() + 3]))
            for k in NUMERIC.finditer(quotation)
            if k[0] == m[0]
        }
        if matches != {qualifiers}:
            return False
    # Check local polarity and carried subjects before allowing a long answer.
    compact = paths.words(quotation)
    if quotation == line:
        return True
    units = [s for s in re.split("[,。;!?]", line) if s]
    evidence = [s for s in re.split("[,。;!?]", quotation) if s]
    if not evidence or len(units) > 10:
        return False
    for unit in units:
        q = paths.words(unit)
        if len(q) < 4:
            if q not in compact:
                return False
            continue
        if not supported(unit, evidence):
            return False
    return True


def proves(items, catalog, i, rejected):
    """Only run for individually validated survivors. Double check one source."""
    from meeting_agent.studio import chain_review, claim_guard

    if i in rejected or not rejected or not 2 <= len(items) <= 8:
        return False
    row = items[i]
    text, refs = row["text"], row["refs"]
    if not 14 <= len(text) <= 215 or RISK.search(text) or RELATION.search(text):
        return False
    turns = list(catalog.values())
    local = exchange_check.nearby(turns, {v["id"]: j for j, v in enumerate(turns)}, refs)
    if not predicate_review.bounded(local, refs, text):
        return False
    rows, statement = support_policy.normalized(local, text)
    line = roles.norm(statement)
    bad = [items[j] for j in rejected]
    for ref in refs:
        source = catalog[ref]
        if (
            not source.get("speaker")
            or not byline_check.answer(source)
            or (
                any(ref in other["refs"] for other in bad)
                and not proposition.independent_item(text, [source])
            )
        ):
            continue
        who = roles.norm(next(v["speaker"] for v in rows if v["id"] == ref))
        if not who or not (plain := body(line, who)):
            continue
        shared = claim_sequence.features(plain)
        if len(shared) < 5 or any(
            claim_sequence.cover(shared, claim_sequence.features(roles.norm(x["text"]))) > 0.30
            for x in bad
        ):
            continue
        quoted = roles.norm(source["text"])
        if not self_contained(plain, quoted):
            continue
        try:
            check_values([{"text": text, "refs": [ref]}], catalog)
        except AgentError:
            continue
        if claim_guard.ClaimGuard().review(text, [source["text"]], draft_answer=True):
            continue
        proof = predicate_review.extract(local, [ref], text)
        if not proof or any(
            proof.values.get(key)
            for key in (
                "two_sources",
                "x_unknown_label",
                "x_asking",
                "x_lost_speaker",
                "x_unquoted_identity",
            )
        ):
            continue
        graph = claim_chain.measure(local, [ref], text)
        if not graph or chain_review.score(graph[0], path=True) > -0.5:
            continue
        pair = claim_sequence.compare(local, [ref], text)
        if (
            pair
            and chain_review.score(proof.values | claim_resolution.pool(pair), path=False) <= -0.5
        ):
            return True
    return False
