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
        if noun[:2] in claim and not _terms(qualifier) & _terms(claim):
            # Require that the main operator survived, to avoid treating a
            # quotation of unrelated material as a rewrite of the restriction.
            if re.search("仅|只|限于|优先|優先|专供|專供|符合", claim):
                return True
    return False


def compare_relation(source, claim):
    if _PERSONAL.search(source) and not _ATTRIBUTED.search(claim) and _FACT.search(claim):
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
