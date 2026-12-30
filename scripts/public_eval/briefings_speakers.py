"""Do not count repeated interview questions as repeated corporate answers."""

import re
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import roundtables_speakers as prior

core = prior.core
old = prior.old
PUBLICATION = re.compile(
    prior.PUBLICATION.pattern
    + r"|IT之家|第一财经记者|钛媒体App|每日经济新闻记者|中国经营报记者|经济观察网记者|DOIT|汽车观察|记者问|汽车头条|盖世汽车资讯|品玩问|澎湃新闻记者|媒体提问|记者追问|问方|凤凰汽车|中国汽车新闻网|主持|主持人问|新浪财经|新浪汽车|第一财经日报|嘉兴日报|C114|通信世界|速途网|雷峰网问",
    re.I,
)
JOB = re.compile(
    prior.JOB.pattern
    + "|副?总裁助理|联合创始|产品总监|联席总裁|主管|技术负责人|CTO|CPO|CMO|总经理助理|副?总工程师",
    re.I,
)
PICKUP = prior.PICKUP


# Keep one generic question position even if a publisher numbers each
# question or prints a different newsroom byline. Never touch the answer.
SLOT = re.compile(
    r"(?:Q|问|提问|问题|媒体|记者|媒体提问)[0-9一二三四五六七八九十]{1,3}|[0-9]{1,3}[.、．]媒体|提问人|记者提问|21世纪经济报道|中新社|南京晨报|江苏商报|现代快报|新华日报",
    re.I,
)
original_label = old.label


def normalized(value):
    original = original_label(value)
    return "提问" if SLOT.fullmatch(original) else original


@contextmanager
def names():
    with (
        patch.multiple(core, PUBLICATION=PUBLICATION, JOB=JOB),
        patch.object(old, "label", normalized),
    ):
        yield


def identify(parts):
    with names():
        return core.identify(parts)


def generic(value):
    with names():
        return core.generic(value)


def windows(parts, audit):
    with names():
        labels, _, staff = core.identify(parts)
        for result in core.windows(parts, audit):
            span, _, _, _, _ = result
            selected = [name for j, (name, _) in labels.items() if span[0] - 1 <= j < span[1]]
            if not any(selected.count(name) >= 2 for name in staff):
                audit["no_returning_officer"] += 1
                continue
            yield result
