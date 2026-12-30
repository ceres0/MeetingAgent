"""Treat an outlet byline as a question position, not an identified person."""

import re
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import summit_speakers as core

PUBLICATION = re.compile(
    core.PUBLICATION.pattern
    + r"|汽车之家|中国企业家|红周刊|雪豹财经社|新智驾|明亮公司|36氪|经济观察(?:报|网)|澎湃号|极客公园|智讯智库|界面|PingWest品玩|投中网|深响|凤凰网|甲子光年|动点科技|财联社|雷峰网|雷锋网|钛媒体|每日经济新闻|每经记者|中央电视台|车评人|对撞派|澎湃科技|健闻咨询|记者提问|智东西|机器之心|中国经营报|澎湃|编辑",
    re.I,
)
JOB = re.compile(core.JOB.pattern + "|副?部长|副?总工程师|联合创立者|总会计师|合伙创办人", re.I)
old = core.old
PICKUP = core.PICKUP


@contextmanager
def names():
    with patch.multiple(core, PUBLICATION=PUBLICATION, JOB=JOB):
        yield


def core_dialogue(row):
    names = [x[2] for x in row]
    identified = {n for n in names if not core.generic(n)}
    return (
        len(identified) >= 2
        and any(names.count(n) > 1 for n in identified)
        and len({n for n in names if core.generic(n)}) <= 1
        and all(a != b for a, b in core.pairwise(names))
    )


def windows(parts, audit):
    with names(), patch.object(core, "returns", core_dialogue):
        yield from core.windows(parts, audit)


def identify(parts):
    with names():
        return core.identify(parts)


def generic(value):
    with names():
        return core.generic(value)
