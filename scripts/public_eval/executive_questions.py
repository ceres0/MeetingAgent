"""Measure topic continuity using only the original questions."""

import argparse
import re
from itertools import pairwise

from scripts.public_eval import executive_inputs as source
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "executive-questions.json"
COMMON = re.compile(
    "谢谢|分析师|第[一二三四]个问题|管理层|咱们|公司|请问|你好|今年|明年|我们|你们|季度|可否|是否|如何|主要|情况|方面|什么|影响|未来|请介绍|没有|去年|为什么|具体|一下|怎样|关于|能否|最近|比较|怎么看|这个|几个|一个|表现|可能|问题|请教|预计|过去|[^\u3400-\u9fffA-Za-z]"
)


def terms(q):
    return {part[i : i + 4] for part in COMMON.split(q.lower()) for i in range(len(part) - 3)}


def capture():
    doc = load(source.SAMPLE)
    require(sha(source.DATA.read_bytes()) == doc["material"], "different source")
    data = []
    for row, meta in zip(load(source.DATA), doc["checks"], strict=True):
        questions = [terms(t) for (v, t), kind in zip(row[-1], meta[0], strict=True) if kind == "q"]
        data.append([[len(k) for k in questions], [len(a & b) for a, b in pairwise(questions)]])
    return dict(material=doc["material"], questions=data)


def check():
    x = load(OUT)
    doc = load(source.SAMPLE)
    require(x["material"] == doc["material"], "changed questions")
    change = set()
    for i, ((widths, shared), meta) in enumerate(zip(x["questions"], doc["checks"], strict=True)):
        require(
            len(widths) == meta[0].count("q") == len(shared) + 1
            and all(type(k) is int and k >= 0 for k in (*widths, *shared)),
            "bad question counts",
        )
        for (a, b), k in zip(pairwise(widths), shared, strict=True):
            require(k <= min(a, b), "impossible overlap")
            if min(a, b) >= 3 and k == 0:
                change.add(i)
    return change


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(OUT, capture())
    print(len(check()), "windows with two consecutive questions without a shared phrase")
