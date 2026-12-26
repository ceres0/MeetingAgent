"""Speaker-neutral statistics at Chinese topic boundaries. No names or tokens are fitted."""

import math
import re
import statistics
from collections import Counter

from meeting_agent.studio.evidence import terms

_THANKS = re.compile(r"谢谢|感谢|辛苦|精彩|有请|掌声|欢迎")
_PASS = re.compile(
    r"接下来|下一个|下一位|我们请|下面|第二个|第三个|另外一个|话题|大家好|各位好|最后一个|再来|轮到"
)
_END = re.compile(r"讲完了|说到这里|回答完毕|就这些|以上|谢谢|感谢|说完了|结束|先到这")
_ASK = re.compile(r"问题|[?？]|请问|想问|能否|谈谈|能不能|分享一下|介绍一下|怎么看|如何看")
_BEGIN = re.compile(r"^(?:好|好的|行|对|是的|那|明白|确实|非常好|没错|谢谢|感谢|首先|刚才)")
_ADDRESS = re.compile(r"[老师总]，|老师|嘉宾|教授|先生|女士|博士|主任|院长|主席|专家|各位|您")
_REPLY = re.compile(r"回答|提问|问得|正如|刚才|补充|这个问题|我的观点")
_TURN_END = re.compile(r"[?？]\s*$")


def _cosine(a, b):
    return len(a & b) / max(1, math.sqrt(len(a) * len(b)))


def _contrast(text, at, size):
    left = set(terms(text[max(0, at - size) : at]))
    right = set(terms(text[at : at + size]))
    return _cosine(left, right)


def _standardized(values):
    avg = statistics.fmean(values)
    sd = statistics.pstdev(values) or 1
    return [(v - avg) / sd for v in values]


def vectors(turns, pos):
    """Bound CPU by coarsening candidate locations, never the text shown to users."""
    if len(turns) < 2:
        return {}
    people = Counter(t.get("speaker") for t in turns if t.get("speaker"))
    text = "\n".join(t["text"] for t in turns)
    stride = max(1, math.ceil(len(turns) / 480))
    indices = list(range(1, len(turns), stride))
    local = [_contrast(text, pos[i], 350) for i in indices]
    region = [_contrast(text, pos[i], 1050) for i in indices]
    broad = [_contrast(text, pos[i], 2150) for i in indices]
    weights = list(
        zip(_standardized(local), _standardized(region), _standardized(broad), strict=True)
    )
    maximum = max(people.values(), default=1)
    first = {}
    older = {}
    out = {}
    for k, i in enumerate(indices):
        prev, now = turns[i - 1], turns[i]
        a, b = prev["text"].strip(), now["text"].strip()
        before = prev.get("speaker")
        after = now.get("speaker")
        first.setdefault(before, i - 1)
        older[before] = i - 1
        distinct = bool(before and after and before != after)
        before_ends = bool(_END.search(a[-38:]))
        transition = bool(_THANKS.search(b[:42]))
        takes = bool(_PASS.search(b[:90]))
        asks = bool(_ASK.search(b))
        together = pos[i]
        recent = region[max(0, k - 3) : k + 4]
        out[i] = (
            min(1.0, together / 1800),
            min(1.0, (pos[-1] - together) / 1800),
            min(1.0, len(turns) / 130),
            min(1.0, len(people) / 10),
            math.log1p(len(a)) / 6,
            math.log1p(len(b)) / 6,
            bool(_TURN_END.search(a)),
            bool(_THANKS.search(a[:40])),
            before_ends,
            transition,
            bool(_THANKS.search(b[42:])),
            takes,
            bool(_PASS.search(b[90:])),
            asks,
            bool(_ASK.search(a)),
            bool(_BEGIN.search(b)),
            bool(_ADDRESS.search(b[:90])),
            bool(_ADDRESS.search(a[-70:])),
            bool(_REPLY.search(b[:70])),
            distinct,
            bool(people and after not in first),
            bool(people and after == turns[0].get("speaker")),
            people[after] / maximum,
            people[before] / maximum,
            distinct and people[after] == maximum,
            distinct and transition,
            distinct and takes,
            distinct and before_ends,
            transition and asks,
            i + 1 < len(turns) and after != turns[i + 1].get("speaker"),
            i > 1 and before == turns[i - 2].get("speaker"),
            i > 1 and after == turns[i - 2].get("speaker"),
            min(1.0, (i - older.get(after, -30)) / 12),
            local[k],
            region[k],
            broad[k],
            *weights[k],
            region[k] - min(recent),
            max(recent) - region[k],
            region[k] - region[max(0, k - 1)],
            region[k] - region[min(len(indices) - 1, k + 1)],
        )
        first.setdefault(after, i)
        older[after] = i
    return out


def predict(features, coefficients):
    return {
        i: coefficients[0] + math.fsum(x * w for x, w in zip(row, coefficients[1:], strict=True))
        for i, row in features.items()
    }


def decode(pos, scores, *, offset, strength, scale=2400):
    """Find a globally consistent path of chapter starts with a soft length prior."""
    if not scores or pos[-1] < 1250:
        return []
    indexes = [0, *scores, len(pos) - 1]
    best = {0: 0.0}
    previous = {}
    for j in range(1, len(indexes)):
        end = indexes[j]
        high = -math.inf
        for k in range(j - 1, -1, -1):
            start = indexes[k]
            length = pos[end] - pos[start]
            if length > scale * 4.0 and high > -math.inf:
                break
            cost = strength * ((length / scale - 1.0) ** 2)
            if length < scale * 0.20:
                cost += 1.4
            value = best[start] - cost
            if value > high:
                high, previous[end] = value, start
        best[end] = high + (scores[end] + offset if end in scores else 0)
    found = []
    start = previous[indexes[-1]]
    while start:
        found.append(start)
        start = previous[start]
    # Excessive fragmentation is unhelpful on unusually long or repetitive data.
    if len(found) > 31:
        return sorted(sorted(found, key=lambda i: -scores[i])[:31])
    return found[::-1]
