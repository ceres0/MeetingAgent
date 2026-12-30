"""Treat an outlet byline as a question position, not an identified person."""

import re
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import summit_speakers as core

PUBLICATION = re.compile(
    core.PUBLICATION.pattern
    + r"|汽车之家|中国企业家|红周刊|雪豹财经社|新智驾|明亮公司|36氪|经济观察(?:报|网)|澎湃号|极客公园|智讯智库|界面|PingWest品玩|投中网|深响|凤凰网|甲子光年|动点科技|财联社|雷峰网|雷锋网|记者提问|智东西|机器之心|中国经营报|澎湃|编辑",
    re.I,
)
JOB = re.compile(core.JOB.pattern + "|副?部长|副?总工程师|联合创立者|总会计师|合伙创办人", re.I)
old = core.old
PICKUP = core.PICKUP


@contextmanager
def names():
    with patch.multiple(core, PUBLICATION=PUBLICATION, JOB=JOB):
        yield


def windows(parts, audit):
    with names():
        yield from core.windows(parts, audit)


def identify(parts):
    with names():
        return core.identify(parts)


def generic(value):
    with names():
        return core.generic(value)
