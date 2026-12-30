"""Make control quotes independently readable before adding a link.

An isolated pronoun after a full stop can silently acquire the wrong
referent. Retain two attributed fragments and vary just their relationship.
"""

import re
from itertools import combinations

from scripts.public_eval import exchange_controls as nominal
from scripts.public_eval.enterprise_archive import canonical, sha

# Reject unanchored references, bare pronouns, fragments and external dependencies.
DEICTIC = re.compile(
    r"它|他们|她|你|我|您|此事|这|那|上述|前者|后者|比如|举例|至于|因此|所以|后面|前面|刚才|首先|然后|其次|\bQ\b|^其|^也|^但|^还有|^如果|^否则|^同时|^再|^因为|^仍|^的|^而且|^一方面|^另一方面|^反过来|^不过|^对[，,]|^第一|^第二|^最后|^对了|^其实|^举个|^很多时候|^由于|^要不|^相对"
)
META = re.compile(
    r"[「」“”:：?？]|提问|目的|希望|据说|感谢|认为|大家|原来|应该|突然|继续|据称|为的是|旨在|另外|促成|必须|前提|作用是|计划|以便|比如|以下简称"
)
PREDICATE = re.compile(
    "是|有|做|能|需要|存在|会|已经|可以|主要|包括|服务|要|比|投入|需求|市场|达到|跟|成为|保持|代表|解决|在|发展"
)


def complete(fragment):
    return (
        10 <= len(fragment) <= 62
        and not DEICTIC.search(fragment)
        and not META.search(fragment)
        and not nominal.RELATED.search(fragment)
        and len(re.findall(r"[一-鿿]", fragment)) >= 8
        and bool(PREDICATE.search(fragment))
    )


def excerpts(turns):
    for i, (author, line) in enumerate(turns, 1):
        if author.startswith("提问"):
            continue
        for phrase in nominal.SEGMENT.findall(line):
            if complete(phrase) and sum(phrase in t for _, t in turns) == 1:
                yield i, author, phrase


def options(turns):
    for (i, a, x), (j, b, y) in combinations(excerpts(turns), 2):
        if (
            i == j
            or (a == b and (j - i < 2 or not any(name != a for name, _ in turns[i : j - 1])))
            or any(x[k : k + 3] in y for k in range(len(x) - 2))
        ):
            continue
        yield (a == b, sha(canonical([x, y])), [i, j], a, b, x, y)


def contrast(row):
    pair = min(options(row[-1]), default=None)
    if not pair:
        return
    _, _, refs, a, b, x, y = pair
    lead = f"{a}提到「{x}」，{b}提到「{y}」。"
    for flag, tail in enumerate(("", "两处原话明确表示，前一项的目的是实现后一项。")):
        yield dict(claim=lead + tail, refs=refs, correct=not flag)


def summary(rows):
    return sum(bool(list(contrast(row))) for row in rows)
