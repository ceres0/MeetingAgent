"""Compare the scope of a relation, independently from numbers and references.

Only a strong relation in the generated statement can trigger these checks.
No inference adds a participant, an action or a new citation to the record.
"""

import re

_PERSONAL = re.compile(
    r"我(?:个人|個人|自己|本人)?(?:认为|以为|主张|主張|觉得|覺得)|在我看来|本席(?:主張|认为)|个人意见|個人意見|\bin my (?:opinion|view)\b"
)
_ATTRIBUTED = re.compile(
    r"认为|觉得|覺得|主张|主張|提出|个人|個人|发言|建议|称|表示|看法|提到|意见|意見|指出|可能|应(?:该|当)|\b(?:believes?|thinks?|argue[sd]?|suggest\w*|opinion)\b"
)
_FACT = re.compile(
    r"通过|已|确定|是|为|属[于於]?|一致|都|将|均|必须|同意|包括|应当|\b(?:is|are|confirmed|decided)\b"
)
_INTENDED = re.compile(
    r"目标|目標|旨在|以便|便于|希望|意在|力求|拟议|争取|设想|設想|计划|规划|如何|\b(?:aims?|intends?|expected to)\b"
)
_ACHIEVED = re.compile(
    r"实现|實现|达成|達成|已(?:经|完成|实现|建成|做到|上线|交付|达到|支持)|取得成效|\b(?:accomplished|has achieved|succeeded)\b"
)
_NOT_FINAL = re.compile(r"可能|可以|应当|或将|有望|能否|拟|以期|將要|预计|\b(?:can|could|may)\b")
_DEPENDS = re.compile(
    r"(?:取决于|依赖于|依賴于|关键在于|關鍵在于|depends on)\s*([^，,。;；!？?]{2,60})"
)
_RESTRICT = re.compile(
    r"(?:仅|只|限于|只限|优先|優先|专供|專供|符合)([^,，。]{2,26}?)(?:的|之)([一-鿿]{2,6})"
)
_FORBID = re.compile(
    r"(?:不能|不应|不該|不可以|不得|不该).{0,38}?(?:就要|就去|就得|就应)(?:去)?([一-鿿]{2,8})"
)
_INSIST = re.compile(r"(?:需(?:要)?|应(?:该|当)?|务必|必须|同意|决定)(?:去)?([一-鿿]{2,8})")


def _terms(text):
    return set(re.findall(r"(?=([一-鿿]{2}))", text)) | set(re.findall("[a-z]{3,}", text))


def _changed_dependency(source, claim):
    # Shared vocabulary elsewhere in the same quote does not tie it to
    # "depends on". Require a moved phrase and two distinct local objects.
    for premise in _DEPENDS.findall(source):
        old = _terms(premise)
        for new in _DEPENDS.findall(claim):
            moved = _terms(new)
            if old and moved and not old & moved and len(moved & _terms(source)) >= 2:
                return True
    return False


def _changed_scope(source, claim):
    for qualifier, noun in _RESTRICT.findall(source):
        qualifier = re.sub(
            r"^(?:支持|照顾|帮助|鼓励|服务|考虑|面向|提供给|安排|受理)", "", qualifier
        )
        if len(qualifier) < 3:
            continue
        # Compare only the part of the claim describing this group. A word
        # repeated in an unrelated clause must not license the restriction.
        target = re.search(
            r"(?:仅|只|限于|只限|优先|专供|符合)([^,。]{0,26}?)" + re.escape(noun[:2]), claim
        )
        if target and not _terms(qualifier) & _terms(target[1]):
            return True
    return False


def compare_relation(source, claim, *, direct=False):
    if (
        not direct
        and _PERSONAL.search(source)
        and not _ATTRIBUTED.search(claim)
        and _FACT.search(claim)
    ):
        return "attribution"
    if (
        _INTENDED.search(source)
        and not _ACHIEVED.search(source)
        and _ACHIEVED.search(claim)
        and not (_INTENDED.search(claim) or _NOT_FINAL.search(claim))
    ):
        return "commitment"
    if any(x[:2] == y[:2] for x in _FORBID.findall(source) for y in _INSIST.findall(claim)):
        return "polarity"
    if _DEPENDS.search(claim) and _changed_dependency(source, claim):
        return "binding"
    if _changed_scope(source, claim):
        return "scope"
    return None


_COUNTED = re.compile(
    r"([二三四五六七八九十2-9])(?:个|項|项|类|種|种|大|方面)(?:核心|主要|不同)?([一-鿿]{2,7}?)(?=包括|分别|分別|如下|有|是|[,:。;]|$)"
)
_ITEM_RUN = re.compile(
    r"([a-z0-9一-鿿]{2,8}(?:、[a-z0-9一-鿿]{2,8}){1,8}(?:[与和及][a-z0-9一-鿿]{2,7})?)"
)


def changed_list(sentences, claim):
    """Did a statement attach the same enumeration to a different named list?"""
    if "、" not in claim:
        return False
    for start in _COUNTED.finditer(claim):
        count, head = start.groups()
        if not any((count, head) in _COUNTED.findall(s) for s, _, _ in sentences):
            continue
        if any(head in s and "、" in s for s, _, _ in sentences):
            continue
        before = claim[: start.start()].split(",")[-1]
        after = claim[start.end() :].lstrip(",:").split(",")[0]
        neighbors = before if "、" in before else after
        for text, _, _ in sentences:
            if "、" not in text or head in text:
                continue
            if not any(
                n == count and label not in neighbors for n, label in _COUNTED.findall(text)
            ):
                continue
            for values in _ITEM_RUN.findall(text):
                values = re.sub(r"^(?:包括|即|有|涉及|分别为|包含)", "", values)
                terms = {s for s in re.split("[、及与和]", values) if len(s) > 1}
                if len(terms) >= 3 and sum(t in neighbors for t in terms) >= 3:
                    return True
    return False
