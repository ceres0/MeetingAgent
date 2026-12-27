"""Match the speaker, time reference and explicit status of a quoted assertion."""

import re

# A title before a comma can be an addressee rather than a source. Only
# act on explicit new reporting verbs, not every mention of the same title.
_TITLE = r"(?:[一-鿿]{0,3}?(?:委员|主席|部长|处长|科长|局长|主任|司长|院长|主委|总监|经理|老师|组长|主持人|董事长|校长|先生|女士|总))"
_GREETING = re.compile(rf"^(?:谢谢|请问|报告|各位)?(?P<names>{_TITLE}(?:、{_TITLE}){{0,3}})[, ]")
_SAYS = r"(?:明确|曾经|也|刚才|刚刚)?(?:建议|要求|指出|提议|提出|强调|表示|认为|宣布|决定|呼吁|承诺|同意|希望|反对|声称|说|主张)"
_SPEAKING = re.compile(r"(?:我|本席|我们|请问|请教|你|您|刚刚|刚才)")
_FIRST_PERSON = re.compile(
    r"我(?:个人|自己|本人)?(?:想|认为|觉得|希望|建议|个人|是说|的看法|的意见)|本席"
)
_GROUP = re.compile(
    r"(?:会议|全体参会者|与会者|双方|大家)(?:一致)?(?:认为|决定|要求|明确|承诺|通过|同意|一致同意|达成)"
)
_TIME = (
    r"(?P<number>\d{1,3}|[一二两三四五六七八九十]{1,3})(?:个)?(?P<unit>星期|礼拜|周|天|月|年|小时)"
)
_PAST = re.compile(r"(?<!提前)(?<!提早)" + _TIME + r"(?:以|之)?前(?!移|置)")
_EARLY = re.compile(r"(?:提前|提早)(?:了)?" + _TIME)
_SIMPLIFY = str.maketrans(
    "禮拜週兩長認為覺議決會強調稱說師經組總導個項當們時",
    "礼拜周两长认为觉议决会强调称说师经组总导个项当们时",
)
_DIGITS = {v: str(i) for i, v in enumerate("零一二三四五六七八九十")}
_DIGITS["两"] = "2"


def _period(match):
    n = match["number"]
    unit = match["unit"]
    return _DIGITS.get(n, n), ("周" if unit in ("星期", "礼拜") else unit)


def _addressed(premise, claim):
    start = _GREETING.search(premise)
    if not start or not _SPEAKING.search(premise[start.end() :]):
        return False
    for title in start["names"].split("、"):
        verb = re.escape(title) + _SAYS
        if re.search(verb, claim) and not re.search(verb, premise):
            return True
    return False


def role_issue(source, claim):
    premise = source.translate(_SIMPLIFY)
    draft = claim.translate(_SIMPLIFY)
    if _addressed(premise, draft):
        return "addressee"
    if _FIRST_PERSON.search(premise) and _GROUP.search(draft) and not _GROUP.search(premise):
        return "collective"
    if _EARLY.search(draft) and not _EARLY.search(premise):
        elapsed = {_period(m) for m in _PAST.finditer(premise)}
        if any(_period(m) in elapsed for m in _EARLY.finditer(draft)):
            return "time_role"
    return None
