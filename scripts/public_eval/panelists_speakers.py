"""Map an outlet or publication label only to a question, never to an employer."""

import re
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import operators_speakers as base

core, old, PICKUP, JOB = base.core, base.old, base.PICKUP, base.JOB
INTERVIEWER = re.compile(
    r"志象网|有车智联|《现代商业银行》|FDL数食主张|第一工程机械网|时代传媒|汽车头条|现代商业银行|《第一财经》|澎湃号|亿邦记者|产业媒体|媒体记者|主持问题|主持方|特约记者|问答主持|中国网财经|新浪汽车记者"
)
normalize_previous = base.normalize


def normalize(value):
    return "提问" if INTERVIEWER.fullmatch(value) else normalize_previous(value)


@contextmanager
def names():
    with base.names(), patch.object(old, "label", normalize):
        yield


def identify(parts):
    with names():
        return core.identify(parts)


def generic(label):
    with names():
        return core.generic(label)


def windows(parts, audit):
    with patch.object(base, "normalize", normalize):
        yield from base.windows(parts, audit)
