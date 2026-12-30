"""Separate a named company representative from newsroom labels and introductions."""

import re
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import briefings_speakers as prior

core = prior.core
old = prior.old
PICKUP = prior.PICKUP
OUTLET = re.compile(
    r"晚点(?:LatePost)?|新商业情报NBT|《新商业情报NBT》|量子位|亿邦(?:动力)?|新消费日报|食业头条|零售圈|钛媒体App|产业家|人人都是产品经理|陀螺科技|Foodaily每日食品|Foodaily|品牌实验室|每日人物|三声|海外独角兽|鲸犀|DataEye短剧观察|36氪品牌主理人|FounderPark|虎嗅Pro|新榜|记者提问|编辑部|听众提问|提问者|现场提问|《财之道》|《人民电竞》|CETA|36氪出海|爆款法则|VR陀螺|量子位智库|量子位刘萌媛|量子位金磊|量子位智库刘萌媛|男主持人|女主持人|现场观众|观众提问|媒体问题",
    re.I,
)
JOB = re.compile(
    prior.JOB.pattern
    + "|主理人|集团合伙人|事业部总监|CMO|业务主管|研发总监|创始合伙人|创立人|CPO|执行董事|品牌总裁|副社长|业务总经理|创始团队|总经理助理|技术架构师|产品负责人|事业群负责人|技术合伙人|技术副总裁|事业部副总|创立者|创办了|创立了",
    re.I,
)
ENGLISH = re.compile(r"[A-Z][a-z]{2,15}(?:[A-Z][a-z]{2,15})?")
FULL = re.compile(
    r"^.{2,34}(?:董事长|执行官|创始人|合伙人|副总裁|总裁|总经理|技术总监|产品总监|首席技术官|技术架构师|运营负责人)([一-鿿]{2,3})$"
)
find_names = old.identify
find_staff = core.identify


def normalize(name):
    return "提问" if OUTLET.fullmatch(name) else prior.normalized(name)


def annotated(parts):
    labels, known, professional = find_names(parts)
    # Recover a participant's full name from a "company + title + full name" byline
    # only when a separate introduction repeats the entire label.
    candidates = {}
    for key, _ in labels.values():
        m = FULL.fullmatch(key)
        if m and any(key in s for j, s in enumerate(parts) if j not in labels):
            candidates[key] = m[1]
    if len(set(candidates.values())) == len(candidates) and not set(candidates.values()) & known:
        labels = {n: (candidates.get(who, who), body) for n, (who, body) in labels.items()}
        known.update(candidates.values())
    for name, _ in labels.values():
        if name in known or not ENGLISH.fullmatch(name) or OUTLET.fullmatch(name):
            continue
        if any(
            JOB.search(s[max(0, k - 21) : k] + s[k + len(name) : k + len(name) + 21])
            for i, s in enumerate(parts)
            if i not in labels and (k := s.find(name)) >= 0
        ):
            known.add(name)
    return labels, known, professional


def staff(parts):
    labels, known, official = find_staff(parts)
    headline = getattr(parts, "headline", "")
    for name in known - official:
        if core.generic(name) or not (2 <= len(name) <= 16):
            continue

        # A later mention can carry the role that the opening sentence omitted.
        # Only an exact name and a nearby company job qualify for manual review.
        def mentions(text, target):
            for row in re.finditer(re.escape(target), text):
                start, end = row.span()
                scope = text[max(0, start - 15) : start] + text[end : end + 12]
                if JOB.search(scope) and not core.ONLY_TITLE.search(scope):
                    return True
            return False

        if mentions(headline, name) or any(
            mentions(body, name) for i, body in enumerate(parts) if i not in labels
        ):
            official.add(name)
    return labels, known, official


@contextmanager
def names():
    with (
        patch.multiple(core, PUBLICATION=prior.PUBLICATION, JOB=JOB, identify=staff),
        patch.multiple(old, label=normalize, identify=annotated),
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
        for entry in core.windows(parts, audit):
            first, last = entry[0]
            roster = [name for k, (name, _) in labels.items() if first - 1 <= k < last]
            # A chief executive who only asks questions as a moderator
            # must not be the sole basis for recurring company responses.
            replies = [
                name
                for name, (_, s) in zip(roster, entry[1], strict=True)
                if len(s) >= 6 and not s.endswith(("?", "？"))
            ]
            if not any(replies.count(n) >= 2 for n in staff):
                audit["no_returning_officer"] += 1
                continue
            yield entry
